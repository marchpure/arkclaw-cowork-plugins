# Observability / SRE 设计与使用

目标：让 ArkClaw Lite 入口 Agent 在本地、CI、生产都能按同一套字段追踪问题：

- `trace_id` 串起 chat、intent、plan、step、adapter、artifact。
- 指标覆盖成功率、延迟、token、成本、检索命中率、工具失败率。
- 提供 dashboard / alerts 的最小实现，后续可替换为 Prometheus + Grafana + Alertmanager。
- CI 覆盖 unit test、intent eval、adapter contract、schema drift、smoke test。
- 数据库 bootstrap 使用 migration runner，不再只依赖 SQL snapshot。
- 一键本地启动覆盖 driver + console + mock MCP + mock Sandbox。

## Done

### Trace

- `observability.py` 维护当前请求 `trace_id` 的 `contextvars`。
- HTTP middleware 自动从 `X-Trace-Id` / `X-Request-Id` / `traceparent` 读取 trace；没有则生成 `tr_<uuid>`。
- 所有 HTTP response 返回 `X-Trace-Id`。
- `logging_config.py` 的 stdout、`logs/supervisor.log`、`logs/supervisor.warn-error.log` 都包含 `trace_id=...`。
- console chat、adapter run、Executor adapter dispatch 会把 `trace_id` 写入 metadata 和 ProgressEvent。

### Metrics

当前进程内指标在 `observability.ObservabilityRegistry`：

| 指标 | 说明 |
|---|---|
| `http_requests_total` | 按 service/method/path/status_class/status_code 统计请求数 |
| `http_request_duration_ms` | HTTP 请求耗时，dashboard 输出 p50/p95/max |
| `adapter_calls_total` | 按 capability_type/name/state 统计 adapter 调用 |
| `adapter_call_duration_ms` | adapter 耗时 |
| `adapter_failures_total` | adapter 非成功状态或异常 |
| `retrieval_hits_total` | citation 数，用于检索命中观察 |
| `artifacts_created_total` | adapter 产物数 |
| `llm_input_tokens_total` / `llm_output_tokens_total` | OpenAI-compatible usage token |
| `llm_cost_usd_total` | 预留成本指标，当前需要调用方显式传入 |

### Dashboard / Alerts

接口：

```bash
curl http://127.0.0.1:8000/observability/dashboard
curl http://127.0.0.1:8000/observability/metrics
curl http://127.0.0.1:8000/observability/metrics/prometheus
curl http://127.0.0.1:8000/console/api/observability/dashboard
```

dashboard 输出：

- `health`: `ok` / `degraded`
- `sli.success_rate`
- `sli.http_p95_ms`
- `sli.adapter_failure_rate`
- `sli.adapter_p95_ms`
- `sli.llm_input_tokens` / `llm_output_tokens` / `llm_cost_usd`
- `alerts[]`

告警阈值：

```bash
SUPERVISOR_ALERT_ERROR_RATE_THRESHOLD=0.1
SUPERVISOR_ALERT_P95_MS_THRESHOLD=5000
SUPERVISOR_ALERT_TOOL_FAILURE_RATE_THRESHOLD=0.2
```

### CI

一键检查：

```bash
cd agents/supervisor
bash scripts/ci_check.sh
```

覆盖：

- `python3 -m unittest discover -s tests`
- `python3 scripts/run_intent_evals.py`
- `python3 scripts/check_schema_drift.py`
- `python3 scripts/init_local_db.py --db /tmp/arkclaw-lite-ci.db`
- 启动 mock MCP/Sandbox 后运行 `python3 scripts/smoke_mcp_sandbox.py`

在受限沙箱里如果不能 bind/connect 本地端口，live MCP/Sandbox smoke 会跳过；生产 CI 如需强制失败：

```bash
SUPERVISOR_CI_REQUIRE_LIVE_SMOKE=true bash scripts/ci_check.sh
```

### Migration Runner

运行：

```bash
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db
```

默认执行 `storage/migrations/*.sql`，并写 `schema_migrations`。`storage/schema.sql` 只作为 snapshot / review 文件。

检查 snapshot 与 migrations 是否漂移：

```bash
python3 scripts/check_schema_drift.py
```

### 一键本地启动

最完整本地栈：

```bash
cd agents/supervisor
bash scripts/run_local_stack.sh
```

它会启动：

- driver: `http://127.0.0.1:8000/`
- console: `http://127.0.0.1:8000/console/`
- mock MCP: `http://127.0.0.1:9000`
- mock Sandbox: `http://127.0.0.1:9100`
- observability dashboard: `http://127.0.0.1:8000/observability/dashboard`

## Todo

- 接 OpenTelemetry trace exporter，把当前进程内 `trace_id` 映射到真实 span。
- 接 Prometheus client，替换当前手写 text exposition。
- 接 Grafana dashboard JSON 和 Alertmanager / 飞书 / Slack 告警。
- 对 Planner、IntentAgent、A2A、TaskServer callback 增加更细粒度 span。
- 成本指标接模型价格表，按 provider/model 自动计算。
- 将长程任务通知、callback 状态和 artifact 下载也纳入 SLI。
