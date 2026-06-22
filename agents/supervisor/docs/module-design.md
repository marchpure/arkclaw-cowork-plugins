# ArkClaw Lite Entry Agent Module Design

## 目标定位

`agents/supervisor` 是 ArkClaw lite 的入口 Agent 服务。它面向用户呈现为一个类似 ChatGPT 的聊天窗口，背后负责理解用户意图、选择能力来源、组织多步骤执行，并把最终结果汇总成自然语言回复。

目标能力包括：

- ChatGPT-like 对话入口：支持多轮聊天、上下文传递、会话状态和最终答案汇总。
- A2A 调度：把复杂任务拆成可执行步骤，调用远程 A2A 子智能体完成专业能力。
- MCP 调度：接入工具型 MCP 服务，作为可发现、可授权、可执行的外部工具能力。
- AI 搜索：为开放域问题、事实检索和资料补全提供搜索能力，并把搜索结果纳入上下文。
- 任务可观测：将规划、子任务状态、artifact、summary 和错误同步到 ArkClaw/AppCenter 侧。

现有代码已经覆盖 ADK/FastAPI 对话入口、Tenant-aware Intent、Planner、Executor、Summary、A2A 子智能体调用、AI 搜索 builtin tool、Session/Memory/Knowledge、Capability Registry、非 A2A adapter 扩展点、TaskServer 同步和多租长期记忆隔离。

MCP、Sandbox、File QA、Multimodal 已经从「扩展点占位」升级为「真实实现 +
完整测试」：详见 [mcp-adapter-design.md](mcp-adapter-design.md)、
[sandbox-execution-design.md](sandbox-execution-design.md)、
[file-qa-multimodal-design.md](file-qa-multimodal-design.md)；
AI 搜索 / 企业知识 / 个人任务的真实 adapter 仍是 Todo。

## 总体架构

```text
Chat UI / ADK Client / Test Console SPA (webui/)
        |
        v
DriverServer (FastAPI + ADK WebServer)
   |        \________________________________________
   |                                                  \
   |  /create_task /run_task /stream/task/{id}        /console/* (optional, SUPERVISOR_ENABLE_TEST_CONSOLE)
   v                                                   ↑
IntentAgent ──► PlanAgent ──► Executor                console_routes.py (same router served by
   │                            │                      test_console_server.py for zero-dep dev)
   │                            ├─ A2A Adapter        → A2A sub-agents
   │                            ├─ MCP Adapter        → MCP servers (in_process + http transport)
   │                            ├─ Sandbox Adapter    → Skill Runner (in-memory + http backend)
   │                            ├─ FileQA Adapter     → ChunkIndex (per-tenant TF-IDF)
   │                            ├─ Multimodal Adapter → ChunkIndex (OCR/VQA descriptions)
   │                            ├─ SummaryAgent       → local summary node
   │                            └─ ProgressBus.emit() → SSE stream
   │
   ├─ FileIngestService ──► metadata_store + parser_registry + chunk_index
   │   └─ parsers/: text / md / pdf (pypdf) / docx / pptx / xlsx / image OCR
   │
   └─ TaskServer runtime updates + audit
```

核心设计原则：

- 入口 Agent 负责意图理解、规划、调度和汇总，不直接做底层系统操作。
- A2A、MCP、AI 搜索、企业知识、文件问答、多模态、个人任务都通过统一 capability registry 暴露给 Intent/Planner/Executor。
- Planner 输出的是能力无关的 DAG 计划；Executor 根据 step 的能力类型分发到对应 adapter。
- 所有跨步骤信息通过明确的依赖上下文传递，避免子任务重复执行或凭空补全。
- 用户可见体验保持聊天窗口风格，任务状态和 artifact 当前以 AppCenter TaskServer 为权威。
- ADK SessionService 是运行时会话和事件的权威来源；本项目只维护最小 product schema。
- `account_id` 是最高租户隔离边界，Intent、能力、记忆、知识、文件、任务调用都必须透传。

