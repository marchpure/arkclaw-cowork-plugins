# Local Mock MCP & Sandbox

云上 sandbox / MCP 没接通时，可以在本机起两个 FastAPI 进程当 backend，让
supervisor 全链路跑通。下面这一套已经过 `scripts/smoke_mcp_sandbox.py` 验证。

## 0. 一次性依赖

```bash
pip install fastapi uvicorn httpx jsonschema
```

工程已经依赖 `httpx` / `jsonschema`；`fastapi` 和 `uvicorn` 只在 mock 时需要。

## 1. 启动两个 mock

```bash
cd agents/supervisor
bash scripts/run_local_mocks.sh
```

默认监听：

| 服务 | URL | 用途 |
|---|---|---|
| MCP mock | http://127.0.0.1:9000 | 接收 JSON-RPC：`initialize` / `tools/list` / `tools/call` |
| Sandbox mock | http://127.0.0.1:9100 | 接收 HTTP：`POST /jobs` / `GET /jobs/{id}` / `POST /jobs/{id}/cancel` |

日志默认写到 `logs/mocks/`，工作目录默认 `/tmp/idriver`。可通过环境变量改：
`MCP_PORT` / `SANDBOX_PORT` / `SANDBOX_IDRIVER_ROOT` / `SUPERVISOR_LOG_DIR`。

健康检查：

```bash
curl -s http://127.0.0.1:9000/healthz
curl -s http://127.0.0.1:9100/healthz
```

### MCP mock 自带 3 个工具

| 工具 | 说明 | 用途 |
|---|---|---|
| `echo` | 把 `text` 原样返回 | 验证 happy path |
| `now` | 返回当前 unix 时间戳 | 验证 idempotentHint=false 行为 |
| `fail` | 返回 `isError=true` | 验证 `MCPToolError` 映射 |

可选 bearer 认证：导出 `MCP_DEMO_TOKEN=xxx`，client 必须发 `Authorization: Bearer xxx`，否则 401。

### Sandbox mock 自带 2 个 skill

| skill_id | 行为 |
|---|---|
| `echo` | 把 `inputs.text` 写到 `idriver_workdir/echo.txt`，产物自动作为 artifact 返回 |
| `bash_runner` | 在 `idriver_workdir` 下跑 `inputs.cmd`；默认 **禁用**，需要 `SANDBOX_ENABLE_BASH=1` 才允许；并且会拒绝若干危险关键词 |

artifact 都落到 `SANDBOX_IDRIVER_ROOT` 下；mock 会拒绝跑出 root 的工作目录，写入会被
自动归一化到 `<root>/sandbox/<uuid>`。

## 2. 一次跑通的 smoke 脚本

```bash
cd agents/supervisor
python3 scripts/smoke_mcp_sandbox.py
```

它会：

1. 拉 MCP `tools/list`，然后串行调 `demo.echo` 和 `demo.fail`，打印归一化结果。
2. 用 `SandboxAdapter + HTTPSandboxClient` 提交一个 `echo` skill job，验证 artifact
   `echo.txt` 写到 `/tmp/idriver/<acct>/<user>/echo.txt`。

期望输出片段：

```
[mcp] tools=['demo.echo', 'demo.now', 'demo.fail']
[mcp] echo -> {..."state": "completed", "result": "hello from supervisor", ...}
[mcp] fail -> {..."state": "failed", "metadata": {"error_class": "MCPToolError", ...}}
[sandbox] echo -> {..."state": "completed", "result": "wrote echo.txt (13 bytes)", ...}
```

验证 artifact 真的落地：

```bash
cat /tmp/idriver/acct-smoke/alice/echo.txt
# hello sandbox
```

## 3. 让 supervisor `build_superagent_capabilities()` 接到这两个 mock

把以下 env 注入 driver 启动前的 shell（或 `.env`）：

```bash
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

之后 `build_superagent_capabilities()` 返回的对象就会带上 `mcp_executor_adapter` 和
`sandbox_executor_adapter`；`Executor` 在 `__init__` 时自动 `register_adapter`，
Planner 输出的 `capability_type=mcp` / `skills_sandbox` step 会真实路由到 mock。

## 4. 在 Python REPL 里手工调

```python
import asyncio
from sandbox import HTTPSandboxClient, SandboxAdapter, SandboxAdapterRequest, SandboxJobSpec, SandboxPolicy, SandboxResourceLimits

client = HTTPSandboxClient(base_url="http://127.0.0.1:9100")
adapter = SandboxAdapter(
    client=client,
    policy=SandboxPolicy.from_dict({"defaults": {"allow_skills": ["echo"]}}),
)

spec = SandboxJobSpec(
    skill_id="echo", inputs={"text": "hi"},
    account_id="acct", user_id="alice",
    session_id="s", task_id="t", step_id="st", trace_id="tr",
    idriver_workdir="/tmp/idriver/acct/alice",
    expected_artifacts=("echo.txt",),
    resource_limits=SandboxResourceLimits(timeout_seconds=5.0),
)
print(asyncio.run(adapter.execute(SandboxAdapterRequest(spec=spec))))
```

## 5. 常见问题

- **`uvicorn: command not found`**：`pip install fastapi uvicorn`；脚本会自检并报错。
- **`401` from MCP mock**：你导出了 `MCP_DEMO_TOKEN` 但 supervisor 端的 auth_config
  没配对应 ref。要么取消 token，要么把 `MCPAuthConfig` 设成 `bearer` + `bearer_token_ref=env://MCP_DEMO_TOKEN`。
- **Sandbox `bash_runner` 拒绝执行**：默认禁用，导出 `SANDBOX_ENABLE_BASH=1` 才会放行。
- **artifact 路径看起来跑到了 sandbox 自定义目录**：mock 会拒绝任何在 `SANDBOX_IDRIVER_ROOT`
  之外的 `idriver_workdir`，并把它自动 fallback 到 `<root>/sandbox/<uuid>`。检查
  `SANDBOX_IDRIVER_ROOT` 和你传入的 `idriver_workdir` 是否在同一根下。
- **想看 mock 日志**：`tail -f logs/mocks/mcp_server.log`、`tail -f logs/mocks/sandbox_server.log`。
