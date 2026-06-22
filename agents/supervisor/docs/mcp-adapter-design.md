# MCP Adapter Design

本文档定义 ArkClaw lite supervisor 的企业级 MCP (Model Context Protocol) adapter
设计。目标是让用户在 ChatGPT 风格的聊天窗口里，背后稳定调用任意租户绑定的
MCP 工具服务，达到 Gemini Enterprise / OpenAI frontier 那一类企业 chat
的可控性、可观测性和可治理性。

参考：
- 入口能力清单 → `docs/module-design.md`
- 现有 capability 扩展点 → `capability_registry.py`、`executor/executor.py`
- 租户能力 allowlist → `intent/tenant_context.py`
- 权限矩阵 → `harness.py::ToolPermissionMatrix`

## 1. 目标与非目标

### In-scope

1. 真实接入符合 MCP 规范的 server（stdio / HTTP+SSE / Streamable HTTP）。
2. 工具 **discovery**：动态拉取 `tools/list`，与 `CapabilityRegistry` 同步。
3. 工具 **schema 校验**：调用前用 server 自描述的 `inputSchema` 做 JSON Schema 校验。
4. **Auth**：支持 None / Bearer Token / OAuth2 client-credentials / mTLS / 静态 API Key Header；按租户隔离凭证。
5. **Timeout & retry**：每次 `tools/call` 独立超时，有限重试 + 指数退避，幂等性可声明。
6. **Error mapping**：把 transport / protocol / tool 业务错误归一化到 Executor 的 `state + result`。
7. 与 `CapabilityRegistry`、`Executor`、`TenantIntentContext`、`ToolPermissionMatrix`、`AppCenterClient` 全链路打通。
8. 强制 `account_id` 隔离：连接池 key、token 缓存 key、tool allowlist、审计日志都按 account 切分。
9. 可观测：每次调用产出结构化日志和 `intent_events` / TaskServer artifact。

### 双形态：Enterprise MCP 与 User-local MCP

| 维度 | Enterprise MCP | User-local MCP |
|---|---|---|
| 注册来源 | 租户管理员后台/管理 API | 单个用户自己挂载（个人 stdio、BYO MCP） |
| `ownership` | `ServerOwnership.ENTERPRISE` | `ServerOwnership.USER_LOCAL` |
| 可见性 | 同 `account_id` 下所有用户，或 `account_id="*"` 全租户 | 仅 `(account_id, owner_user_id)` 本人可见 |
| Transport | streamable_http / sse / http / stdio | 默认仅 `in_process` / `stdio`，可被策略加白 |
| 身份传播 | 可注入 `X-Acct-Id` / `X-User-Id` | 默认禁止注入企业身份头，避免冒充 |
| Destructive 工具 | 由 `ToolPermissionMatrix` 集中治理 | 默认必须 `UserLocalPolicy.require_user_confirmation_for_destructive`，每次调用触发审批 |
| 凭据 | vault / kv，账户级共享 | 用户级独立凭据；adapter 不允许跨用户复用 |
| 并发 | 不限或按 server 限流 | 强制 `UserLocalPolicy.max_concurrent_calls` |
| Egress | 按企业网络策略 | `allowed_egress_hosts` 白名单兜底 |
| 审计 | 全量入 `intent_events` + TaskServer | 同上，并额外标记 `ownership=user_local` |

`MCPServerRegistry.require_access()` 在调用入口处统一执行可见性校验，所以
即便 Planner 拿到了某个 capability_name，也无法越权调用其他租户/用户的 server。

### Out-of-scope（v1）

- MCP server 自身的反向 push（server → client 主动事件）；
- 多 tenant 共享同一 stdio 进程的复用（v1 直接每租户独立连接，简单优先）；
- MCP `resources` / `prompts` 双向类型，仅先实现 `tools`。

## 2. 总体架构

