# ArkClaw Lite Entry Agent Implementation Notes

本文件记录本轮重构新增的核心代码设计，并用中文注释说明扩展点。完整设计文档见 `docs/module-design.md`。

## 安全合规铁律：多租隔离、禁止越权、禁止本机执行

这些规则优先级高于功能实现、调试便利和兼容旧接口。任何新模块、新 adapter、新接口都必须先满足这些约束，再谈能力扩展。

### 铁律 1：accountId 不是可信身份

- 不能直接相信请求体、query string、模型上下文或工具参数里的 `accountId` / `userId`。
- 生产环境必须由可信网关、认证层或服务端配置注入租户身份，例如 `x-account-id`、`x-user-id` 或受控环境变量。
- 请求体里的 `accountId` / `userId` 只能作为一致性校验字段；只要和可信身份不一致，必须拒绝。
- 禁止为了“方便本地调试”在生产路径中回退到用户可控的 `accountId`。

当前代码约束：

- `account.resolve_tenant_identity()` 统一解析可信身份。
- `SUPERVISOR_REQUIRE_TRUSTED_IDENTITY=true` 时，缺少可信身份会拒绝请求。
- `create_task`、`run_task`、`/tasks/{task_id}/status` 都必须走统一租户身份解析。
- `run_local_dev.sh` 仅在本地 smoke test 时设置 `SUPERVISOR_REQUIRE_TRUSTED_IDENTITY=false`。

### 铁律 2：所有查询和执行必须带租户边界

- TaskServer 的 `CreateTask`、`UpdateTask`、`GetTask` 必须带 `AccountID` 和 `UserId`。
- 本地任务状态缓存 key 必须至少包含 `account_id:user_id:task_id`，禁止只按 `task_id` 查询。
- Memory、Knowledge、文件、任务、artifact、adapter 调用都必须透传 `account_id`。
- 所有非 A2A adapter 执行前必须校验 `account_id/user_id/session_id/task_id/step_id`，缺一项都必须拒绝执行。
- 长期记忆默认按 `account_id` 生成独立 index；除非明确迁移旧系统，禁止使用 shared memory。
- 企业知识、文件问答、多模态等后续 adapter 必须做租户 scope 校验，不能仅依赖 prompt 约束。

当前代码约束：

- `TenantScopedLongTermMemoryFactory` 默认使用 `{base_index}__acct_{account_id}`。
- `Executor`、`Planner`、`Summary`、`Orchestrator` 都会在执行链路透传 `account_id`。
- `CapabilityRegistry` 只是能力目录，不是授权系统；真实 adapter 必须再次校验租户 scope。
- `adapter_contract.require_adapter_context()` 是 adapter 边界的强制校验入口，新增 adapter 必须复用。

### 铁律 2.1：adapter 返回结构必须统一可追踪

- adapter 结果必须保留 executor 兼容字段：`state/result/artifact_id/artifacts/metadata`。
- adapter 结果必须在 `metadata.sources` 中说明信息来源，例如 `file`、`mcp_tool`、`sandbox_skill`。
- 有可引用文本时必须在 `metadata.citations` 中返回引用片段，不能只把引用埋进自然语言答案。
- 有产物时必须在 `metadata.artifacts` 中返回产物引用，禁止默认塞完整文件内容或完整上游响应。
- `artifacts` 顶层字段只作为 executor 兼容 JSON 字符串，语义以 `metadata.artifacts` 为准。

当前代码约束：

- `adapter_contract.py` 定义 `SourceRef`、`CitationRef`、`ArtifactRef` 和统一 result builder。
- File QA、Multimodal、MCP、Sandbox adapter 已接入统一返回结构。
- `tests/test_adapter_contract.py` 会校验缺少运行时身份时 adapter 必须拒绝执行。

### 铁律 3：状态查询默认最小披露

- 状态查询默认只能返回状态、时间、错误摘要等最小信息。
- 禁止默认返回完整 TaskServer payload、完整 prompt、完整 plan、完整 artifact、完整外部响应。
- 如确实需要返回完整任务内容，必须有明确参数、可信身份校验和后续权限控制。

当前代码约束：

- `/tasks/{task_id}/status` 默认不返回完整 `task`。
- 只有显式 `includeTask=true` 时才返回 TaskServer payload；后续生产接入 RBAC 后还要继续收紧。

### 铁律 4：Webhook 必须校验来源

- Webhook 回调不能只按 `task_id` 接收终态。
- 必须校验 token、签名或可信来源，否则攻击者可以伪造任务完成、失败或注入 artifact。
- token、签名、Authorization 等敏感信息禁止写入日志。

