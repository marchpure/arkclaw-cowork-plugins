# Local Testing And Usage

这份文档用于快速上手 `agents/supervisor`：先跑不依赖外部服务的本地测试，再说明如何启动服务和做接口 smoke test。

## 测试层级

建议按四层验证：

1. 单元测试：不依赖真实 ResourceService、AppCenter、A2A 子智能体，最适合本地开发。
2. 本地配置 smoke test：验证 capabilities、Session、Memory、Knowledge、skills 配置是否能正常构建。
2.2 **本地 MCP / Sandbox mock**：起两个 FastAPI 进程当真实 MCP server 和 Skill Runner，验证 `MCPAdapter` / `SandboxAdapter` 全链路。
2.3 **File QA / Multimodal 离线管道**：用 in-memory store / TF-IDF index 跑 upload → parse → index → 检索 → citation 全链路，验证 `FileQAAdapter` 三种 scope 和 `MultimodalAdapter` 的 OCR + describer 流。
2.4 **真实文件 parser**：装一个跑一个的 PDF / DOCX / PPTX / XLSX / Image OCR parser；缺依赖优雅跳过。
2.5 **SSE 流式 + 工具进度**：`/stream/task/{task_id}` 推送 4 类事件 + keepalive；浏览器可 `EventSource` 直连。
2.6 **测试控制台 SPA**：一键起 FastAPI + 单页 UI，零云依赖；上传文件 / 跑 MCP / Sandbox / FileQA / Multimodal / 实时看 SSE 全部能在浏览器里跑。
2.7 **观测 smoke**：验证 `trace_id`、dashboard、metrics、alerts、schema drift 和 CI 聚合脚本。
3. 服务级接口测试：启动 FastAPI/ADK 服务，调用 `/health`、`/create_task`、`/run_task`；这层需要云侧依赖或 mock。

最完整的一键本地栈：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
bash scripts/run_local_stack.sh
```

它会同时启动 driver、`/console`、mock MCP、mock Sandbox，并暴露：

```text
http://127.0.0.1:8000/console/
http://127.0.0.1:8000/observability/dashboard
http://127.0.0.1:8000/console/api/observability/dashboard
```

## 1. 跑单元测试

进入 supervisor 目录：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
```

运行全量单测：

```bash
python3 -m unittest discover -s tests
```

当前本地通过结果应类似：

```text
Ran 82 tests in ...s

OK
```

如果看到下面提示，一般是本机 pyenv 权限噪声，不影响测试是否通过：

```text
pyenv: cannot rehash: /Users/liyi/.pyenv/shims isn't writable
```

常用定向测试：

```bash
python3 -m unittest discover -s tests -p 'test_capability_registry.py'
python3 -m unittest discover -s tests -p 'test_executor_app_center_context.py'
python3 -m unittest discover -s tests -p 'test_planner_assurance.py'
```

## 1.1 API Key 和本地配置放哪里

本地配置文件放在 `agents/supervisor/.env`。仓库提供了模板：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
cp .env.example .env
```

最重要的是模型 API key：

```bash
MODEL_AGENT_NAME=doubao-seed-1-6-250615
MODEL_AGENT_PROVIDER=openai
MODEL_AGENT_API_BASE=https://ark.cn-beijing.volces.com/api/v3/
MODEL_AGENT_API_KEY=<你的模型API Key>
```

如果使用 OpenAI 兼容服务，通常改这三项：

```bash
MODEL_AGENT_NAME=gpt-4.1-mini
MODEL_AGENT_PROVIDER=openai
MODEL_AGENT_API_BASE=https://api.openai.com/v1
MODEL_AGENT_API_KEY=<你的OpenAI或兼容服务API Key>
```

外部资源和 TaskServer 相关 key 放这里：

```bash
VOLCENGINE_ACCESS_KEY=<你的AK>
VOLCENGINE_SECRET_KEY=<你的SK>
Region=cn-beijing
```

说明：

- `.env` 已被 `.gitignore` 忽略，不要提交真实 key。
- veADK 会在当前工作目录是 `agents/supervisor` 时自动加载 `.env`。
- 本项目统一用 `.env` 作为本地配置入口，避免同时维护 `.env` 和 `config.yaml` 两套模板。
- 本地只做 `/health` 和基础 UI 联调时，可以不填云侧 AK/SK，并把 `SUPERVISOR_RESOURCE_IDS` 留空。

## 2. 本地配置 Smoke Test

如果只想确认本地 capabilities 能构建，不想连外部 Memory/Knowledge 服务，可以关闭长期记忆和知识库，并使用 local session：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor

SUPERVISOR_SESSION_BACKEND=local \
SUPERVISOR_ENABLE_MEMORY=false \
SUPERVISOR_ENABLE_KNOWLEDGEBASE=false \
python3 examples/capabilities_demo.py
```

这个命令会输出当前 app name、session backend、builtin tools、skills mode 等配置。

## 2.1 初始化本地产品层 SQLite