```text
PlanAgent (capability_type="mcp", capability_name="<server>.<tool>")
        |
        v
Executor._invoke_registered_capability
        |
        v
    MCPAdapter
        ├── MCPServerRegistry         # tenant + server descriptor
        ├── MCPConnectionPool         # 每 (account_id, server_id) 一份 client，可复用
        ├── MCPAuthProvider           # bearer / oauth2 / mtls
        ├── MCPDiscoveryService       # tools/list + 缓存 + TTL
        ├── MCPSchemaValidator        # JSON Schema (Draft 2020-12) 校验
        ├── MCPInvoker                # tools/call + timeout/retry/circuit breaker
        ├── MCPErrorMapper            # 协议错误 -> normalized result
        └── MCPAuditLogger            # intent_events + tracing span
```

数据流：

```text
1. Discovery（启动 / TTL 过期 / 手动 refresh）
   Registry → ConnectionPool.get → Discovery.list_tools → 注册到 CapabilityRegistry
2. Plan
   Planner 看到的 capability 是 "mcp:<server>.<tool>"
3. Execute
   Executor → MCPAdapter.execute(AdapterRequest)
     ├── 解析 server_id / tool_name / arguments
     ├── ToolPermissionMatrix.enforce
     ├── 租户 allowlist 校验
     ├── SchemaValidator.validate(arguments)
     ├── Invoker.call(server_id, tool, args, timeout)
     │     └── 重试 + 熔断
     ├── ErrorMapper.map(exception_or_response)
     └── AuditLogger.write
4. 结果归一化
   返回 { state, result, artifact_id, artifacts, a2a_task_id="" }
```

## 3. 数据模型

### 3.1 MCPServerDescriptor

存储于 `tenant_capabilities` + 新增 `mcp_servers` 表（或直接放 capability metadata），
用于描述一个 MCP server 实例。

```python
@dataclass(frozen=True)
class MCPServerDescriptor:
    server_id: str                       # 全局唯一标识，例："jira-cloud-v3"
    account_id: str                      # 租户绑定；"*" 表示全租户共享
    transport: str                       # "stdio" | "http" | "sse" | "streamable_http"
    endpoint: str                        # http URL 或 stdio launch spec
    launch_argv: list[str] | None        # stdio: 启动命令 + 参数
    auth: MCPAuthConfig
    discovery_ttl_seconds: int = 300
    call_timeout_seconds: float = 30.0
    max_retries: int = 2
    circuit_breaker: CircuitBreakerConfig = field(...)
    allow_tools: list[str] | None = None  # 租户/全局工具白名单
    deny_tools: list[str] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
```

### 3.2 MCPAuthConfig

```python
@dataclass(frozen=True)
class MCPAuthConfig:
    mode: str               # "none" | "bearer" | "api_key_header" | "oauth2_cc" | "mtls"
    bearer_token_ref: str   # 凭据存储引用，例：vault://tenants/<acct>/mcp/jira
    header_name: str = "Authorization"
    oauth2: OAuth2ClientCredentials | None = None
    mtls: MTLSConfig | None = None
    propagate_user_identity: bool = False  # True 时把 user_id/account_id 注入 headers
```

凭据必须只存引用（vault/k8s secret/env），adapter 在调用前再解引用，禁止
明文落库或落日志。

### 3.3 MCPToolDescriptor（discovery 输出）

```python
@dataclass(frozen=True)
class MCPToolDescriptor:
    server_id: str
    name: str                       # MCP tool name
    qualified_name: str             # f"{server_id}.{name}"，作为 Capability.name
    title: str
    description: str
    input_schema: dict              # MCP server 返回的 JSON Schema
    output_schema: dict | None
    annotations: dict[str, Any]     # readOnlyHint / destructiveHint / idempotentHint 等
    discovered_at: datetime
```

注册到 `CapabilityRegistry` 时映射：

```python
CapabilityDescriptor(
    name=tool.qualified_name,
    type=CapabilityType.MCP,
    description=tool.description,
    endpoint=server.endpoint,
    input_schema=tool.input_schema,
    auth_config={"mode": server.auth.mode},     # 不放敏感字段
    metadata={
        "server_id": server.server_id,
        "tool_name": tool.name,
        "annotations": tool.annotations,
        "idempotent": bool(tool.annotations.get("idempotentHint")),
        "destructive": bool(tool.annotations.get("destructiveHint")),
    },
    source="mcp",
)
```