当前代码约束：

- `DriverServer._verify_webhook_token()` 默认要求 webhook token。
- 支持从 `x-webhook-token`、`Authorization: Bearer ...`、query `token` 或 payload `token` 中读取。
- token 不匹配时拒绝处理 webhook。

### 铁律 5：runtime 越界风险必须进 sandbox

SuperAgent 本体是编排层，不是执行本机系统操作的工具。凡是可能影响当前 runtime 或宿主环境的任务，都必须提交给受控 sandbox 或远程受控能力执行。

必须进 sandbox 的任务：

- 文件系统：读写本地文件、删除文件、批量改目录、解析本机路径。
- 命令执行：Bash、Shell、Python 脚本、任意代码执行。
- 系统资源：进程、端口、CPU/内存、systemctl、Docker、K8s。
- 文档/数据处理：需要真实打开、转换、写入产物的任务。

当前代码约束：

- `capabilities.py` 默认只暴露 `web_search` 和 `execute_skills`，不暴露 `run_code`。
- `SUPERVISOR_SKILLS_MODE` 默认是 `skills_sandbox`。
- 内置 `skills/sandbox_delegate/SKILL.md` 作为系统级动作委托入口。
- `IntentAgent` / `PlanAgent` 的系统提示要求越界风险任务只能规划为 sandbox 或远程能力。
- `Executor` 对 A2A 和非 A2A adapter 执行前都会调用 `ToolPermissionMatrix.enforce()`，默认拒绝 `direct_filesystem`、`direct_shell`、`system_resource`。

禁止事项：

- 生产环境禁止设置 `SUPERVISOR_ENABLE_LOCAL_RUN_CODE=true`。
- 新 adapter 不得在当前进程里直接执行 Shell、Python、文件写入或系统控制。
- 需要执行这类动作时，adapter 只能把任务转交给 sandbox 服务，并返回 sandbox 的任务 ID、状态、日志摘要和 iDriver 产物路径。

### 铁律 6：日志不能泄密，错误不能越权泄露

- `INFO`、`WARNING`、`ERROR` 禁止打印 API key、AK/SK、Authorization、token、完整 prompt、完整企业知识、完整文件内容、完整 payload。
- 错误响应默认只能返回摘要，不能把上游原始异常、鉴权细节、租户内部数据结构直接透出。
- 排障需要完整 payload 时只能用 `DEBUG`，并且必须先脱敏。

当前代码约束：

- `logging_config.configure_supervisor_logging()` 会将 `WARNING`、`ERROR`、`EXCEPTION` 单独写入 `logs/supervisor.warn-error.log`。
- 日志入口对常见 `api_key`、`access_key`、`secret_key`、`Authorization`、`token`、`Bearer ...`、`sk-...` 做兜底脱敏。

### 铁律 6.5：会话上下文与压缩

聊天历史是租户数据。任何"模型多轮上下文"或"自动压缩"链路都必须：

- 走 `SessionContextManager`（`session_context.py`）构造模型输入，不允许在 route handler 里手写 history 拼接逻辑。
- 上下文 scope 唯一键是 `(account_id, user_id, session_id, thread_id)`。**读、写、压缩、删除 checkpoint 的全部路径都必须 4 字段同时校验**；只凭 `thread_id` 或 `session_id` 查询都属于越界。
- 请求 `session_id` 与 thread 持久化 `session_id` 不一致时必须显式拒绝（`SessionMismatch` → HTTP 409），不能"自动选当前"。
- 原始 `chat_messages` 与 ADK events 是 authoritative。`session_context_checkpoints` 是 additive 优化层，压缩失败必须降级到 truncation；任何路径都不允许删除或重写原始对话与事件。
- Summary 不得改写权限、审批状态、sandbox 策略；`_scrub_summary` 是兜底，但业务侧 prompt 必须明确禁止。
- 压缩日志只能在 `INFO` 输出 scope / 范围 / 数量 / 耗时 / checkpoint_id；原文、summary 文本只允许 `DEBUG`。
- 新的对话入口（包括未来的 ADK `/run` / `/run_sse` 整合）必须复用同一 policy + checkpoint store；不允许各自再发明一个压缩协议。

当前代码约束：