## 模块划分

### DriverServer

文件：`driver/driver.py`

职责：

- 装配 FastAPI 和 ADK WebServer。
- 初始化 capabilities、IntentAgent、PlanAgent、Executor/Orchestrator 依赖。
- 暴露 `/health`、`/create_task`、`/run_task`、`/callback/webhook`。
- 暴露 `/submit` 作为产品统一入口，先做 Intent routing，再返回 `sse/sync/task/clarify/confirm/unsupported`。
- 支持长程任务通知注册：`/submit` / `/create_task` 可携带 `notification`，也可通过 `/tasks/{task_id}/notification` 后置注册。
- 从 ResourceService 拉取 A2A 子智能体资源。
- 校验外部 webhook 地址配置：`ACTUAL_URL` 和 `ACTUAL_URL_API_KEY`。

设计方向：

- 保持 Driver 只做服务装配和 API 边界，不承载 planner/executor 业务逻辑。
- 后续 MCP server 发现不应硬编码在 Driver 中，建议通过 capability registry 注入。

### IntentAgent

文件：`intent/intent.py`

职责：

- 承接聊天窗口中的用户消息。
- 基于租户上下文判断请求是否可以直接回答，还是需要进入 Plan 模式。
- 通过 `submit_plan_task` tool 后台提交规划任务，并立即返回 `task_id`。
- 在 tool 不可用时兼容 `<<启用Plan模式>>` marker 回调。
- 通过 `TenantIntentRouter` 和 `IntentGrounder` 校验当前租户是否启用了候选能力。

设计方向：

- Direct Answer 适合闲聊、解释、改写、简单问答。
- Plan Mode 适合需要 A2A、MCP、AI 搜索、多步骤依赖或外部系统执行的任务。
- 这里不要等待规划或执行完成，否则会破坏 ChatGPT-like 的即时响应体验。
- 同一句 query 必须按 `account_id` 获取不同业务词典、启用能力和风险策略。

### PlanAgent

文件：`planner/planner.py`

职责：

- 将用户目标拆成结构化 `PlanningResult`。
- 输出由 `task_list` 组成的 DAG。
- 保留用户的时间、地点、对象、格式、语言和成功标准。
- 通过 self-consistency、validator、reflection/rewrite 提高规划稳定性。
- 写入 TaskServer 前为 `sub_task_id` 和 `deps` 添加 `{task_id}_` 前缀。

当前 plan step 结构兼容旧 A2A 字段，也支持显式 capability type：

```json
{
  "sub_task_id": "1",
  "sub_task_name": "检索资料",
  "sub_agent": "search_agent",
  "capability_type": "a2a",
  "capability_name": "search_agent",
  "task_prompt": "检索相关资料并返回来源。",
  "deps": []
}
```

非 A2A 能力示例：

```json
{
  "sub_task_id": "1",
  "sub_task_name": "检索资料",
  "capability_type": "ai_search",
  "capability_name": "web_search",
  "task_prompt": "检索相关资料并返回来源。",
  "deps": []
}
```

兼容期可以继续把 A2A 名称放在 `sub_agent` 中；非 A2A 任务必须填写 `capability_type/capability_name`。

### Executor

文件：`executor/executor.py`

职责：

- 解析 planner 输出。
- 校验 DAG 非空、ID 唯一、依赖存在、无自依赖、无环。
- 构建 LangGraph，并按依赖执行。
- 为每个 step 构建上游依赖上下文。
- 分发到 A2A 子智能体，轮询终态结果。
- 对 `summary_agent` 使用本地 SummaryAgent。
- 将 runtime updates、artifact 和 summary 写回 TaskServer。

设计方向：