### 3.4 AdapterRequest.metadata 约定

Planner 输出的 step 必须把工具入参放在 `metadata.arguments`：

```json
{
  "capability_type": "mcp",
  "capability_name": "jira-cloud-v3.create_issue",
  "metadata": {
    "arguments": {"projectKey": "INFRA", "summary": "新建工单"}
  }
}
```

adapter 不会从自然语言 `task_prompt` 推参；推参由 Planner 完成。

## 4. Discovery

```
MCPDiscoveryService.list_tools(server_descriptor) -> list[MCPToolDescriptor]
```

- 首次调用：通过 `initialize` 协商协议版本，再 `tools/list` 分页拉取。
- TTL 缓存：每 `discovery_ttl_seconds` 过期一次；可显式 `refresh()`。
- 失败行为：返回上次缓存 + 异步重试；只有从未成功过才抛 `MCPDiscoveryError`。
- 注册策略：discovery 完成后调用 `CapabilityRegistry.register` 覆盖该 server 旧 tool；
  支持热加载，避免重启服务。
- 安全策略：
  - 仅注册通过 `allow_tools` / `deny_tools` 的工具；
  - `destructiveHint=true` 的工具默认进 `ToolPermissionMatrix` ASK；
  - 工具 schema 缺失 / 不合法 → 不注册，记 warning。

## 5. Schema 校验

- 使用 `jsonschema` 库，Draft 2020-12。
- 校验时机：
  1. discovery：保证 server 给的 schema 本身合法；
  2. invoke 前：用 `MCPToolDescriptor.input_schema` 校验 `metadata.arguments`；
  3. invoke 后（可选）：用 `output_schema` 校验返回，schema 不匹配时降级为 warning，
     不阻断 result，避免 server 升级时 silent break user。
- 校验失败：抛 `MCPInputValidationError`，由 `MCPErrorMapper` 落到
  `state="failed"`，并把第一个 validator 错误（path + message）写入 `result`。

## 6. Auth

设计原则：**租户隔离 + 引用式凭据 + 不落盘**。

支持模式：

| mode | 行为 |
|---|---|
| `none` | 直连，不加 header。 |
| `bearer` | `Authorization: Bearer <vault.get(bearer_token_ref)>`。 |
| `api_key_header` | 自定义 header，name = `header_name`。 |
| `oauth2_cc` | client_credentials grant，缓存 token，到期前 60s 自动刷新；token 缓存 key = `(account_id, server_id)`。 |
| `mtls` | 客户端证书；证书引用同样走 vault。 |

身份传播（可选）：当 `propagate_user_identity=True`，额外注入：

```
X-Acct-Id: <account_id>
X-User-Id: <user_id>
X-Trace-Id: <trace_id>
```

让上游 MCP server 可以按真实身份做二级 authz / 审计。

凭据 cache：

- key: `(account_id, server_id, mode)`；
- value: 过期时间 + token；
- 当用户跨租户切换时，**禁止**复用 cache；
- 每个进程内 in-memory + TTL，不持久化。

## 7. Timeout、Retry、Circuit Breaker

```python
@dataclass(frozen=True)
class CircuitBreakerConfig:
    failure_threshold: int = 5         # 连续失败次数触发 open
    recovery_seconds: float = 30.0     # open 后多久允许 half-open
    half_open_max_calls: int = 1
```

- 每次 `tools/call` 都有 hard timeout（`call_timeout_seconds`），默认 30s；
- 重试只对 **transport-level 错误 + 5xx + 显式 `retryable=true`** 生效，不重试 4xx / 业务错误；
- 重试退避：`min(backoff * 2^n, 8s) + jitter`；
- 工具 `idempotentHint=false` → 不允许重试，超过即报错；
- 熔断：按 `(account_id, server_id)` 维度统计失败，OPEN 状态下直接 `MCPCircuitOpenError`，
  快速失败避免拖垮整个会话；
- 取消：上层 Executor 的 task 被取消时，必须能 cancel 在飞的 MCP 调用（`asyncio.wait_for` + `client.aclose()`）。

