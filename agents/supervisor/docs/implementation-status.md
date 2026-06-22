# Implementation Status

本文按最新实现标识 ArkClaw lite supervisor 的模块状态。

## Done

### 入口与编排

- Done: `driver/driver.py` 装配 ADK WebServer、IntentAgent、PlanAgent 和 Orchestrator。
- Done: `/submit` 作为产品统一入口，返回 `sse`、`sync`、`task`、`clarify`、`confirm`、`unsupported`。
- Done: `/health`、`/create_task`、`/run_task`、`/tasks/{task_id}/status`、`/callback/webhook` 服务入口保留。
- Done: 长程任务支持随 `/submit` / `/create_task` 注册 `notification`，也支持 `/tasks/{task_id}/notification` 后置注册回调和提醒。
- Done: `account_id` 通过请求、tool context 和任务链路透传。

### 能力注册与扩展点

- Done: `capability_registry.py` 定义统一 `CapabilityDescriptor`、`CapabilityRegistry`、`AdapterRequest`、`CapabilityAdapter`。
- Done: A2A 子智能体可转换成 capability。
- Done: 内置能力类型已预留：`mcp`、`ai_search`、`enterprise_knowledge`、`file_qa`、`multimodal`、`personal_task`、`summary`。
- Done: Executor 支持按 `capability_type` 注册 adapter 并分发非 A2A 能力。
- Done: `mcp_adapter/` 已实现 MCP discovery、schema validation、auth header 注入、timeout/retry、circuit breaker、error mapping、enterprise/user-local ownership policy。
- Done: `sandbox/` 已实现 sandbox submit、status poll、artifact collect、cancel、policy、approval、audit。
- Done: Executor 可通过 capabilities 自动注册 MCP / Skills Sandbox adapter。
- Done: `adapter_contract.py` 统一强制 `account_id/user_id/session_id/task_id/step_id` 上下文校验。
- Done: File QA、Multimodal、MCP、Sandbox adapter 统一返回 `metadata.sources` / `metadata.citations` / `metadata.artifacts`。
- Done: `tests/test_adapter_contract.py` 增加 adapter contract test，缺少运行时身份会拒绝执行。

### IntentAgent

- Done: `intent/schemas.py` 增加结构化 `IntentDecision` / `GroundedIntent`。
- Done: `intent/tenant_context.py` 支持按 `account_id` 加载租户启用能力、业务词典、路由策略。
- Done: `intent/router.py` 支持租户词典、风险词、文件问答、多模态、企业知识、搜索、个人任务预路由。
- Done: `intent/router.py` 支持将代码/脚本/文件处理类越界风险请求预路由到 Skills Sandbox capability。
- Done: `intent/grounding.py` 校验候选能力是否真实存在且当前租户启用。
- Done: `submit_plan_task` 将 grounding 作为硬门禁，`unsupported` / `need_confirmation` / `clarify` 不会创建后台 Plan 任务。
- Done: `intent/eval_runner.py` + `scripts/run_intent_evals.py` 支持离线意图评测。
- Done: `intent/evals/tenant_intent_eval.jsonl` 覆盖多租户、搜索、企业知识、MCP、Sandbox、高风险动作、文件问答、多模态、个人任务。

### Planner / Executor / Summary

- Done: Planner 输出兼容旧 `sub_agent`，并新增 `capability_type` / `capability_name`。
- Done: Planner 注入 capability registry 描述，让计划可选 A2A 和非 A2A 能力。
- Done: Executor 保持旧 A2A 调用链路，并新增 adapter 分发扩展点。
- Done: SummaryAgent 保持本地汇总节点。
- Done: Planner、Summary、Orchestrator verifier 已支持按 `account_id` 使用独立长期记忆 runner。

### 数据库与本地开发

- Done: ADK / veADK session 继续由 `ShortTermMemory` 和 Google ADK SessionService 管理。
- Done: `storage/adk_session_schema.sqlite.sql` 保存 Google ADK SQLite session 表参考结构。
- Done: `storage/schema.sql` 已收敛为最小产品层 SQLite schema。
- Done: `storage/migrations/0001_arkclaw_lite_minimal_product_schema.sql` 管理初始产品 schema。
- Done: product schema 只保留 `tenants/users/capabilities/tenant_capabilities/intent_events`。
- Done: 已删除/暂缓 `conversations/messages/tasks/task_steps/task_events/files/artifacts`。
- Done: `scripts/init_local_db.py` 可初始化产品 schema，并可选 `--include-adk-session-schema` 创建 ADK 参考表。
- Done: `storage/sqlite_store.py` 封装租户用户、能力开关、Intent 审计写入。
- Done: `storage/sqlite_store.py::apply_migrations()` 按 `storage/migrations/*.sql` 顺序执行 product schema migration。
- Done: `scripts/check_schema_drift.py` 校验 `storage/schema.sql` snapshot 与 migrations 结果一致。

