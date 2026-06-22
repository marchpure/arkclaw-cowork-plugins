# Supervisor Docs

`agents/supervisor` 的目标是实现 ArkClaw lite 版本的入口 Agent：提供类似 ChatGPT 的聊天窗口体验，并在同一个对话入口中统一调度 A2A 子智能体、MCP 工具服务和 AI 搜索能力。

当前文档：

- [implementation-status.md](implementation-status.md)：按模块列出 Done / Todo，作为当前实现状态总览。
- [module-design.md](module-design.md)：核心模块设计、运行链路、数据模型和维护注意事项。
- [intent-agent-design.md](intent-agent-design.md)：租户感知 IntentAgent 的设计、增强方案和评估思路。
- [database-schema.md](database-schema.md)：ADK session 表边界、最小产品层数据库和本地 SQLite 初始化方式。
- [database-design-review.md](database-design-review.md)：基于 ADK session 权威来源重新评估每张产品表的必要性。
- [local-testing.md](local-testing.md)：本地测试、启动服务、接口 smoke test 和常见问题。
- [observability-sre.md](observability-sre.md)：trace_id、metrics、dashboard、alerts、CI、migration runner 和一键本地 stack。
- [task-api-usage.md](task-api-usage.md)：直接对话、后台任务提交、唯一 ID、状态查询和前端轮询流程。
- [mcp-adapter-design.md](mcp-adapter-design.md)：企业级 MCP adapter 的 discovery / schema / auth / timeout / error mapping / 租户隔离 / user-local vs enterprise 两形态设计与落地路径。
- [sandbox-execution-design.md](sandbox-execution-design.md)：Skills Sandbox 闭环（submit/status/artifact/cancel）设计、状态机、权限策略与配置形态。
- [adapter-result-contract.md](adapter-result-contract.md)：adapter 强制上下文校验、统一 source / citation / artifact 返回结构和扩展要求。
- [local-mock-mcp-sandbox.md](local-mock-mcp-sandbox.md)：本地 mock MCP + Sandbox server 的启动、smoke 脚本和接入 supervisor 的方式（不依赖云上 backend）。
- [file-qa-multimodal-design.md](file-qa-multimodal-design.md)：文件上传 / 解析 / 索引 / File QA（3 种 scope + citation 契约）/ Multimodal phase 1 的设计与实现。
- [task-session-context-compaction.md](task-session-context-compaction.md)：可直接交给 Claude Code 执行的 Session 多轮上下文与自动压缩落地任务。

## 企业级 Chat 能力总览

ArkClaw lite 入口 Agent 对标 Gemini Enterprise / OpenAI frontier 的企业 chat：