## 8. Error Mapping

所有内部异常都派生自 `MCPAdapterError`：

| 错误类 | 触发条件 | 映射到 Executor |
|---|---|---|
| `MCPDiscoveryError` | discovery 失败且无缓存 | state="failed", result="MCP discovery failed: <reason>" |
| `MCPInputValidationError` | 入参 schema 不匹配 | state="failed", result="Invalid arguments at <jsonpath>: <msg>" |
| `MCPAuthError` | 401/403 / 拿不到 token | state="failed", result="MCP auth failed", artifacts 含 obfuscated reason |
| `MCPRateLimitError` | 429 / server 显式限流 | state="failed", result="rate limited; retry-after=Ns" |
| `MCPTimeoutError` | hard timeout | state="failed", result="timeout after Xs" |
| `MCPCircuitOpenError` | 熔断 OPEN | state="failed", result="circuit open for <server>" |
| `MCPProtocolError` | JSON-RPC 解析异常 / 协议版本不匹配 | state="failed", result="protocol error: <code>" |
| `MCPToolError` | server 返回 `isError=true` | state="failed", result=tool 文案；`metadata.tool_error_code` |
| `MCPTransportError` | 网络异常 | state="failed", result="transport error: <kind>" |

成功结果归一化：

```python
{
    "a2a_task_id": "",
    "state": "completed",
    "result": <stringified content>,       # 多 part 拼接，code/json 保留 fence
    "artifact_id": f"mcp::{server_id}::{call_id}",
    "artifacts": json.dumps(content_parts, ensure_ascii=False),
}
```

`content_parts` 严格按 MCP 规范的 `content` 数组保留（text/image/resource），方便
SummaryAgent 或前端二次渲染。

## 9. 租户隔离

| 维度 | 实现 |
|---|---|
| Server visibility | `MCPServerRegistry.list_for(account_id)` 只返回 `account_id == acct or "*"`。 |
| Tool allowlist | discovery 后写入 `tenant_capabilities`，IntentContext 自动按租户启用。 |
| Connection pool | key = `(account_id, server_id)`，禁止跨租户复用 socket。 |
| Auth cache | 同上。 |
| Audit | `intent_events` / TaskServer artifact 必须带 `account_id`、`user_id`、`session_id`、`server_id`、`tool_name`、`status`、`duration_ms`。 |
| Permission | `ToolPermissionMatrix.enforce(task_prompt)` 仍生效；MCP 工具新增 `destructiveHint` 时自动按 ASK/DENY 处理。 |

## 10. 与现有模块集成点

- `capabilities.py`：新增 `_build_mcp_adapter()` 与 `SupervisorCapabilities.mcp_adapter`，
  Executor 启动时通过 `register_adapter(CapabilityType.MCP, mcp_adapter)` 挂载。
- `capability_registry.py`：MCP discovery 结果通过 `register` 合并；新增辅助
  `build_mcp_capabilities(server_descriptors)`。
- `intent/router.py`：可在 glossary / a2a 后追加 mcp 匹配（按 `capability_type==mcp`），
  并在 grounding 阶段判断该工具是否仍在 allowlist。
- `executor/executor.py`：现有 `_invoke_registered_capability` 已可走通；MCP adapter
  实现 `CapabilityAdapter.execute` 即可。
- `harness.py::ToolPermissionMatrix`：新增 `mcp_call` 规则；destructive MCP 工具调用
  前由 matrix 拦截 / 升级为 ASK。
- `storage/`：建议新增 `mcp_servers` 表 + 迁移，长期持久化 server descriptor；
  v1 也可先用环境变量 + JSON 文件 + per-tenant override。
- `client/app_center_client.py`：每次 MCP 调用作为 step artifact 写回 TaskServer。

## 11. 配置形态（环境变量）