- `session_context.SessionContextManager` 是唯一 LLM 多轮上下文入口；`build_context()` / `compact_session()` 在每次调用前都重新校验 scope。
- `SessionContextPolicy` 已切到 token-based v2：`approx_tokens()` CJK-aware（CJK 字符 ÷1.8，非 CJK ÷4），压缩触发为 OR-trigger（绝对 token 上限 `compact_trigger_tokens` 或剩余窗口比例 `compact_trigger_remaining_ratio`），任意一条命中即压缩。
- `console_threads.{InMemoryThreadStore, SqliteThreadStore}.append_checkpoint` 严格按 4 字段拒绝跨账号 / 跨 session 写入。
- `clear_messages` 与 `soft_delete_thread` 同步删除该 thread 的 checkpoint，防止摘要指向已删 message。
- `session_summarizer.LLMSummarizer` 是生产 Summarizer 实现；默认通过 `console_routes._default_summarizer()` 选择（`SUPERVISOR_CONTEXT_SUMMARIZER=noop` 强制关闭，`MODEL_AGENT_API_KEY` 配置真实 key 时启用 LLM，否则诚实回落到 `NoopSummarizer`）。系统提示明确禁止改写权限/审批/sandbox 策略、禁止编造事实、禁止跨 thread 引用；超时/解析失败/缺 key/网络错误时降级为空结果。
- 默认 `NoopSummarizer` 返回空，manager 拒绝持久化空 checkpoint，行为诚实。

### 铁律 7：产品层先走统一提交入口

- 前端聊天窗口默认优先调用 `/submit`，不要在 UI 层用关键词硬判断 `/run_sse`、`/run` 或 `/create_task`。
- `/submit` 必须先做 `resolve_tenant_identity()`，再做 `TenantIntentRouter` + `IntentGrounder`。
- `mode=sse` / `mode=sync` 只代表下一步对话传输方式；`mode=task` 才会创建后台任务并返回 `task_id`。
- `mode=clarify`、`mode=confirm`、`mode=unsupported` 必须在产品层直接展示给用户，禁止继续提交执行。
- `submit_plan_task` 的 grounding 结果是硬门禁；当前租户未启用能力、高风险未确认、信息不足时，不允许创建后台 Plan 任务。

### 铁律 8：长程任务通知不能绕过租户和安全边界

- 长程任务回调注册必须先走 `resolve_tenant_identity()`；禁止只按 `task_id` 注册或触发通知。
- 通知 payload 只能包含任务状态、时间、错误摘要等最小信息，禁止默认带完整 prompt、plan、artifact 或上游响应。
- `callbackUrl` 必须是绝对 `http(s)` URL；生产环境必须配置通知网关 allowlist，例如 `SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS`。
- `callbackHeaders` 可能包含通知侧 token，禁止写入日志。
- 当前进程内通知只适合本地和 MVP；生产长程提醒必须持久化，并由独立 worker 调度，避免服务重启丢提醒。

## 本地启动和 API Key