- Executor 应成为统一调度层，不直接关心某个能力的协议细节。
- A2A 继续兼容现有 AgentCard、鉴权、send/get task、webhook/poll 链路。
- MCP、AI Search、企业知识、文件问答、多模态、个人任务通过 `register_adapter` 扩展。
- 所有非 A2A adapter 必须复用 `adapter_contract.require_adapter_context()` 校验 `account_id/user_id/session_id/task_id/step_id`。
- Adapter 输出统一为 step result：

```json
{
  "state": "completed",
  "result": "步骤结果文本",
  "artifact_id": "optional-artifact-id",
  "artifacts": "[...]",
  "metadata": {
    "sources": [],
    "citations": [],
    "artifacts": []
  }
}
```

`metadata.sources/citations/artifacts` 是产品层渲染来源、引用和产物的统一结构；`artifacts` 顶层字段保留为 executor 兼容 JSON 字符串。

### SummaryAgent

文件：`summary/summary.py`

职责：

- 根据用户最初问题和依赖子任务结果生成最终答案。
- 只基于子任务结果汇总，不编造缺失事实。
- 对冲突、缺失和不确定性做明确说明。

设计方向：

- 对聊天窗口来说，SummaryAgent 是最终口径的守门员。
- 多能力结果混合时，应保留来源、关键依据和未完成事项。

### Capabilities

文件：`capabilities.py`

职责：

- 构建 shared Session、LongTermMemory、KnowledgeBase。
- 注册 builtin tools：默认只注册 `web_search`、`execute_skills`；`run_code` 属于当前 runtime 本地代码执行能力，生产默认不暴露。
- 注册本地 skills 目录和 sandbox 执行模式。
- 生成系统级约束，禁止入口 Agent 直接访问文件系统、Shell 和底层系统资源。
- 构建租户长期记忆 factory，默认按 `account_id` 生成独立 memory index。

设计方向：

- A2A/MCP/AI Search/企业知识/文件问答/多模态/个人任务都应从 capabilities 或 capability registry 暴露给 Intent/Planner。
- 禁止把协议调用散落到 prompt 或业务分支里。

### Capability Registry

文件：`capability_registry.py`

当前代码已经提供统一 registry 和 adapter 协议：

```text
CapabilityRegistry:
  - register(capability)
  - get(name)
  - list()
  - list_by_type(type)
  - describe_for_planner()

CapabilityAdapter:
  - execute(AdapterRequest) -> dict
```

能力描述统一包含：

- `name`：planner 可引用的能力名。
- `type`：`a2a`、`mcp`、`ai_search`、`enterprise_knowledge`、`file_qa`、`multimodal`、`personal_task`、`summary`。
- `description`：给 Intent/Planner 的能力说明。
- `input_schema`：可选，MCP 或强结构工具需要。
- `auth_config`：鉴权配置。
- `endpoint`：A2A URL、MCP server URL 或搜索服务配置。
- `source`：资源来源，如 ResourceService、本地配置、系统 builtin。

## 数据和状态

### ADK 运行时状态

短期会话由 `memory/short_term_memory.py` 包装 veADK `ShortTermMemory`，支持 `local`、`sqlite`、`postgresql`、`database`、`api` 等 backend。Intent、Planner、Summary 和 ADK WebServer 应尽量共享同一套 session/memory/knowledge 配置。

ADK `DatabaseSessionService` 管理运行时表：

- `sessions`
- `events`
- `app_states`
- `user_states`

本仓库提供 `storage/adk_session_schema.sqlite.sql` 作为本地参考，但正常运行时应以 Google ADK 自动建表为准。

### Product Schema

当前 product schema 已收敛到最小集合，只保存 ADK 不负责的产品概念：

- `tenants`
- `users`
- `capabilities`
- `tenant_capabilities`
- `intent_events`
- `chat_projects` / `chat_threads` / `chat_messages` / `chat_shares` — 测试控制台产品级聊天历史（migration 0002）。`chat_threads.session_id` 让每个线程持有独立 session_id，files / file_qa session_recent / orchestrator state 都按 thread 隔离；`chat_messages` 是会话历史的 authoritative 数据。
- `session_context_checkpoints` — Console 会话上下文压缩派生层（migration 0003）。scope 唯一键 `(account_id, user_id, session_id, thread_id)`；compaction 是优化层，不删原始 `chat_messages` 与 ADK events。