```bash
# 全局开关
SUPERVISOR_ENABLE_MCP=true

# Server 描述（JSON list）
SUPERVISOR_MCP_SERVERS='[
  {
    "server_id": "jira-cloud-v3",
    "account_id": "*",
    "transport": "streamable_http",
    "endpoint": "https://mcp.internal/jira",
    "auth": {"mode": "oauth2_cc",
             "oauth2": {"token_url": "https://idp/token",
                        "client_id_ref": "vault://...",
                        "client_secret_ref": "vault://...",
                        "scope": "jira.issues.write"}},
    "discovery_ttl_seconds": 600,
    "call_timeout_seconds": 20,
    "max_retries": 1,
    "allow_tools": ["create_issue", "search_issues"]
  }
]'

# 凭据解引用 provider，默认 env，可扩展 vault/k8s
SUPERVISOR_MCP_SECRET_PROVIDER=env
```

`SUPERVISOR_MCP_SERVERS` 也支持指向文件路径，避免环境变量长度爆炸。

## 12. 可观测性

每次调用结束 emit 一条结构化 log（同时入 `intent_events` 表）：

```
event=mcp.call
account_id=...
user_id=...
session_id=...
task_id=...
step_id=...
server_id=...
tool=...
status=completed|failed
http_status=...
attempt=1
duration_ms=...
input_bytes=...
output_bytes=...
error_class=...
trace_id=...
```

错误样本可被回放到 dev 环境，结合 `tests/test_mcp_adapter.py` 形成回归集。

## 13. 实现拆解（落地路径）

| 阶段 | 内容 |
|---|---|
| P0 | MCP server / tool 数据模型、配置加载器、`MCPAdapterError` 体系。 |
| P1 | InProcess MCP transport + discovery + schema 校验 + 单测（本文档 §15）。 |
| P2 | **Done** ✅ `mcp_adapter/http_transport.py`：JSON-RPC over HTTP，401/403→`MCPAuthError`、429→`MCPRateLimitError`、5xx→`MCPTransportError`、JSON-RPC error→`MCPProtocolError`、自定义 header 转发；测试 `tests/test_mcp_http_transport.py` 8 case。 |
| P3 | OAuth2 client-credentials + token cache（接口已留在 `MCPAuthProvider._oauth2_token`，token_fetcher 传入即可）+ mTLS（transport 层接入，未落地）。 |
| P4 | Circuit breaker + 熔断指标 + structured audit。 |
| P5 | 与 IntentRouter、PlanAgent prompt 联调；mcp eval 样例。 |
| P6 | `mcp_servers` 表 + repository + 管理后台读写。 |

## 14. 风险与权衡

- **租户凭据外泄**：必须强制 vault 引用，禁止把凭据写到 prompt / log / audit；
  单测里要覆盖 `repr(MCPAuthConfig)` 不会泄漏 token。
- **discovery 抖动**：MCP server 重启可能瞬时清空工具集；adapter 必须使用 TTL 缓存 +
  软失效，避免 IntentRouter 把存量任务标记为 "unsupported"。
- **non-idempotent 工具的重试风险**：必须以 `idempotentHint` 为准；缺省视为 false。
- **stdio 进程泄漏**：connection pool 退出时必须 `aclose()`；进程级 signal handler
  统一回收。
- **schema 漂移**：output_schema 不匹配先告警不阻断，避免 server 升级后 chat 整体不可用。

## 15. 测试矩阵

详见 `tests/test_mcp_adapter.py`，最小集应覆盖：

1. discovery 成功 → CapabilityRegistry 出现 `mcp` 类型 capability。
2. discovery 失败且无缓存 → 抛 `MCPDiscoveryError`；有缓存 → 返回旧结果。
3. invoke 入参不匹配 schema → `state="failed"`，错误信息含 jsonpath。
4. invoke 超时 → `state="failed"`，`error_class=MCPTimeoutError`。
5. invoke 5xx 重试一次后成功 → `state="completed"`；non-idempotent 工具不重试。
6. server 返回 `isError=true` → `state="failed"`，artifacts 保留原 content。
7. bearer/oauth2 token 注入正确，凭据不出现在 log/audit。
8. 跨租户隔离：account A 的 server 不出现在 account B 的 `CapabilityRegistry`。
9. circuit breaker：连续失败 N 次后直接快速失败，进入 half-open 后恢复。
10. permission matrix：destructive 工具触发 DENY 时直接拒绝。