配置入口：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
cp .env.example .env
```

模型 key 放在 `.env`：

```bash
MODEL_AGENT_NAME=doubao-seed-1-6-250615
MODEL_AGENT_PROVIDER=openai
MODEL_AGENT_API_BASE=https://ark.cn-beijing.volces.com/api/v3/
MODEL_AGENT_API_KEY=<你的模型API Key>
```

真实调用 ResourceService / AppCenter TaskServer 时再配置：

```bash
VOLCENGINE_ACCESS_KEY=<你的AK>
VOLCENGINE_SECRET_KEY=<你的SK>
Region=cn-beijing
SUPERVISOR_RESOURCE_IDS=<resource-id-1>,<resource-id-2>
```

本地只跑服务和 `/health` 时：

```bash
bash scripts/run_local_dev.sh
```

脚本会默认关闭 Memory/Knowledge 外部依赖，并把 `SUPERVISOR_RESOURCE_IDS` 显式置空，跳过 ResourceService 拉取。
它还会注入 `MODEL_AGENT_API_KEY=local-dev-placeholder`，只保证服务能启动和 `/health` 可测；真实 Chat / Planner 必须改成有效模型 key。

## 重要开发规则：日志规范

日志是排障、链路追踪和多租户审计的基础，所有核心模块必须遵守下面规则。

### 日志落盘

统一入口：`logging_config.configure_supervisor_logging()`。

默认文件：

```text
logs/supervisor.log             # 全量日志，包含 INFO/WARNING/ERROR
logs/supervisor.warn-error.log  # 只包含 WARNING/ERROR/EXCEPTION
```

所有日志必须带 `trace_id`。HTTP 请求入口会自动生成或透传 `X-Trace-Id`，并把同一个 `trace_id` 注入：

- response header：`X-Trace-Id`
- `logs/supervisor.log`
- `logs/supervisor.warn-error.log`
- ProgressEvent：chat / intent / adapter / task 状态事件
- adapter metadata：用于关联 artifact / citation / tool call

可配置环境变量：

```bash
SUPERVISOR_LOG_DIR=logs
SUPERVISOR_LOG_LEVEL=INFO
SUPERVISOR_LOG_ROTATION="50 MB"
SUPERVISOR_LOG_RETENTION="14 days"
SUPERVISOR_LOG_COMPRESSION=gz
```

`run_local_dev.sh` 会默认打开这套配置。`logs/` 和 `*.log` 不提交到 git。

### 日志级别定义

- `DEBUG`：只放完整 payload、prompt、plan、A2A response、LLM request、上下文正文等高体积或敏感内容。默认生产不打开。
- `INFO`：记录正常业务里程碑，只能包含可追踪摘要，例如 `event`、`account_id`、`user_id`、`session_id`、`task_id`、`step_id`、耗时、数量、状态。
- `WARNING`：记录可恢复但需要关注的问题，例如重试、轮询失败、配置降级、跳过非法请求、外部服务短暂不可用。
- `ERROR`：记录当前任务或子步骤失败，但服务仍可继续运行的问题。
- `EXCEPTION`：记录带堆栈的异常。必须包含 `event` 和任务上下文字段。

### 日志格式规则

业务日志必须使用结构化 key-value 事件，不写自然语言流水账：

```python
logger.info(
    "event=run_task.plan_loaded task_id={} account_id={} user_id={} plan_chars={}",
    task_id,
    account_id,
    user_id,
    len(plan),
)
```

不要这样写：

```python
logger.info(f"the task {task_id} plan is {plan}")
```

原因：

- `plan`、`prompt`、`payload` 可能很大，也可能包含用户数据。
- f-string 会提前格式化，不利于日志库做结构化处理和延迟格式化。
- 自然语言日志很难按 `event/task_id/account_id` 检索。

### 必带追踪字段

后台任务链路必须尽量带：

```text
event
trace_id
account_id
user_id
session_id
task_id
step_id
capability_type
capability_name
```

A2A / MCP / AI Search 等外部调用必须尽量带：

```text
event
trace_id
task_id
step_id
provider
endpoint/base_url
http_status
retry_count/poll_count
latency_ms
```

### 敏感信息规则

禁止在 `INFO`、`WARNING`、`ERROR` 中打印：

- API key、AK/SK、Authorization header、webhook token。
- 完整用户 prompt、完整企业知识片段、完整文件内容。
- 完整 TaskServer payload、完整 A2A response、完整 LLM request。

如果排障必须保留完整内容，只能放 `DEBUG`，并优先做长度控制或脱敏。

统一日志入口会对常见 `api_key`、`access_key`、`secret_key`、`Authorization`、`token`、`Bearer ...`、`sk-...` 做最后一层自动脱敏；但这只是兜底，业务代码仍然不能主动把密钥、完整 prompt、完整企业知识或文件内容写入日志。

### Warning/Error 文件要求

所有 `logger.warning()`、`logger.error()`、`logger.exception()` 会自动写入：

```text
logs/supervisor.warn-error.log
```

排障优先顺序：

1. 先看 `logs/supervisor.warn-error.log` 定位失败点。
2. 用其中的 `trace_id` / `task_id` / `session_id` / `account_id` 去 `logs/supervisor.log` 找完整上下文。
3. 需要 payload 时临时把 `SUPERVISOR_LOG_LEVEL=DEBUG`，复现后再恢复 `INFO`。

### 生产 SRE 观测铁律

- `trace_id` 必须串起 chat、intent、plan、step、adapter、artifact；缺 trace 的新链路不能合入。
- HTTP、adapter、LLM、retrieval、artifact 都必须记录指标，最少包含成功/失败、耗时、数量和模型 token。
- WARNING / ERROR 必须可被独立检索，且不能泄漏 token、AK/SK、完整 prompt、企业知识全文或文件内容。
- Dashboard 至少展示成功率、p95 延迟、token、成本、检索命中、工具失败率和当前告警。
- CI 必须跑 unit test、intent eval、adapter contract、schema drift、smoke test。
- 数据库变更必须走 migration runner；`schema.sql` 只是 snapshot，不是生产升级入口。
- 本地一键启动必须稳定覆盖 driver + console + mock MCP + mock Sandbox。

当前实现：

- `observability.py` 提供统一 trace context、HTTP middleware、metrics registry、dashboard、alerts。
- `GET /observability/dashboard`、`GET /observability/metrics`、`GET /observability/metrics/prometheus` 暴露服务级观测。
- `GET /console/api/observability/dashboard`、`GET /console/api/observability/metrics` 暴露 console 观测。
- `scripts/ci_check.sh` 聚合 CI 检查。
- `scripts/run_local_stack.sh` 一键启动本地完整栈。

### CI Pipeline 铁律：生成代码必须本地过 ruff + pyright

仓库根目录的 `.codebase/pipelines/` 定义了两条 GitLab CI pipeline，每次 push / MR 都会跑。任何代码变更（包括 AI 生成的代码）合入前必须**本地先跑通**这两条，不要让 CI 当 lint 工具用。

**1. `python-format-check.yml`** — 强制版本和规则：

| 工具 | 版本 | 命令 | 通过条件 |
|---|---|---|---|
| ruff (lint) | `0.6.9` | `ruff check --output-format=github` 跑在 `git diff origin/master HEAD` 命中的 `*.py` | 0 errors |
| ruff (format) | `0.6.9` | `ruff format --check --diff` 跑在同一份变更列表 | 0 diff |
| pyright | `1.1.385` | `xargs pyright < changed_py.txt` | 0 errors（warning 不阻塞） |

ruff 配置在 `pyproject.toml::[tool.ruff]`：`target-version = "py39"`, `line-length = 120`, `select = ["E", "F", "I"]`。pyright 配置在仓库根 `pyrightconfig.json`：基本模式 + 外部 SDK 误报降级为 warning + tests/scripts 子目录进一步放宽。

**2. `super-agent-eval.yml`** — MR 触发，自动 build `agents/supervisor` 的 Docker image 并跑 AgentKit runtime 评测。无法本地复现，但要求 image build 成功，所以 `agents/supervisor/Dockerfile` 不能被破坏。

**生成 / 修改 Python 代码后必跑（一键脚本）**：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery
git diff --name-only --diff-filter=ACMR origin/master HEAD | grep -E '\.py$' > /tmp/changed_py.txt
xargs ~/.local/bin/ruff check --fix < /tmp/changed_py.txt
xargs ~/.local/bin/ruff format < /tmp/changed_py.txt
xargs ~/.local/bin/ruff check < /tmp/changed_py.txt           # 必须 "All checks passed!"
xargs ~/.local/bin/ruff format --check < /tmp/changed_py.txt  # 必须 "X files already formatted"
xargs pyright < /tmp/changed_py.txt                            # 必须 "0 errors"
```