### 多租隔离

- Done: 长期记忆默认 `per_account_index`，索引模板为 `{base_index}__acct_{account_id}`。
- Done: 产品表保留 `account_id`，`users` 使用 `(account_id, user_id)` 复合主键。
- Done: `tenant_capabilities` 使用 `(account_id, capability_name)` 隔离租户能力开关。
- Done: `intent_events` 使用 `(account_id, user_id)` 外键绑定租户用户。
- Done: Intent grounding 按当前 `account_id` 的能力 allowlist 判断。
- Done: 多 account_id 单测覆盖长期记忆、Intent 路由、SQLite 写入隔离。
- Done: Adapter 层统一校验租户和运行时上下文字段，缺失 `account_id/user_id/session_id/task_id/step_id` 时拒绝执行。

### MCP / Sandbox / File / Multimodal 能力实现

- Done: `mcp_adapter/` 全栈：MCPAdapter / 双形态 ownership (enterprise + user_local) / discovery TTL / JSON Schema 校验 / bearer / api_key / oauth2 / circuit breaker / 错误归一化；`MCPExecutorAdapter` 接入 Executor。
- Done: MCP 真实 transport：`InProcessMCPTransport` + `HttpMCPTransport`（JSON-RPC over HTTP，401/429/5xx/JSON-RPC error 全部归一化）。
- Done: `sandbox/` 全栈：SandboxAdapter / SandboxPolicy / SandboxApprovalChecker / 状态机；`InMemorySandboxClient` + `HTTPSandboxClient`（submit/poll/cancel/fetch_artifacts）。
- Done: `files/`：FileRecord / FileACL / FileLifecycle / FileMetadataStore / ParserRegistry / chunker / `ChunkIndex` (TF-IDF + cosine, per `(account_id, user_id)` 硬隔离) / `FileIngestService` / `parse_file_v1` sandbox skill。
- Done: `files/parsers/`：PDF (pypdf) / DOCX (python-docx) / PPTX (python-pptx) / XLSX (openpyxl) / Image OCR (pytesseract+PIL)；缺依赖 graceful skip；`build_extended_registry()` 自动探测；`SUPERVISOR_FILES_EXTENDED_PARSERS=true` 一键启用。
- Done: `file_qa/`：FileQAAdapter 三种 scope（`explicit_files` / `session_recent` / `cross_file`）+ 完整 citation 契约（`file_id, page, char_offset, char_length, bbox, snippet, score`）。
- Done: `multimodal/`：MultimodalAdapter phase 1，OCR/VQA 描述写回 ChunkIndex 后可被 FileQA 复用；audio/video 显式拒绝。
- Done: `capabilities.py`/`executor/executor.py` 自动注册：`SUPERVISOR_ENABLE_MCP / _SANDBOX / _FILE_QA / _MULTIMODAL` 任一打开，对应 adapter 进入 Executor adapter map，无需改代码。
- Done: `capability_registry.register_mcp_tool_capabilities` / `register_sandbox_skill_capabilities` 让 prewarm 后的工具进入 Planner 可见 registry。

### Console 多轮上下文与压缩