暂不创建 `tasks/task_steps/task_events/files/artifacts`。这些表只有在本地任务中心、文件问答或产物管理真实落地时再通过 migration 添加。

### 任务状态

任务状态当前以 AppCenter TaskServer 为权威：

- `CreateTask`：创建主任务。
- `UpdateTask(plan=...)`：写入规划结果。
- `UpdateTask(runtime_updates=...)`：写入子任务运行态和 artifact。
- `UpdateTask(metadata={"summary": ...})`：写入最终 summary。

本地 product DB 不再提前维护 `tasks/task_steps/task_events`。如果后续需要完全离线任务中心，再新增对应 product 表。

长程任务通知当前由 Driver 维护进程内 `task_notification_cache`：

- 状态变化命中 `notifyOn` 时向 `callbackUrl` POST `task.status_changed`。
- `reminderSeconds > 0` 且任务未进入终态时，发送一次 `task.reminder`。
- `callbackUrl` 必须是绝对 `http(s)` URL；生产建议配置 `SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS` 限制通知网关域名。
- 当前通知注册不跨进程、不跨重启；生产化应持久化到 TaskServer 或 product DB，并由独立 worker 调度提醒。

### 多租隔离

多租隔离要求：

- `account_id` 是最高隔离边界。
- ADK session 表本身没有 account 维度，业务层必须从请求、tool context 或环境回退中解析并透传 `account_id`。
- `tenant_capabilities` 使用 `(account_id, capability_name)` 隔离每个租户可用能力。
- Intent 路由必须使用当前租户的业务词典、启用能力和路由策略。
- Planner、Summary、Orchestrator verifier 使用 `long_term_memory_for_account(account_id)` 获取独立长期记忆实例。
- AdapterRequest、TaskServer/AppCenter 请求、A2A/MCP/Search 调用必须携带 `account_id`。

### 上下文传递

`context_engine.py` 负责构建：

- 不可变任务锚点：保留原始用户目标和身份上下文。
- 依赖上下文：把上游 step 的结果按预算注入下游。
- 子任务消息：将 root goal、step 信息、task prompt 和依赖结果组合成可执行指令。

## 运行模式

默认模式：`planner_executor`

- `/create_task` 生成一次 plan。
- `/run_task` 执行该 plan。
- 适合稳定、可一次性规划完成的任务。

Orchestrator 模式：`SUPERVISOR_RUNTIME_MODE=orchestrator`

- 多轮 plan -> execute -> verify。
- 失败或缺口未补齐时重规划。
- 适合开放式、长链路或需要自修复的任务。

## 环境变量

启动必需：

- `ACTUAL_URL`：服务外部可访问地址，用于生成 A2A webhook URL。
- `ACTUAL_URL_API_KEY`：注册 webhook 时传给子智能体的 token。
- `SUPERVISOR_HOST`、`SUPERVISOR_PORT`：本地服务监听地址，默认 `0.0.0.0:8000`；本地脚本默认 `127.0.0.1:8000`。
- `MODEL_AGENT_NAME`、`MODEL_AGENT_PROVIDER`、`MODEL_AGENT_API_BASE`、`MODEL_AGENT_API_KEY`：veADK 模型配置，建议写入 `agents/supervisor/.env`。

常用配置：