如果要测试租户、能力开关、Intent 审计等最小产品层数据，可以先初始化本地 SQLite：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db
```

默认路径是：

```text
/tmp/arkclaw_lite_supervisor.db
```

也可以用环境变量：

```bash
export SUPERVISOR_LOCAL_DB_PATH=/tmp/supervisor-dev.db
python3 scripts/init_local_db.py
```

表结构说明见 [database-schema.md](database-schema.md)。

注意：默认只初始化最小产品库，不创建 ADK session 表。ADK / veADK 的 `sessions/events/app_states/user_states` 仍由 `SUPERVISOR_SESSION_BACKEND` 指定的 SessionService 管理。
`scripts/init_local_db.py` 默认使用 `storage/migrations/*.sql` 的 migration runner；`storage/schema.sql` 只作为 snapshot / review 文件。

检查 SQL snapshot 是否和 migration 结果一致：

```bash
python3 scripts/check_schema_drift.py
```

如果需要在同一个 SQLite 文件中查看 ADK session 表结构：

```bash
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db --include-adk-session-schema
```

## 2.2 本地 MCP / Sandbox mock（无云依赖端到端）

当云上 MCP server / Skill Runner 不可用，或者你只想在本机验证
`MCPAdapter` + `SandboxAdapter` 的全链路，可以起项目自带的两个 FastAPI mock。
完整说明 + 故障排查见 [local-mock-mcp-sandbox.md](local-mock-mcp-sandbox.md)，
这里给最小可用方案。

### 2.2.1 一次性依赖

```bash
pip install fastapi uvicorn
```

### 2.2.2 起两个 mock

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
bash scripts/run_local_mocks.sh
```

默认监听：

| 服务 | URL | 自带能力 |
|---|---|---|
| MCP mock | http://127.0.0.1:9000 | 3 个工具：`echo` / `now` / `fail`（验证 happy / 非幂等 / `isError` 三类映射） |
| Sandbox mock | http://127.0.0.1:9100 | 2 个 skill：`echo`（写 artifact）/ `bash_runner`（默认 disabled，需 `SANDBOX_ENABLE_BASH=1`） |

可调环境变量：`MCP_PORT` / `SANDBOX_PORT` / `SANDBOX_IDRIVER_ROOT`（默认 `/tmp/idriver`）/
`SUPERVISOR_LOG_DIR`（默认 `logs/mocks/`）。

健康检查：

```bash
curl -s http://127.0.0.1:9000/healthz
curl -s http://127.0.0.1:9100/healthz
```

### 2.2.3 一次跑通的 smoke 脚本

```bash
python3 scripts/smoke_mcp_sandbox.py
```

它会串行做三件事，全程不需要真实 backend：

1. `tools/list` 列出 `demo.echo / demo.now / demo.fail`。
2. 调 `demo.echo` 看 happy path → `state=completed`；调 `demo.fail` 看错误归一化
   → `state=failed`，`error_class=MCPToolError`。
3. 用 `HTTPSandboxClient` 提交 `echo` skill，验证 artifact 真实落盘到
   `/tmp/idriver/<acct>/<user>/echo.txt`。

期望输出片段：

```text
[mcp] tools=['demo.echo', 'demo.now', 'demo.fail']
[mcp] echo -> state=completed result="hello from supervisor"
[mcp] fail -> state=failed error_class=MCPToolError
[sandbox] echo -> state=completed artifact_count=1
```

artifact 落地验证：

```bash
cat /tmp/idriver/acct-smoke/alice/echo.txt
# hello sandbox
```

### 2.2.4 把 supervisor 主流程接到本地 mock

把以下 env 注入 driver 启动前的 shell（或 `.env`），`Executor` 在
`__init__` 时会自动 `register_adapter`，无需改一行代码：

```bash
# MCP
export SUPERVISOR_ENABLE_MCP=true
export SUPERVISOR_MCP_SERVERS='[
  {
    "server_id": "demo",
    "account_id": "*",
    "transport": "http",
    "endpoint": "http://127.0.0.1:9000",
    "auth": {"mode": "none"},
    "discovery_ttl_seconds": 30,
    "call_timeout_seconds": 10
  }
]'

# Sandbox
export SUPERVISOR_ENABLE_SANDBOX=true
export SUPERVISOR_SANDBOX_BACKEND=http
export SUPERVISOR_SANDBOX_BASE_URL=http://127.0.0.1:9100
export SUPERVISOR_SANDBOX_POLICY='{
  "defaults": {
    "allow_skills": ["echo", "bash_runner"],
    "destructive_skills": ["bash_runner"]
  }
}'
```

启用后，Planner 输出的 `capability_type=mcp` / `skills_sandbox` step 会真实
路由到上面两个 mock，含完整 schema 校验、auth header 注入、超时/重试、
artifact 落地、审计 emit。

### 2.2.5 安全保护

- MCP mock 设置 `MCP_DEMO_TOKEN=xxx` 后启用 bearer 认证（不设置则放行）。
- Sandbox mock 的 `bash_runner` 默认 disabled（403）；启用后还会拒绝
  `rm /`、`rm -rf /`、`sudo`、`mkfs` 等关键词。
- Sandbox mock 强制 `idriver_workdir` 在 `SANDBOX_IDRIVER_ROOT` 下，越界会
  自动 fallback 到 `<root>/sandbox/<uuid>`。

### 2.2.6 对应的单元测试

如果只想验证 adapter 协议（不起 mock），直接跑单元测试：

```bash
python3 -m pytest tests/test_mcp_adapter.py \
                    tests/test_mcp_http_transport.py \
                    tests/test_sandbox_adapter.py \
                    tests/test_sandbox_http_client.py \
                    tests/test_adapter_contract.py \
                    tests/test_executor_mcp_sandbox_metadata.py -v
```

各测试文件覆盖的场景一览（设计完整说明见
[mcp-adapter-design.md](mcp-adapter-design.md) §15 与
[sandbox-execution-design.md](sandbox-execution-design.md) §13）：

| 文件 | 覆盖场景 |
|---|---|
| `tests/test_mcp_adapter.py` (24 case) | discovery 缓存 + allow/deny 过滤、缓存软失效、JSON Schema 校验、bearer / api_key_header / oauth2 / propagate_user_identity、凭据 repr 不泄漏、capability_name 必须 `<server>.<tool>`、入参不匹配 schema、超时不重试 non-idempotent、idempotent 自动重试、`isError=true` 映射、tenant 隔离（enterprise / user_local 双形态）、user-local 强制审批、user-local 禁止传播身份、circuit breaker open / half-open / close |
| `tests/test_mcp_http_transport.py` (8 case) | JSON-RPC 解析、`tools/list` / `tools/call`、401→`MCPAuthError`、429→`MCPRateLimitError`、5xx→`MCPTransportError`、JSON-RPC error block→`MCPProtocolError`、自定义 header 转发 |
| `tests/test_sandbox_adapter.py` (11 case) | 默认 deny、按 account / per-user override 解锁 skill、跨账户拒绝、happy path、`exit_code≠0` 失败、缺少 expected artifact、轮询 timeout 主动 cancel、submit 阶段 backend 错误、destructive skill 审批通过/拒绝、审计事件 emit |
| `tests/test_sandbox_http_client.py` (6 case) | submit 请求体编码 / `job_id` 缺失 / 4xx 归一化、poll 解析（state / artifacts / logs_tail）、cancel 透传 reason、fetch_artifacts 解析 |
| `tests/test_adapter_contract.py` (6 case) | 所有非 A2A adapter 缺少 `account_id/user_id/session_id/task_id/step_id` 时拒绝执行；统一 `sources/citations/artifacts` envelope |
| `tests/test_executor_mcp_sandbox_metadata.py` (3 case) | Planner `metadata` → Executor → AdapterRequest 完整透传、`register_mcp_tool_capabilities` / `register_sandbox_skill_capabilities` 写入 registry |

### 2.2.7 哪些会“真的”起一个 sandbox / 调一个 MCP

为了避免误以为单测会启动真实进程或发出真实网络请求，下表把所有入口按
「真实启动什么 / 真实调用什么」做了归类。**注意 §2.2.6 的单测都是 in-process
或 `httpx.MockTransport`，不会启动子进程，也不会发出真实 HTTP；只有当 §2.2.2
的 mock server 跑起来后、配合下面带 ✅ 的入口，才会有真实行为发生。**

| 入口 | 起 MCP server？ | 调真实 MCP HTTP？ | 起 Sandbox runner？ | 真实跑 Skill（子进程 / 文件 IO）？ | 备注 |
|---|---|---|---|---|---|
| `tests/test_mcp_adapter.py` | ❌ | ❌ | ❌ | ❌ | 用 `InProcessMCPTransport`，handler 是 in-process async 函数 |
| `tests/test_mcp_http_transport.py` | ❌ | ❌（用 `httpx.MockTransport` 拦截） | ❌ | ❌ | 不发真实 TCP，只验证 JSON-RPC 编码/解码 |
| `tests/test_sandbox_adapter.py` | ❌ | ❌ | ❌ | ❌ | 用 `InMemorySandboxClient`，skill handler 是 async 函数 |
| `tests/test_sandbox_http_client.py` | ❌ | ❌ | ❌ | ❌ | `httpx.MockTransport` 拦截，不连真实 backend |
| `tests/test_adapter_contract.py` | ❌ | ❌ | ❌ | ❌ | 只验证 adapter 上下文校验和统一返回结构 |
| `tests/test_executor_mcp_sandbox_metadata.py` | ❌ | ❌ | ❌ | ❌ | 验证 plan→executor→adapter 透传，adapter 是 `_RecordingAdapter` stub |
| `bash scripts/run_local_mocks.sh` | ✅ FastAPI 进程，监听 `127.0.0.1:9000` | — | ✅ FastAPI 进程，监听 `127.0.0.1:9100` | 仅当被调用，且 `bash_runner` 需要 `SANDBOX_ENABLE_BASH=1` | 只起服务、不发请求；用于配合下面 ✅ 的入口 |
| `python3 scripts/smoke_mcp_sandbox.py`（要求 §2.2.2 已起 mock） | — | ✅ POST → `127.0.0.1:9000`，跑 `tools/list` + `demo.echo` + `demo.fail` | — | ✅ 提交 `echo` skill，真实写 `/tmp/idriver/<acct>/<user>/echo.txt` | 端到端最小验证脚本 |
| 启用 `SUPERVISOR_ENABLE_MCP=true` + `SUPERVISOR_MCP_SERVERS=...` 后跑 driver / `/run_task`（要求 §2.2.2 已起 mock） | — | ✅ 由 Planner step 触发 | — | — | 用真实 chat / 任务流程验证 MCP |
| 启用 `SUPERVISOR_ENABLE_SANDBOX=true` + `SUPERVISOR_SANDBOX_BASE_URL=...` 后跑 driver / `/run_task`（要求 §2.2.2 已起 mock） | — | — | — | ✅ 由 Planner step 触发，真实写 artifact 到 `SANDBOX_IDRIVER_ROOT` | 用真实 chat / 任务流程验证 Sandbox |
| `mock/sandbox_server.py` 的 `bash_runner` skill（默认禁用） | — | — | — | ✅ 真实 `asyncio.create_subprocess_shell` 子进程；需 `SANDBOX_ENABLE_BASH=1`，且会拒绝危险关键词 | 唯一会 spawn 真实 shell 的入口 |

简化记忆：
- **想跑测试 / CI**：只看 §2.2.6 那 5 个 pytest 文件，全是 in-process，安全可重入。
- **想看 MCP 真的接通了**：先 §2.2.2 起 mock，再 §2.2.3 跑 smoke，或者 §2.2.4 启用 supervisor env。
- **想看 Sandbox 真的能写 artifact**：同上，smoke 会真实落盘到
  `/tmp/idriver/<acct>/<user>/echo.txt`，可以 `cat` 出来确认。
- **想看 Sandbox 真的跑 shell**：必须设 `SANDBOX_ENABLE_BASH=1`，否则 mock 返回 403。

## 2.3 File QA / Multimodal 离线管道

让 chat 真正能"接住一份合同 / PPT / 截图，再回答带页码引用的问题"。
完整设计见 [file-qa-multimodal-design.md](file-qa-multimodal-design.md)，
这里给最小可跑的本地验证方案，**不需要任何外部存储 / 向量库 / OCR 服务**：

### 2.3.1 不需要新增依赖

`files/` 用纯 Python 实现：FileMetadataStore（in-memory）+ ChunkIndex
（TF-IDF + cosine）+ PlainText/Markdown parser。`multimodal/` 用 `StubDescriber`
（生产再换 Tesseract / Vision LLM）。

### 2.3.2 跑现成的单元测试

```bash
python3 -m pytest tests/test_files_store.py \
                    tests/test_files_pipeline.py \
                    tests/test_file_qa_adapter.py \
                    tests/test_multimodal_adapter.py -v
```

覆盖的场景：

| 文件 | 覆盖 |
|---|---|
| `tests/test_files_store.py` (9 case) | ACL private / project / account 可见性；跨账户/跨用户拒绝；list 过滤；生命周期非法转移；soft_delete 只能 owner；purge 过期 |
| `tests/test_files_pipeline.py` (7 case) | 文本+表格+OCR 切片；citation `char_offset` 不丢；register_upload 默认 `UPLOADED`；parse_and_index 推到 `INDEXED` 且可检索；无 parser 时 `PARSE_FAILED`；index 用户级隔离；delete_file 真删 |
| `tests/test_file_qa_adapter.py` (7 case) | explicit_files 返回完整 citation；缺 file_ids 拒绝；session_recent 自动拉 store；cross_file 每个 file 都有 evidence；少于 2 个 file 拒绝；跨用户拿不到他人 chunk；`metadata.citations` + `metadata.sources` + `metadata.artifacts` 结构合法 |
| `tests/test_multimodal_adapter.py` (4 case) | OCR+caption → 入 index + 检索；`video/*` 拒绝；缺 file_id 拒绝；跨用户拒绝 |

### 2.3.3 把 File QA / Multimodal 接到 supervisor 主流程

```bash
export SUPERVISOR_ENABLE_FILE_QA=true
# 可选：
export SUPERVISOR_ENABLE_MULTIMODAL=true
export SUPERVISOR_FILES_IDRIVER_ROOT=/idriver
export SUPERVISOR_FILES_TTL_DAYS=30
```

启用后 `build_superagent_capabilities()` 会构造内存版 metadata store + chunk
index + parser registry + ingest service，并把 `FileQAAdapter` /
`MultimodalAdapter` 自动注册到 `CapabilityType.FILE_QA` / `CapabilityType.MULTIMODAL`。
Planner 输出对应 capability_type 的 step 即可路由。

### 2.3.4 REPL 端到端走一遍

```python
import asyncio
from files import (
    InMemoryChunkIndex, InMemoryFileMetadataStore,
    FileIngestService, build_default_registry,
)
from file_qa import FileQAAdapter
from capability_registry import AdapterRequest, CapabilityDescriptor, CapabilityType

store = InMemoryFileMetadataStore()
index = InMemoryChunkIndex()
ingest = FileIngestService(
    metadata_store=store, parser_registry=build_default_registry(), chunk_index=index,
)

upload = ingest.register_upload(
    account_id="acct", user_id="alice", session_id="sess",
    name="contract.md", mime_type="text/markdown",
    data=b"# Payment\n\nNet 30 days, 2% discount on early settlement.",
)
# 真实场景下：把 data 写到 upload.record.idriver_path，再调 parse_and_index
import os, pathlib
pathlib.Path(upload.record.idriver_path).parent.mkdir(parents=True, exist_ok=True)
with open(upload.record.idriver_path, "wb") as fh:
    fh.write(b"# Payment\n\nNet 30 days, 2% discount on early settlement.")
asyncio.run(ingest.parse_and_index(
    account_id="acct", user_id="alice", file_id=upload.record.file_id,
))

adapter = FileQAAdapter(metadata_store=store, chunk_index=index)
req = AdapterRequest(
    capability=CapabilityDescriptor(name="file_qa", type=CapabilityType.FILE_QA),
    task_id="t", step_id="s", account_id="acct", user_id="alice",
    session_id="sess", root_goal="", task_prompt="", context="", deps=[],
    metadata={"mode": "explicit_files",
              "file_ids": [upload.record.file_id],
              "question": "payment terms"},
)
print(asyncio.run(adapter.execute(req)))
```

期望输出含 `state=completed` + `metadata.citations[0]` 带 `file_id / page / snippet / score`。

### 2.3.5 跑哪些会真的写盘 / 起 OCR / 起 VQA？

| 入口 | 真实写文件？ | 调真实 OCR / VQA？ | 起进程？ |
|---|---|---|---|
| §2.3.2 的 4 个 pytest 文件 | ❌ 都用 in-memory store + StubDescriber | ❌ | ❌ |
| §2.3.4 REPL 示例 | ✅（你自己把 bytes 写到 `idriver_path`，并 `parse_and_index` 读回） | ❌（默认 parser 只处理 text/markdown） | ❌ |
| §2.3.3 启用 supervisor env 后 Planner 触发 file_qa | 取决于 chat 上传链路是否写盘 | ❌ | ❌ |
| 注册了真实 parser（Marker / pdfplumber 等）后 | ✅ | 取决于 parser 是否调用 OCR | 取决于 parser |
| 注册了真实 Multimodal describer（Tesseract / VLM）后 | — | ✅ | 取决于 describer 是不是子进程 |

简化记忆：
- **不动 describer / parser**，所有路径都是纯 Python in-memory，安全可 CI。
- **要看真实 PDF / OCR / 图表**，把 `ParserRegistry.parsers.append(...)` 或
  `MultimodalAdapter.describer = YourDescriber()` 一行换上去。

## 2.4 真实文件 parser（PDF / DOCX / PPTX / XLSX / Image OCR）

仓库不强依赖任何重 parser；`files/parsers/` 下每个 parser 都用 `_require()`
惰性 import，缺哪个就跳过哪个。`build_extended_registry()` 自动探测。

### 2.4.1 装哪个就支持哪个

```bash
pip install pypdf         # PDF
pip install python-docx   # DOCX
pip install python-pptx   # PPTX
pip install openpyxl      # XLSX（默认已装）
pip install pillow pytesseract  # 图像 OCR；还要本机有 tesseract 二进制
```

### 2.4.2 启用方式

```bash
export SUPERVISOR_ENABLE_FILE_QA=true
export SUPERVISOR_FILES_EXTENDED_PARSERS=true
```

`_build_file_components()` 会构造 `build_extended_registry()`，把所有可用的
parser 注册进去；缺的 lib 在启动日志里以 INFO 记录跳过原因，不会抛异常。

### 2.4.3 跑现成单测（按依赖跳过）

```bash
python3 -m pytest tests/test_files_parsers_real.py -v
```

输出示例（当前环境 pypdf / openpyxl / PIL 已装；docx / pptx / pytesseract 未装）：

```
test_extended_registry_skips_missing_libs_gracefully PASSED
test_pdf_parser_produces_one_page_per_pdf_page PASSED
test_pdf_parser_supports_only_pdf PASSED
test_docx_parser_returns_text_and_table SKIPPED (python-docx not installed)
test_pptx_parser_emits_one_page_per_slide SKIPPED (python-pptx not installed)
test_xlsx_parser_one_page_per_sheet_and_carries_table PASSED
test_dependency_missing_carries_library_name PASSED
```

## 2.5 SSE 流式 + 工具进度

Driver 暴露 `GET /stream/task/{task_id}?accountId=...&userId=...`，返回
`text/event-stream`。Executor 在每一步 / 每个任务终结时通过 `ProgressBus`
emit 一个 `ProgressEvent`，订阅者按 SSE 帧实时拿到。

### 2.5.1 事件类型

| event_type | 何时发 | 关键字段 |
|---|---|---|
| `stream.ready` | 订阅成功立即发 | `account_id`, `task_id` |
| `task.started` | Executor 进入 `execute()` | `status="running"`, `payload.step_count` |
| `step.transition` | 每个 step 进入 running / 终态时各一次 | `step_id`, `capability_type`, `capability_name`, `status`, `payload.artifact_id`, `payload.result_preview` |
| `task.completed` | Executor 退出 `execute()`（成功或失败） | `status="completed" \| "failed"`, `payload.node_status` 或 `payload.error_class` |

### 2.5.2 浏览器侧

```js
const es = new EventSource(`/stream/task/${taskId}?accountId=${acct}&userId=${uid}`);
es.addEventListener("step.transition", e => {
  const evt = JSON.parse(e.data);
  console.log(`[${evt.step_id}] ${evt.capability_name} ${evt.status}`);
});
es.addEventListener("task.completed", e => es.close());
```

### 2.5.3 安全 / 鉴权

- 端点必走 `resolve_tenant_identity(request, accountId, userId)`，header / env
  trusted identity 与 query 不一致直接 403。
- 订阅 key 是 `(account_id, task_id)`；publish 时严格匹配，绝不跨账户 / 跨 task。
- 每个订阅者一个独立 bounded queue（默认 256），满了直接 drop 该事件（不阻塞
  Executor），客户端可断线重连重新订阅。
- 默认 15s 没事件就发一行 `: keepalive` 注释，绕开 nginx / ALB 30s idle close。

### 2.5.4 单测覆盖

```bash
python3 -m pytest tests/test_progress_bus.py \
                    tests/test_executor_progress_emission.py -v
```

7 + 2 case：bus 路由隔离 / 慢消费者 drop / close 注销 / SSE 帧编码 / keepalive
fallback / Executor 在真实跑步中 emit 4 类事件的顺序。

## 2.6 测试控制台（浏览器 SPA + REST + SSE）

一个独立 FastAPI + 单页 UI，把之前所有 adapter 的能力在一个浏览器页面里全部
打通：上传文件 / 跑 MCP / 跑 Sandbox / 问 File QA / Multimodal / 实时看 SSE 事件流。
**Adapter 不是重写的**——`console_state.py` 直接 import `FileQAAdapter` /
`MCPAdapter` / `SandboxAdapter` / `MultimodalAdapter` 用同一份。

代码结构：

| 文件 | 职责 |
|---|---|
| `webui/index.html` + `webui/styles.css` + `webui/app.js` | 单页 UI（Gemini 风格） |
| `console_routes.py` | `APIRouter`：`/api/health`, `/api/capabilities`, `/api/files/{upload,list,delete,raw}`, `/api/adapter/run`, `/api/stream/task/{id}` |
| `console_state.py` | 进程级 in-process state；提供 `build_default_state()` 与 `build_state_from_capabilities()` 两种入口 |
| `test_console_server.py` | 独立 dev shell：`include_router(router)` + 挂 `webui/` 静态文件 |
| `driver/driver.py` | 同样的 `router` 在 `SUPERVISOR_ENABLE_TEST_CONSOLE=true` 时挂在 `/console`；state 由 `build_state_from_capabilities(self.capabilities, ...)` 共享 |
| `tests/test_console_routes_api.py` | 7 case：health / capability list / 上传+File QA 端到端 / MCP echo / 未知 type 404 / delete 真删 / `/` 服务 HTML shell |

### 2.6.1 独立启动（推荐做 UI 开发用）

```bash
cd agents/supervisor
pip install fastapi uvicorn python-multipart   # 一次性
bash scripts/run_test_console.sh                # 默认 http://127.0.0.1:8001
```

浏览器打开 `http://127.0.0.1:8001/`，三件事都可以做：
- 上传一个 `.md` / `.txt` / `.pdf` / `.xlsx` 文件 → 看右侧文件面板 state 从 `uploaded` 跳到 `indexed`
- 选「能力」面板里某个 capability（比如 `demo.echo` / `file_qa`） → composer 自动填 type + name → 输入 prompt → 回车
- 看下方 timeline 实时滚出 `running → completed`；右侧「事件流」面板看原始 SSE 帧

### 2.6.2 挂到真 driver 上跑（验证端到端）

driver 的 `SUPERVISOR_ENABLE_TEST_CONSOLE=true` 会在 `/console` 挂同一套
router，并复用 `self.capabilities` 已经初始化的 adapter（不是新建一份）。

```bash
export SUPERVISOR_ENABLE_TEST_CONSOLE=true
export SUPERVISOR_ENABLE_FILE_QA=true
bash scripts/run_local_dev.sh
# 然后 http://127.0.0.1:8000/console/
```

这样测试的就是 driver 进程里那份 `FileMetadataStore` / `ChunkIndex` / Mcp /
Sandbox 真实实例。

### 2.6.3 跑现成单测（zero-dep）

```bash
python3 -m pytest tests/test_console_routes_api.py -v
```

7 case 全用 `fastapi.testclient.TestClient`，不起真实端口、不发真实 HTTP，
但走的是完整路由 + adapter 链路。

### 2.6.4 涉及哪些「真行为」

| 入口 | 真启 HTTP server？ | 写文件到 idriver？ | 跑 adapter？ |
|---|---|---|---|
| `pytest tests/test_console_routes_api.py` | ❌ TestClient | ✅（in-memory store + 临时路径） | ✅ |
| `bash scripts/run_test_console.sh` | ✅ uvicorn `:8001` | ✅（`SUPERVISOR_FILES_IDRIVER_ROOT` 默认 `/tmp/idriver/console`） | ✅ |
| driver `/console` 模式 | ✅ driver 那个端口 | ✅ 共享 driver 的 file_metadata_store | ✅ |
| 上传一个 .pdf 而没装 `pypdf` | ❌ | metadata 落库但 state=`parse_failed` | parser 抛 `ParserDependencyMissing` |
| MCP `demo.fail` | — | — | ✅，返回 `state=failed` `error_class=MCPToolError` |

## 3. 启动服务

`driver/driver.py` 是服务入口：

推荐先复制本地配置：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
cp .env.example .env
```

最小本地启动：

```bash
bash scripts/run_local_dev.sh
```

这个脚本会默认设置：

```bash
ACTUAL_URL=http://127.0.0.1:8000
ACTUAL_URL_API_KEY=dev-token
SUPERVISOR_HOST=127.0.0.1
SUPERVISOR_PORT=8000
SUPERVISOR_SESSION_BACKEND=local
SUPERVISOR_ENABLE_MEMORY=false
SUPERVISOR_ENABLE_KNOWLEDGEBASE=false
SUPERVISOR_RESOURCE_IDS=
MODEL_AGENT_API_KEY=local-dev-placeholder
```

其中 `SUPERVISOR_RESOURCE_IDS=` 表示跳过 ResourceService 拉取，适合本地先把 Web 服务跑起来。
`MODEL_AGENT_API_KEY=local-dev-placeholder` 只用于避免启动阶段联网取 token；真正调用 Chat / Planner 前必须换成真实 key。

也可以直接启动：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 driver/driver.py
```

默认监听：

```text
0.0.0.0:8000
```

但直接启动通常需要外部依赖。至少要配置：

```bash
export ACTUAL_URL=http://127.0.0.1:8000
export ACTUAL_URL_API_KEY=dev-token
```

为了本地少连外部依赖，建议先使用：

```bash
export SUPERVISOR_SESSION_BACKEND=local
export SUPERVISOR_ENABLE_MEMORY=false
export SUPERVISOR_ENABLE_KNOWLEDGEBASE=false
```

如果要真实创建和执行任务，还需要：

```bash
export SUPERVISOR_RESOURCE_IDS=<resource-id-1>,<resource-id-2>
export VOLCENGINE_ACCESS_KEY=<your-ak>
export VOLCENGINE_SECRET_KEY=<your-sk>
export ACCOUNT_ID=<your-account-id>
```

说明：

- `SUPERVISOR_RESOURCE_IDS` 用于从 ResourceService 拉 A2A 子智能体。
- `SUPERVISOR_RESOURCE_IDS` 显式为空、`none`、`off`、`false` 或 `local` 时，会跳过 ResourceService，方便本地 smoke test。
- `VOLCENGINE_ACCESS_KEY` / `VOLCENGINE_SECRET_KEY` 用于调用 ResourceService 和 AppCenter TaskServer。
- 未设置 AK/SK 时，代码会尝试从 VE FaaS IAM 获取凭证；普通本地环境一般拿不到。

## 4. 健康检查

服务启动后：

```bash
curl http://127.0.0.1:8000/health
```

期望返回：

```json
{"status":"ok"}
```

## 5. 产品统一入口和大模型调用 API

本地服务跑起来后，推荐先用产品统一入口 `/submit`。它会先做租户感知 Intent routing，再返回应该走同步、SSE、后台任务、澄清、确认还是 unsupported。

```bash
curl -X POST http://127.0.0.1:8000/submit \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "chat-session-001",
    "preferredMode": "auto",
    "prompt": "帮我查询北京天气并给出穿衣建议"
  }'
```

返回结果里的 `mode` 决定下一步：

- `sse`：按 `adk_endpoint=/run_sse` 和 `adk_request` 流式调用。
- `sync`：按 `adk_endpoint=/run` 和 `adk_request` 同步调用。
- `task`：保存 `task_id`，轮询 `status_url`。
- `clarify` / `confirm` / `unsupported`：展示 `guidance` 或 `blocked_reasons`，不要继续提交执行。

底层仍保留三种调用方式：

| 模式 | API | 是否阻塞等待模型完成 | 追踪标识 | 适合场景 |
|---|---|---:|---|---|
| 同步对话 | `/run` | 是 | `sessionId` | 简单问答、接口调试、服务端一次性调用 |
| SSE 流式对话 | `/run_sse` | 连接保持，边生成边返回 | `sessionId` | ChatGPT 式聊天窗口 |
| 异步后台任务 | `/create_task` + `/tasks/{task_id}/status` + `/run_task` | 否 | `task_id` + `sessionId` | 长任务、A2A/MCP/AI Search/企业工具编排 |

注意：同步 `/run` 和 SSE `/run_sse` 是 ADK 原生对话入口，主要追踪标识是 `sessionId`。异步后台任务入口会额外返回 `task_id`，用于持续轮询状态和关联执行日志。

### 5.1 长程任务通知和提醒

如果 `/submit` 返回 `mode=task`，可以随请求注册通知：

```bash
curl -X POST http://127.0.0.1:8000/submit \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "chat-session-001",
    "preferredMode": "task",
    "prompt": "帮我做一份长程调研，完成后通知我",
    "notification": {
      "callbackUrl": "https://hooks.example.com/arkclaw/task",
      "notifyOn": ["planned", "completed", "failed"],
      "reminderSeconds": 300
    }
  }'
```

也可以任务创建后再注册：

```bash
curl -X POST http://127.0.0.1:8000/tasks/local-task-1/notification \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "local-session",
    "callbackUrl": "https://hooks.example.com/arkclaw/task",
    "notifyOn": ["terminal"],
    "reminderSeconds": 600
  }'
```

`notifyOn` 支持具体状态：`submitted`、`planning`、`planned`、`running`、`completed`、`failed`、`canceled`，也支持别名 `terminal` 和 `all`。当前通知配置是进程内缓存，服务重启后不会恢复；生产环境需要迁移到 TaskServer 或 product DB。

### 5.2 创建 ADK Session

同步和 SSE 调用前，先创建一个 ADK session：

```bash
curl -X POST http://127.0.0.1:8000/apps/superagent/users/local-user/sessions/chat-session-001 \
  -H 'Content-Type: application/json' \
  -d '{
    "state": {
      "account_id": "local-account"
    }
  }'
```

### 5.3 同步调用 `/run`

`/run` 会等待模型调用完成，然后一次性返回 ADK events：

```bash
curl -X POST http://127.0.0.1:8000/run \
  -H 'Content-Type: application/json' \
  -d '{
    "appName": "superagent",
    "userId": "local-user",
    "sessionId": "chat-session-001",
    "stateDelta": {
      "account_id": "local-account"
    },
    "newMessage": {
      "role": "user",
      "parts": [
        {
          "text": "总结一下当前 supervisor 的模块边界。"
        }
      ]
    }
  }'
```

### 5.4 SSE 流式调用 `/run_sse`

`/run_sse` 适合前端聊天窗口边生成边展示。命令行测试时要加 `-N`，避免 curl 缓冲输出：

```bash
curl -N -X POST http://127.0.0.1:8000/run_sse \
  -H 'Content-Type: application/json' \
  -d '{
    "appName": "superagent",
    "userId": "local-user",
    "sessionId": "chat-session-001",
    "streaming": true,
    "stateDelta": {
      "account_id": "local-account"
    },
    "newMessage": {
      "role": "user",
      "parts": [
        {
          "text": "请分析 ArkClaw Lite 入口 Agent 的多租户架构，并给出 MVP 路线。"
        }
      ]
    }
  }'
```

如果只是本地 smoke test，建议先用 `/run` 验证模型配置，再用 `/run_sse` 验证前端流式渲染。

### 5.5 Console `/api/submit` + 多轮上下文

Console SPA 走的是 `POST /api/submit`（不是 driver 的 `/submit`）。这条入口经过
`SessionContextManager` 处理多轮上下文：

```bash
# 1) 建一个 thread；它自带唯一 session_id
curl -X POST http://127.0.0.1:8765/api/threads \
  -H 'X-Acct-Id: acct-demo' -H 'X-User-Id: alice' \
  -H 'Content-Type: application/json' -d '{"title":"对账"}'
# → {"ok":true,"thread":{"thread_id":"...","session_id":"abcdef..."}}

# 2) 后续 /api/submit 必须用同一个 session_id，否则 409
curl -X POST http://127.0.0.1:8765/api/submit \
  -H 'X-Acct-Id: acct-demo' -H 'X-User-Id: alice' -H 'X-Session-Id: <thread.session_id>' \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"VendorA 的付款条款？","thread_id":"<thread.thread_id>"}'
```

响应里的 `context` 字段是非敏感的上下文元信息：

```json
{
  "ok": true,
  "mode": "sync",
  "context": {
    "session_id": "<thread.session_id>",
    "compacted": false,
    "checkpoint_id": "",
    "source_message_count": 4,
    "approx_input_tokens": 312,
    "policy_version": "v2"
  }
}
```

命中 OR-trigger（绝对 token 上限 `SUPERVISOR_CONTEXT_COMPACT_TRIGGER_TOKENS`，
默认 80000；或剩余窗口比例 `SUPERVISOR_CONTEXT_COMPACT_TRIGGER_REMAINING_RATIO`）
任意一条时，SessionContextManager 自动压缩较早历史，最近
`SUPERVISOR_CONTEXT_RECENT_MESSAGES` 条原文继续保留。手动触发：

```bash
curl -X POST http://127.0.0.1:8765/api/threads/<tid>/compact \
  -H 'X-Acct-Id: acct-demo' -H 'X-User-Id: alice' -H 'X-Session-Id: <session_id>'
# → {"ok":true,"compacted":false|true,"context":{"checkpoint_id":"...",...}}
```

边界：

- 跨账号 / 跨用户读到 thread → 403。
- 请求 session_id ≠ thread.session_id → 409。
- 默认 Summarizer 是 `NoopSummarizer`（不写 checkpoint），所以未接 LLM 时
  `compacted=false` 是正常的；写真实 summarizer 见 `session_context.Summarizer`
  + `console_routes._set_session_summarizer(...)`。
- adapter 调用（MCP / sandbox / file_qa）只看到当前 prompt，不会注入历史。

## 6. 异步创建任务

调用 `/create_task` 创建规划任务：

```bash
curl -X POST http://127.0.0.1:8000/create_task \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "local-session",
    "taskId": "local-task-1",
    "taskName": "local demo",
    "prompt": "帮我查询北京天气并给出穿衣建议"
  }'
```

成功时返回类似：

```json
{
  "Result": {
    "task_id": "local-task-1",
    "session_id": "local-session"
  }
}
```

如果请求不传 `taskId`，服务会生成一个 `task-<uuid>`，这个值就是后续查询状态和执行任务的唯一标识。完整说明见 [task-api-usage.md](task-api-usage.md)。

注意：这个接口会后台调用 `PlanAgent.exec_plan_task`，并同步 AppCenter TaskServer。如果缺少 AppCenter 鉴权或模型配置，接口可能返回成功但后台规划失败，需看日志。

## 6.1 查询任务状态

```bash
curl 'http://127.0.0.1:8000/tasks/local-task-1/status?accountId=local-account&userId=local-user'
```

状态接口会返回本地状态、TaskServer 状态和 webhook 终态。前端可以每 2 到 5 秒轮询一次，直到 `completed`、`failed` 或 `canceled`。

## 7. 执行任务

调用 `/run_task` 执行已经写入 TaskServer 的 plan：

```bash
curl -X POST http://127.0.0.1:8000/run_task \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "local-session",
    "taskId": "local-task-1"
  }'
```

成功时返回类似：

```json
{
  "Result": {
    "task_id": "local-task-1"
  }
}
```

`/run_task` 会：

- 从 AppCenter TaskServer 读取任务和 plan。
- 重新从 ResourceService 拉子智能体资源。
- 构建 Executor DAG。
- 调用 A2A 子智能体或已注册 adapter。
- 把 runtime updates 和 artifacts 写回 TaskServer。

## 8. 本地 A2A 示例

仓库提供了两个示例 A2A 子智能体：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 examples/sub_agents.py
```

它会尝试启动：

```text
weather_reporter:    http://127.0.0.1:18801
clothing_suggester:  http://127.0.0.1:18802
```

当前 Driver 仍通过 ResourceService 发现 A2A 子智能体，因此仅启动这些示例子智能体还不能让完整服务离线 e2e 跑通。要完全离线端到端，还需要补 ResourceService mock 和 AppCenter TaskServer mock。

## 9. 完全离线测试现状

目前可完全离线验证：

- Capability registry 注册和描述。
- Planner 输出解析、prefix、保障逻辑。
- Executor DAG 校验。
- A2A 旧链路的运行态写回请求构造。
- 非 A2A adapter 分发扩展点。
- Summary 本地节点调用路径。
- API session backend 单测。
- **MCP adapter 全链路：discovery / schema / auth / timeout / retry / 熔断 / 租户与 user-local 隔离 / 错误归一化**（见 §2.2 + `tests/test_mcp_*.py`）。
- **Sandbox 执行闭环：submit / status / artifact / cancel / 审批 / 审计**（见 §2.2 + `tests/test_sandbox_*.py`）。
- **File QA + Multimodal 全链路：upload / metadata / ACL / lifecycle / parse / chunk / index / 3 种 scope 检索 / citation 契约 / 跨用户硬隔离**（见 §2.3 + `tests/test_files_*.py` + `tests/test_file_qa_adapter.py` + `tests/test_multimodal_adapter.py`）。
- **Adapter contract：所有 adapter 上下文强制校验 + `source/citation/artifact` 统一返回结构**（见 `tests/test_adapter_contract.py`）。
- **Intent eval runner：多租户、搜索、企业知识、MCP、Sandbox、高风险动作、文件问答、多模态、个人任务**：
  `python3 scripts/run_intent_evals.py`。

目前服务级完全离线 e2e 仍缺：

- ResourceService mock：返回本地 A2A AgentCard、URL、AuthConfig。
- AppCenter TaskServer mock：支持 `CreateTask`、`UpdateTask`、`GetTask`。
- 可选 LLM mock：避免 planner/summary 真实调用模型。

## 10. 常见问题

### 服务启动时报 `No ACTUAL_URL environment variable found`

设置：

```bash
export ACTUAL_URL=http://127.0.0.1:8000
export ACTUAL_URL_API_KEY=dev-token
```

### 服务启动时拉 ResourceService 失败

确认：

```bash
export SUPERVISOR_RESOURCE_IDS=<真实resource-id>
export VOLCENGINE_ACCESS_KEY=<ak>
export VOLCENGINE_SECRET_KEY=<sk>
```

如果只是本地开发，设置下面任意一种值即可跳过 ResourceService：

```bash
export SUPERVISOR_RESOURCE_IDS=
# 或
export SUPERVISOR_RESOURCE_IDS=local
```

### `/create_task` 返回成功但没有 plan

`/create_task` 使用 FastAPI background task 后台规划。接口返回只代表任务已提交，不代表 planner 已完成。检查服务日志和 AppCenter TaskServer 中的任务状态。

### `/run_task` 提示 plan 为空

说明 TaskServer 中该 `taskId` 没有写入 `Plan`，通常是 `/create_task` 后台规划失败，或 `taskId/accountId/userId` 不一致。

### 新增 MCP / AI Search adapter 怎么测

MCP 已经有真实实现，参考三个层次：

1. **协议层**：实现 `mcp_adapter.transport.AsyncMCPTransport`（参考
   `mcp_adapter/http_transport.py`），加测试用 `httpx.MockTransport` 注入。
2. **adapter 层**：复用 `MCPAdapter`；通过环境变量
   `SUPERVISOR_MCP_SERVERS` 把 server descriptor 喂进去即可。
3. **端到端**：起 `mock/mcp_server.py`（见 §2.2）或直接 hand-roll 一个
   FastAPI mock；然后跑 `scripts/smoke_mcp_sandbox.py` 验证。

新增其他 capability adapter（AI Search、Enterprise Knowledge、File QA 等）：

1. 构造 `CapabilityRegistry`。
2. 注册 `CapabilityDescriptor(name=..., type=...)`。
3. 实现 `CapabilityAdapter.execute(request)`；返回值参考
   `mcp_adapter/adapter.py::_finalize` 和 `_normalize_error`。
4. 构造带 `capability_type/capability_name` 的 `planning_input`。
5. 调用 `Executor.build_graph` 和 `Executor.execute` 验证分发。