- Done: `session_context.py` 提供 `SessionContextManager` / `SessionContextPolicy` / `SessionContextCheckpoint` / `SessionContextBundle` / `Summarizer` 协议。作用域唯一键 `(account_id, user_id, session_id, thread_id)`，每次读写都重新校验全部四段。
- Done: `storage/migrations/0003_session_context_checkpoints.sql` + `schema.sql` 增加 `session_context_checkpoints` 表 + scope-created 索引；ADK events 和 `chat_messages` 不参与压缩，是 authoritative 数据。
- Done: `console_threads.ThreadStore` 协议扩出 `append_checkpoint / latest_checkpoint / list_checkpoints / delete_checkpoints_for_thread`；InMemory + SQLite 双后端都实现，跨账号/用户/session 写入直接 `ThreadAccessDenied`。
- Done: `/api/submit` 通过 `SessionContextManager.build_context` 把（compaction summary, 最近原文, 当前 user prompt）拼成 messages 数组传给 LLM；adapter 仍只收到本轮 `prompt`，不会被注入聊天历史。
- Done: `/api/submit` 响应新增 `context = {compacted, checkpoint_id, source_message_count, approx_input_tokens, policy_version, session_id}`。
- Done: `POST /api/threads/{thread_id}/compact` 用户级显式压缩；身份/session 失配返回 403 / 409，没有可压历史返回 200 + `compacted=false`。
- Done: `clear_messages` 与 `soft_delete_thread` 同步删除该 thread 的 checkpoint，避免摘要指向已删除 message_id。
- Done: LLM-backed Summarizer (`session_summarizer.LLMSummarizer`)：系统提示明确禁止改写权限/审批/sandbox 策略、禁止编造事实、禁止跨 thread 引用；输出结构化 JSON envelope `{summary_text, retained_facts, citations, open_tasks}`；超时/解析失败/缺 key/网络错误时降级为空结果。`console_routes._default_summarizer()` 按 `SUPERVISOR_CONTEXT_SUMMARIZER=llm|noop` + `MODEL_AGENT_API_KEY` 自动选择（占位 key 自动回落 NoopSummarizer，行为诚实）。
- Done: prompt 层禁批准/禁编造/禁跨 thread 三条硬约束 + 持久化前 `_scrub_summary` 兜底替换 "已批准 / 已审批 / 高风险已确认" 等关键词为 `[redacted-approval-claim]`。
- Done: Policy 改为 token-based v2；OR-trigger（绝对 token 上限 `compact_trigger_tokens` 或剩余窗口比例 `compact_trigger_remaining_ratio`）；CJK-aware `approx_tokens`（CJK ÷1.8 / 非 CJK ÷4）；新增 `min_compactable_tokens` 拒绝压缩过小历史。
- Done: 多租隔离 + 跨 session + 跨 thread + adapter 隔离测试见 `tests/test_session_context.py` 与 `tests/test_console_chat_threads.py::{SubmitSessionScopeTests, CompactRouteTests, AdapterNotLeakingHistoryTests}`，SQLite migration round-trip 在 `tests/test_local_sqlite_store.py` 与 `tests/test_session_context.py::SqliteRoundTrip`。

### 实时进度 / SSE / 测试控制台

- Done: `progress_bus.py` 进程级 pub/sub，按 `(account_id, task_id)` 硬隔离；每订阅者独立 bounded queue；慢消费者 drop 不阻塞 producer。
- Done: `sse_stream.py` 标准 SSE 帧编码 + idle keepalive，应对 nginx/ALB 30s 空闲断连。
- Done: `Executor` 自动 emit `task.started / step.transition(running) / step.transition(<terminal>) / task.completed`；bus 缺省时静默 no-op。
- Done: `driver/driver.py` 新增 `GET /stream/task/{task_id}`，走 `resolve_tenant_identity` 双校验，跨账户 403。
- Done: 测试控制台 SPA：`webui/` (HTML+CSS+JS, Gemini 风) + `console_routes.py` (`APIRouter`) + `console_state.py` (`build_default_state` / `build_state_from_capabilities`) + `test_console_server.py` (独立 dev shell) + driver 挂载 `/console`（`SUPERVISOR_ENABLE_TEST_CONSOLE=true`）；路由代码只一份，driver 模式复用同一份 adapter 实例。
- Done: 控制台覆盖 7 个 REST endpoints：`/api/health / capabilities / files (upload/list/delete/raw) / adapter/run / stream/task/{id}`。

### 观测 / SRE / CI

- Done: `observability.py` 提供统一 `trace_id` context、HTTP middleware、进程内 metrics registry、dashboard、alerts 和 Prometheus text 输出。
- Done: `driver/driver.py` 和 `test_console_server.py` 安装 observability middleware，response 自动返回 `X-Trace-Id`。
- Done: `logging_config.py` 日志格式加入 `trace_id`，stdout、`supervisor.log`、`supervisor.warn-error.log` 保持一致。
- Done: console chat、adapter run、Executor adapter dispatch 记录 adapter success/failure、latency、citation、artifact 和 LLM token usage。
- Done: `/observability/metrics`、`/observability/dashboard`、`/observability/metrics/prometheus` 已在 driver/console server 暴露。
- Done: `/console/api/observability/metrics`、`/console/api/observability/dashboard` 已在 console 路由暴露。
- Done: `scripts/ci_check.sh` 聚合 unit test、intent eval、schema drift、DB migration smoke、MCP/Sandbox smoke。
- Done: `scripts/run_local_stack.sh` 一键启动 driver + console + mock MCP + mock Sandbox。