（本地若没装 0.6.9：`pip install --user "ruff==0.6.9" "pyright==1.1.385"`，再用 `/Users/liyi/.local/bin/ruff` 而不是 pyenv shim 的新版。）

**常见错误怎么处理**：

- `I001 import sort` / `F401 unused import` / `F841 unused local`：直接 `ruff check --fix` 自动修。
- `E501 line too long (>120)`：能拆就拆；**prompt / SQL / 长 URL** 等不能自然换行的，加 `# noqa: E501`。
- `E402 module-level import not at top`：测试里 `install_test_stubs()` 之后才能写 supervisor 包的 import，这是合法 pattern，加 `# noqa: E402`；其他位置都应该把 import 提上去。
- `E741 ambiguous variable name`：禁用单字母 `l` / `I` / `O`，改名即可。
- `reportOptionalMemberAccess`（pyright）：测试里 `self.assertIsNotNone(x)` 不会缩窄类型；在那行下面加 `assert x is not None  # narrow for pyright`，既保留运行时检查又能让 pyright 缩窄。
- `reportArgumentType` / `reportCallIssue` 针对外部 SDK（veADK / langgraph / google-adk）：通常是 stub 版本和运行时不一致，已在 `pyrightconfig.json` 中降为 warning，不阻塞。
- `reportMissingImports` 出现在 `agents/supervisor/*` 内部：检查 `extraPaths` 和 `[tool.setuptools.packages.find]`，正常情况下 pyright 应该能解析；如果是 IDE 本地误报、CI 实际通过，可忽略。

**禁止事项**：

- 禁止给 `ruff` 或 `pyright` 写"宽容化"全局配置来掩盖真实错误（例如全局关掉 `reportArgumentType`、给所有 import 加 `# noqa`）；只允许针对外部 SDK / 测试 mock 系统性放宽。
- 禁止 commit 时跳过 hook（`--no-verify`），CI 同样会跑一遍。
- 禁止使用 `# type: ignore` 兜底真实的类型 bug；只对外部 SDK stub 误报 / 测试 mock 用。