- `SUPERVISOR_RESOURCE_IDS`：A2A 子智能体 Resource ID，逗号分隔。
- `SUPERVISOR_RUNTIME_MODE`：`planner_executor` 或 `orchestrator`。
- `SUPERVISOR_A2A_TIMEOUT`：A2A HTTP 超时时间，默认 `120` 秒。
- `SUPERVISOR_APP_NAME`：Session / Memory / Knowledge 共用 app name，默认 `superagent`。
- `SUPERVISOR_SESSION_BACKEND`：短期会话 backend。
- `SUPERVISOR_TENANT_INTENT_CONFIG`：租户能力、业务词典、路由策略配置。
- `SUPERVISOR_ENABLE_MEMORY`、`SUPERVISOR_MEMORY_BACKEND`、`SUPERVISOR_MEMORY_INDEX`：长期记忆。
- `SUPERVISOR_MEMORY_TENANT_ISOLATION`：长期记忆多租隔离模式，默认 `per_account_index`。
- `SUPERVISOR_MEMORY_INDEX_TEMPLATE`：长期记忆租户索引模板，默认 `{base_index}__acct_{account_id}`。
- `SUPERVISOR_ENABLE_KNOWLEDGEBASE`、`SUPERVISOR_KNOWLEDGE_BACKEND`、`SUPERVISOR_KNOWLEDGE_INDEX`：知识库。
- `SUPERVISOR_SKILLS_MODE`：默认 `skills_sandbox`。
- `SUPERVISOR_SKILLS_DIRS`：额外 skills 目录。
- `SUPERVISOR_SELF_CONSISTENCY_PATHS`、`SUPERVISOR_FACT_VOTE_THRESHOLD`、`SUPERVISOR_REFLECTION_ROUNDS`、`SUPERVISOR_ENABLE_DUAL_VALIDATION`：planner 保障策略。
- `VOLCENGINE_ACCESS_KEY`、`VOLCENGINE_SECRET_KEY`、`Region`：火山引擎鉴权和区域。
- `ACCOUNT_ID`：account id 回退来源。

## 本地运行和测试

复制本地配置模板：

```bash
cd agents/supervisor
cp .env.example .env
```

API key 主要配置在 `.env`：

```bash
MODEL_AGENT_API_KEY=<模型API Key>
VOLCENGINE_ACCESS_KEY=<真实调用ResourceService/AppCenter时需要>
VOLCENGINE_SECRET_KEY=<真实调用ResourceService/AppCenter时需要>
```

最小本地启动：

```bash
cd agents/supervisor
bash scripts/run_local_dev.sh
```

运行服务：

```bash
cd agents/supervisor
python3 driver/driver.py
```

单测：

```bash
cd agents/supervisor
python3 -m unittest discover -s tests
```

注意：服务启动要求 `ACTUAL_URL` 和 `ACTUAL_URL_API_KEY`。默认未设置 `SUPERVISOR_RESOURCE_IDS` 时会真实拉 ResourceService；本地 smoke test 可把 `SUPERVISOR_RESOURCE_IDS` 显式置空或设为 `local` 跳过外部资源拉取。
`scripts/run_local_dev.sh` 会为 smoke test 注入 `MODEL_AGENT_API_KEY=local-dev-placeholder`，避免 veADK 启动阶段联网取 ARK token；真实对话、规划和总结仍需要有效模型 key。

## 当前实现注意点