## Todo

### 服务级端到端

- Todo: 增加完全离线 ResourceService mock，返回本地 A2A AgentCard 和 auth config。
- Todo: 增加完全离线 AppCenter TaskServer mock，覆盖 CreateTask / UpdateTask / GetTask。
- Todo: 增加 LLM mock 或 fake model runner，让 `/create_task` 到 `/run_task` 可本地端到端回放。
- Todo: 长程任务通知当前是进程内注册，生产需要持久化到 TaskServer 或 product DB，支持服务重启后继续提醒。

### 能力实现

- Todo: MCP adapter 接入真实企业 secret vault、OAuth2 refresh、mTLS（接口已留）和管理后台。
- Todo: 实现真实 AI Search adapter，包括 query rewrite、搜索 provider、来源去重和引用整理。
- Todo: 实现企业知识 adapter，统一知识库 scope、检索策略和 citation 输出。
- Todo: File QA 生产化：把 `InMemoryChunkIndex` (TF-IDF) 替换为 viking / pgvector / 自研向量检索；`InMemoryFileMetadataStore` 替换为持久化 store（sqlite/pg）。
- Todo: Multimodal 生产化：接真实 OCR/VLM describer；音视频转写仍待实现（接口已显式拒绝）。
- Todo: 实现个人任务 adapter，包含待办、提醒、周期任务和确认流程。
- Todo: Sandbox HTTP backend 真实对接（`HTTPSandboxClient` 已完成，需要后端 Skill Runner 服务）；K8s Job backend 待实现。

### Intent 准确率

- Todo: 增加 LLM-based structured classifier，输出 `IntentDecision`。
- Todo: 增加 slot filling，例如客户名、时间、文件范围、输出格式。
- Todo: 增加高风险动作确认节点，把 `need_confirmation` 变成可恢复的确认/取消状态机。
- Todo: 把 `scripts/run_intent_evals.py` 接入 CI。
- Todo: 增加按租户维护的 few-shot 样例和线上纠错回流。

### 数据库治理

- Todo: 增加 repository/read model 层，所有查询方法强制 `account_id` 入参。
- Todo: 只有当产品功能明确需要时，再新增 `chat_threads/message_projections/tasks/files/artifacts`。

### 多租隔离

- Todo: Direct Chat 的 IntentAgent 直接回答 runner 也切换为 per-account runner，或明确关闭 direct answer 的长期记忆自动写入。
- Todo: KnowledgeBase 增加 per-account index/scope factory，与长期记忆隔离策略一致。
- Todo: Adapter 层继续补 account-level authz hook，调用外部 MCP/A2A/Search 前校验租户权限策略。
- Todo: 增加跨租户读取拒绝测试，覆盖 repository 查询路径。

### Console 上下文压缩遗留

- Todo: ADK `/run` 与 `/run_sse` 复用同一 SessionContextManager policy / checkpoint storage；本期只在 Console `/api/submit` 链路实现。
- Todo: 接入生产 tokenizer（tiktoken / Volcano tokenizer）替换 `approx_tokens` 的 char-based 估算（当前 CJK ÷1.8 / 非 CJK ÷4 仍是经验近似）。
- Todo: 摘要质量 eval：跑一轮 LLM-backed summarizer 之后，针对"未确认动作不能写成已批准"等规则做样本回归。
- Todo: 分布式 checkpoint store（多副本部署时 sqlite 不可共享），同时考虑长期保留窗口和 compaction 历史审计。

### 观测生产化

- Todo: 接 OpenTelemetry exporter，把 `trace_id` 扩展成真实 span tree。
- Todo: 接 Prometheus client / Grafana dashboard / Alertmanager，而不是只用进程内 registry。
- Todo: Planner、IntentAgent、A2A、TaskServer callback 增加更细粒度 span 和 SLI。
- Todo: LLM 成本指标接 provider/model 价格表自动计算。