**CI 失败排障路径**：

1. 看 CI 日志的 `ruff check` / `ruff format check` / `pyright` 三步输出，定位文件 + 行号。
2. 用上面的"必跑脚本"在本地复现。
3. 修完再跑一遍，**全部 green 后再 push**。

## 1. CapabilityDescriptor

位置：`capability_registry.py`

```python
class CapabilityType(str, Enum):
    # A2A 子智能体能力，兼容现有 ResourceService + AgentCard 调用链路。
    A2A = "a2a"

    # MCP 工具服务能力，后续可接入 MCP server discovery 和 tool schema。
    MCP = "mcp"

    # 开放域 AI 搜索能力，用于联网搜索、事实补全、来源整理。
    AI_SEARCH = "ai_search"

    # 企业知识检索能力，用于私域知识库、制度文档、产品资料等 RAG 场景。
    ENTERPRISE_KNOWLEDGE = "enterprise_knowledge"

    # 文件问答能力，用于 PDF、Word、PPT、表格、图片 OCR 等文件检索问答。
    FILE_QA = "file_qa"

    # 多模态理解能力，用于图片、图表、音频、视频等内容解析。
    MULTIMODAL = "multimodal"

    # 个人任务能力，用于待办、提醒、长任务、周期任务等个人工作流。
    PERSONAL_TASK = "personal_task"

    # 本地汇总节点，兼容现有 summary_agent。
    SUMMARY = "summary"
```

```python
@dataclass(frozen=True)
class CapabilityDescriptor:
    # Planner 可引用的能力名，必须稳定且唯一。
    name: str

    # 能力类型决定 Executor 选择哪个 adapter 执行。
    type: CapabilityType | str

    # 给 IntentAgent / PlanAgent 的能力说明。
    description: str = ""

    # 能力入口地址：A2A URL、MCP server URL、搜索服务地址等。
    endpoint: str = ""

    # MCP、强结构工具、文件问答等能力可以在这里声明输入 schema。
    input_schema: dict[str, Any] | None = None

    # 每个能力自己的鉴权信息，避免散落在业务逻辑里。
    auth_config: dict[str, Any] | None = None

    # 扩展元信息，例如 agent_card_id、租户配置、版本、标签等。
    metadata: dict[str, Any] = field(default_factory=dict)

    # 来源标记，例如 resource_service、builtin、mcp_registry。
    source: str = ""
```

## 2. CapabilityRegistry

位置：`capability_registry.py`

```python
class CapabilityRegistry:
    def register(self, capability: CapabilityDescriptor) -> None:
        # 所有能力都通过统一注册入口进入系统。
        # 后续 Agent Gallery、MCP registry、企业知识库、文件系统都可以调用这里。
        name = capability.name.strip()
        if not name:
            raise ValueError("capability name cannot be empty.")

        # 按 name 建索引，供 Planner/Executor 精确查找。
        self._by_name[name] = normalized

        # 按 type 建索引，供 UI、权限、adapter 分组展示或路由。
        self._by_type[type_value] = existing

    def describe_for_planner(self) -> str:
        # 生成给 PlanAgent 的能力列表。
        # 这样 Planner 不需要知道能力来自 A2A、MCP 还是 builtin，只看统一描述。
        lines = []
        for capability in self.list():
            lines.append(f" - {capability.name} [{capability.type_value}]：{description}")
        return "\n".join(lines)
```

默认注册：

```python
def build_default_capability_registry(sub_agents: list[Any]) -> CapabilityRegistry:
    # 先注册系统内置能力：ai_search、enterprise_knowledge、file_qa、multimodal、personal_task。
    # 再把 ResourceService 拉到的 A2A 子智能体合并进去。
    return build_builtin_capability_registry().merge(
        build_registry_from_sub_agents(sub_agents)
    )
```

## 3. AdapterRequest / CapabilityAdapter

位置：`capability_registry.py`

```python
@dataclass(frozen=True)
class AdapterRequest:
    # 当前要执行的能力描述。
    capability: CapabilityDescriptor

    # 主任务和当前 step，用于追踪、日志和 TaskServer 写回。
    task_id: str
    step_id: str

    # 租户、用户、会话上下文，adapter 做权限判断时需要。
    account_id: str
    user_id: str
    session_id: str = ""

    # 用户原始目标、当前 step prompt、注入后的依赖上下文。
    root_goal: str = ""
    task_prompt: str = ""
    context: str = ""

    # 上游依赖 step id。
    deps: list[str] = field(default_factory=list)
```