- `DriverServer.__init__` 初始化会拉一次 A2A 资源；`/run_task` 默认还会重新拉取一次。显式设置 `SUPERVISOR_RESOURCE_IDS=` / `local` 时会跳过 ResourceService。
- `Executor._dispatch_to_sub_agent` 当前强制 `source_type = "Claw"`，Standard 分支不会实际生效。
- Webhook 已接收并缓存终态事件，但执行完成主要依赖 poll。
- Planner 写入 TaskServer 前会给 step id 加 `{task_id}_` 前缀；Executor 和 runtime updates 使用的是加前缀 ID。
- `summary_agent` 是本地特殊节点，不是 ResourceService 中的普通子智能体。
- `ToolPermissionMatrix` 默认拒绝直接文件系统、直接 Shell 和底层系统资源控制。
- `Executor` 在 A2A 和非 A2A adapter 执行前都会调用 `ToolPermissionMatrix.enforce()`；如果计划步骤要求直接 `bash`、读写本地文件、控制进程/端口/Docker/K8s，会在执行前失败，不会落到当前 runtime。
- 有 runtime 越界风险的任务必须规划为 `skills_sandbox` / `sandbox_delegate` 或远程 A2A/MCP 受控能力；`SUPERVISOR_ENABLE_LOCAL_RUN_CODE=true` 仅允许本地开发排障，生产禁止开启。
- MCP adapter 已形成独立模块，覆盖 discovery、schema 校验、auth、timeout/retry、熔断、错误归一化和 enterprise/user-local policy；生产侧还需接真实 secret vault、OAuth2 refresh、mTLS 和管理后台。
- 当前 product schema 保持最小，不维护 Chat/thread/message/task/file/artifact 投影表。
- ADK session/event 是 runtime 权威；不要把 ADK events 全量复制进 product DB。
- Direct Chat 的 IntentAgent 长期记忆 per-account runner 仍是 Todo；Plan/Summary/Orchestrator verifier 已完成按 `account_id` 隔离。

## 演进建议

1. 将长程任务通知持久化到 TaskServer 或 product DB，并由独立 worker 调度提醒。
2. MCP adapter 接入真实企业 secret vault、OAuth2 refresh、mTLS 和管理后台。
3. 实现 AI Search adapter，补来源保留、结果去重、上下文预算压缩和 citation 元数据。
4. 为企业知识、个人任务分别实现 adapter；File QA / Multimodal 已有 MVP，后续重点是生产级持久化和真实 OCR/VLM。
5. 把 `scripts/run_intent_evals.py` 接入 CI，并持续扩充租户 few-shot / 线上纠错样例。
6. 增加 Direct Chat per-account runner，避免直接回答写入共享长期记忆。
7. 只有当产品功能明确需要时，再新增 `tasks/task_steps/task_events/files/artifacts` 等 product 表。
8. SessionContextManager 当前只挂在 Console `/api/submit`；后续把 ADK `/run` / `/run_sse` 上下文组装统一收口到同一份 policy + checkpoint store，并接生产 tokenizer 与 LLM-backed Summarizer。

## Console Session Context Manager

位置：`session_context.py`

```text
SessionContextPolicy        # window_tokens / compact_trigger_tokens / compact_trigger_remaining_ratio / max_input_ratio / max_summary_tokens / recent_message_count / min_compactable_tokens
SessionContextCheckpoint    # 持久化派生压缩单元，(account, user, session, thread) 四元锁
SessionContextBundle        # build_context 输出，含 messages / compacted / checkpoint
SessionContextManager       # build_context / compact_session
Summarizer / SummaryResult  # 注入点；默认 NoopSummarizer，测试用 fake summarizer
```

关键约束：

- 每次 `build_context` / `compact_session` 都先调用 `ThreadStore.get_thread`
  做 account/user/thread 校验，再断言请求 `session_id` 等于 thread 持久化
  的 `session_id`，否则抛 `SessionMismatch`。
- 自动压缩在 `policy.enabled=True` 且 `policy.should_compact()` 命中
  OR-trigger（绝对 token 上限 或 剩余窗口比例）时触发；空 summary 不会落盘。
  `approx_tokens()` CJK-aware（CJK 字符 ÷1.8，非 CJK ÷4）。
- `Summarizer.summarize` 是 async；默认 `NoopSummarizer` 返回空结果使
  manager 主动降级到 truncation，避免假压缩。
- `_scrub_summary` 在持久化前替换 "已批准 / 已审批 / 高风险已确认" 等关键词
  为 `[redacted-approval-claim]`；权限与审批状态不在 summarizer 的授权范围。
- adapter 调用仍只看到当前 `prompt`：bundle.messages 只给 LLM compose 阶段使用。