| 能力 | 入口 | 状态 |
|---|---|---|
| 多轮对话 + 会话隔离 | `driver/driver.py`、`memory/short_term_memory.py` | Done |
| **Console 会话多轮上下文 + 自动压缩**（scope: account/user/session/thread） | `session_context.py`、`console_threads.py`、`console_routes.py::/api/submit + /api/threads/{tid}/compact`、`storage/migrations/0003_session_context_checkpoints.sql`、`tests/test_session_context.py` | Done（NoopSummarizer 默认；LLM-backed summarizer Todo） |
| 租户感知 IntentAgent | `intent/router.py`、`intent/tenant_context.py` | Done |
| 规划 + DAG 执行 | `planner/planner.py`、`executor/executor.py` | Done |
| A2A 子智能体调度 | `executor/executor.py` (`_dispatch_to_sub_agent`) | Done |
| 统一 Capability Registry + Adapter 协议 | `capability_registry.py` | Done |
| 长期记忆 + 知识库（per-account 隔离） | `capabilities.py`、`memory/scope.py` | Done |
| 权限矩阵（filesystem / shell / system 拦截） | `harness.py::ToolPermissionMatrix` | Done |
| TaskServer 同步（artifact / 状态） | `client/app_center_client.py` | Done |
| **MCP adapter（discovery/schema/auth/timeout/error，enterprise + user-local 双形态）** | `mcp_adapter/`、`tests/test_mcp_adapter.py`、`tests/test_mcp_http_transport.py` | Done（in-process + http transport，OAuth2/mTLS 待接） |
| **Skills Sandbox 执行闭环（submit/status/artifact/cancel）** | `sandbox/`、`tests/test_sandbox_adapter.py`、`tests/test_sandbox_http_client.py` | Done（in-memory + http backend，K8s 待接） |
| **Planner / Executor 与 MCP+Sandbox 打通** | `capabilities.py::build_superagent_capabilities` + `executor/executor.py` 自动注册；`tests/test_executor_mcp_sandbox_metadata.py` | Done（通过 `SUPERVISOR_ENABLE_MCP` / `SUPERVISOR_ENABLE_SANDBOX` 启用） |
| **File QA（3 种 scope + citation 契约）** | `files/`、`file_qa/`、`tests/test_files_store.py`、`tests/test_files_pipeline.py`、`tests/test_file_qa_adapter.py` | Done（in-memory store + TF-IDF index；prod 换 viking） |
| **Multimodal phase 1（OCR / VQA → 索引）** | `multimodal/`、`tests/test_multimodal_adapter.py` | Done（StubDescriber；接 Tesseract/VLM 一行 swap） |
| **Adapter 强制上下文 + source/citation/artifact 统一契约** | `adapter_contract.py`、`tests/test_adapter_contract.py` | Done |
| **Intent eval runner（多租户/搜索/企业知识/MCP/Sandbox/高风险/文件/多模态）** | `intent/eval_runner.py`、`scripts/run_intent_evals.py`、`intent/evals/*.jsonl` | Done（deterministic router eval；LLM classifier 待接） |
| **真实文件 parser（PDF/DOCX/PPTX/XLSX/图像 OCR）** | `files/parsers/`、`tests/test_files_parsers_real.py`；通过 `SUPERVISOR_FILES_EXTENDED_PARSERS=true` 启用 | Done（pypdf/openpyxl 已装即用，其他装哪个跑哪个） |
| **SSE 流式 + 工具进度 (`/stream/task/{task_id}`)** | `progress_bus.py`、`sse_stream.py`、`driver/driver.py`、`tests/test_progress_bus.py`、`tests/test_executor_progress_emission.py` | Done（task.started / step.transition / task.completed 三类事件 + keepalive） |
| **测试控制台（SPA + REST + SSE）** | `webui/`、`console_routes.py`、`console_state.py`、`test_console_server.py`、`driver/driver.py` 挂载（`SUPERVISOR_ENABLE_TEST_CONSOLE=true`）、`tests/test_console_routes_api.py` | Done（独立 server 或挂在 driver `/console` 下，路由代码只一份） |
| **SRE 观测能力（trace/metrics/dashboard/alerts/CI/schema drift）** | `observability.py`、`logging_config.py`、`scripts/ci_check.sh`、`scripts/check_schema_drift.py`、`scripts/run_local_stack.sh` | Done（进程内 registry；生产接 OTel/Prometheus/Grafana） |
| AI Search / 企业知识 / 个人任务真实 adapter | `capability_registry.py` 已预留扩展点 | Todo |

本地 API key 和启动配置：

- 复制 `../.env.example` 为 `../.env`。
- 模型 key 放 `MODEL_AGENT_API_KEY`。
- 火山资源 / TaskServer key 放 `VOLCENGINE_ACCESS_KEY`、`VOLCENGINE_SECRET_KEY`。
- 最小本地启动可执行 `bash ../scripts/run_local_dev.sh`，会跳过 ResourceService。

数据库 SQL 不是只写在 markdown 里，实际建库资产在：

- `../storage/schema.sql`
- `../storage/migrations/0001_arkclaw_lite_minimal_product_schema.sql`
- `../storage/adk_session_schema.sqlite.sql`
- `../storage/README.md`