```python
class CapabilityAdapter(Protocol):
    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        # 所有非 A2A 能力都实现这个协议。
        # 返回值会被 Executor 归一化为 state/result/artifact_id/artifacts。
        ...
```

## 4. Planner 输出兼容层

位置：`planner/planner.py`

```python
class PlanningTask(BaseModel):
    # 旧字段保留，已有 A2A plan 不需要改。
    sub_agent: str = Field(default="", description="兼容旧计划的 A2A 子 agent 名称；A2A 任务必须填写。")

    # 新字段用于统一能力调度。
    # 例如 capability_type=mcp, capability_name=calendar_mcp。
    capability_type: str = Field(default=CapabilityType.A2A.value)
    capability_name: str = Field(default="")
```

Planner 提示词现在使用：

```python
dispatch_lines = self.capability_registry.describe_for_planner()
```

中文说明：

- 现有 A2A 子智能体仍然显示为 `agent_name [a2a]`。
- AI Search、企业知识、文件问答、多模态、个人任务也会显示为统一能力。
- Planner 可以继续输出旧的 `sub_agent`，也可以输出新的 `capability_type/capability_name`。

## 5. Executor 分发层

位置：`executor/executor.py`

```python
@dataclass
class PlanningTask:
    # 旧字段：A2A 子智能体名。
    sub_agent: str

    # 新字段：统一能力类型和能力名。
    capability_type: str = CapabilityType.A2A.value
    capability_name: str = ""
```

```python
class Executor:
    def __init__(..., capability_registry=None, adapters=None):
        # capability_registry 保存所有可调用能力。
        self.capability_registry = capability_registry or build_default_capability_registry(sub_agent_list)

        # adapters 保存 type -> executor adapter。
        # 例如 {"mcp": McpAdapter(...), "ai_search": AISearchAdapter(...)}。
        self.adapters: dict[str, CapabilityAdapter] = dict(adapters or {})

    def register_capability(self, capability: CapabilityDescriptor) -> None:
        # 运行时动态注册能力，给 Agent Gallery / MCP discovery 预留入口。
        self.capability_registry.register(capability)

    def register_adapter(self, capability_type, adapter) -> None:
        # 运行时动态注册 adapter，给后续插件化执行器预留入口。
        self.adapters[type_value] = adapter
```

核心分发逻辑：

```python
if self._is_summary_task(task):
    # summary_agent 仍然走本地 SummaryAgent。
    result = self.summary_invoke_node(...)
elif self._is_a2a_task(task):
    # A2A 任务完全兼容旧链路，继续调用 claw_invoke_node。
    result = await self.claw_invoke_node(...)
else:
    # MCP、AI Search、企业知识、文件问答、多模态、个人任务都走 adapter。
    result = await self._invoke_registered_capability(...)
```

非 A2A 执行：

```python
async def _invoke_registered_capability(...):
    # 根据 capability_name 找到统一能力描述。
    capability = self.capability_registry.get(capability_name)

    # 根据 capability.type 找到对应 adapter。
    adapter = self.adapters.get(capability.type_value)

    # 复用现有 context_engine，把上游依赖结果注入当前 step。
    dependency_context = build_dependency_context(...)
    message_text = build_subtask_message(...)

    # 调用 adapter，并归一化结果。
    result = await adapter.execute(AdapterRequest(...))
    normalized = self._normalize_adapter_result(result)
```

## 6. 如何新增一个 MCP 能力

示例：

```python
registry.register(
    CapabilityDescriptor(
        name="calendar_mcp",
        type=CapabilityType.MCP,
        description="日历 MCP 工具，用于创建和查询会议日程。",
        endpoint="mcp://calendar",
        input_schema={...},
    )
)

executor.register_adapter(CapabilityType.MCP, McpAdapter(...))
```

Planner 可输出：

```json
{
  "sub_task_id": "1",
  "sub_task_name": "创建会议",
  "capability_type": "mcp",
  "capability_name": "calendar_mcp",
  "task_prompt": "创建一个下周会议日程。",
  "deps": []
}
```

## 7. 如何新增 AI Search

示例：

```python
executor.register_adapter(CapabilityType.AI_SEARCH, AISearchAdapter(...))
```

Adapter 需要负责：

- query rewrite
- search provider 调用
- 来源整理
- 结果去重
- 上下文压缩
- 返回统一 `state/result/artifact_id/artifacts`

## 8. 当前兼容性

- 旧 A2A plan 不需要修改。
- 旧 `summary_agent` 行为不变。
- 新能力必须先注册 `CapabilityDescriptor` 和对应 adapter。
- 如果 Planner 输出了未注册能力，Executor 会在 DAG 校验时失败。
- 如果能力已注册但 adapter 未注册，Executor 会提示缺少 adapter。

## 9. 多租隔离要求

入口 Agent 是多租户系统，`account_id` 是最高优先级隔离边界。所有模块都必须遵守：

- 所有会话、消息、任务、文件、artifact、intent event、能力启用关系都必须显式携带 `account_id`。
- 查询、更新、删除用户数据时必须带 `account_id` 条件；不能只依赖 `user_id`、`session_id` 或 `task_id`。
- IntentAgent 只能读取当前 `account_id` 的业务词典、路由策略和已启用能力。
- PlanAgent 只能看到当前租户可用能力，不允许规划未启用能力。
- Executor 调用 A2A、MCP、AI Search、企业知识、文件问答、多模态、个人任务 adapter 时，必须把 `account_id` 放进 `AdapterRequest`。
- KnowledgeBase、文件索引、搜索索引和长期记忆索引都必须按 `account_id` 做 scope，默认不能共享。
- TaskServer / AppCenter 请求必须透传解析后的 `account_id`，回写 runtime update 时也必须保留该边界。
- 本地 SQLite product schema 只保留最小租户表、能力表和 Intent 审计表；后续新增表时必须显式包含 `account_id` 并设计跨租隔离约束。

长期记忆默认按租户独立索引：

```python
@dataclass(frozen=True)
class MemoryScopeSettings:
    # 默认开启租户隔离；本地调试或历史兼容才允许 shared。
    enabled: bool = True
    mode: str = "per_account_index"

    # 每个 account_id 生成一个独立长期记忆 index。
    index_template: str = "{base_index}__acct_{account_id}"
```

```python
class TenantScopedLongTermMemoryFactory:
    def get(self, account_id: str = ""):
        # account_id 会先做安全归一化，避免把特殊字符带入后端 index 名。
        safe_account_id = _safe_scope(account_id)

        # 默认每个租户一个独立 index，避免长期记忆串租。
        index = self.settings.index_template.format(
            base_index=self.base_index,
            account_id=safe_account_id,
            app_name=_safe_scope(self.app_name),
        )

        # 同一 account_id 复用同一个 memory 实例，降低连接和初始化成本。
        if safe_account_id not in self._cache:
            self._cache[safe_account_id] = self._build_memory(index)
        return self._cache[safe_account_id]
```

运行时约定：

- `SUPERVISOR_MEMORY_TENANT_ISOLATION=per_account_index` 是默认值。
- `SUPERVISOR_MEMORY_INDEX_TEMPLATE` 可定制索引模板，例如 `{app_name}_{base_index}_{account_id}`。
- `SUPERVISOR_MEMORY_TENANT_ISOLATION=shared` 仅用于历史兼容或单租户本地调试，不建议生产开启。

当前已按 `account_id` 使用租户长期记忆 runner 的模块：

- `PlanAgent`
- `SummaryAgent`
- `SupervisorOrchestrator` completion verifier

Direct Chat 的 IntentAgent 仍应继续减少自动写长期记忆，或在后续把 ADK 直接回答 runner 也切换为 per-account runner。

## 10. ADK Session 与产品库边界

`sessions`、`events`、`app_states`、`user_states` 不在 supervisor product schema 中重建，统一交给 Google ADK / veADK SessionService 管理。

```python
class ShortTermMemory(VeadkShortTermMemory):
    # local / sqlite / postgresql / database 走 veADK 和 ADK 的 session service。
    # api 是本项目补充的远端 session-server adapter。
    backend: Literal["local", "mysql", "sqlite", "postgresql", "database", "api"] = "local"
```

当前产品库只保存 ADK 不负责的最小业务对象：

```text
tenants
users
capabilities
tenant_capabilities
intent_events
```

设计原则：

- ADK session/event 是运行时权威记录。
- Supervisor product DB 先只做租户、租户用户、能力开关、Intent 审计。
- 不提前创建 Chat 线程、消息投影、任务缓存、文件、artifact 表。
- 后续新增 product 表时，必须先说明它和 ADK session/event 的权威边界。
