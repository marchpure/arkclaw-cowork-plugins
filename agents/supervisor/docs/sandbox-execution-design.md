# Skills Sandbox Execution Closure Design

## 1. 背景与目标

`SuperAgent` 永远禁止直接执行系统级操作（文件、shell、网络资源），所有这类动作
都要委托给受控的 skills sandbox。今天 `harness.py::ToolPermissionMatrix` 已经
把规则锁死，但 sandbox 端真实的 task submit / status / artifact / cancel 链路还
没有打通。本文档定义 Sandbox 执行闭环：

- 让 PlanAgent / Executor 通过统一接口提交 sandbox 任务；
- 在调用入口对租户、用户、操作类型做硬权限校验；
- 长任务以 job 形式异步执行，supervisor 通过轮询 / push 拿到状态和 artifact；
- artifact 走共享 iDriver 网盘，supervisor 仅保留引用；
- 失败 / 超时 / 取消有清晰的状态机；
- 全流程可审计、可重放，与 TaskServer 同步。

参考：
- 入口 system constraint → `capabilities.py::build_superagent_system_constraints`
- 权限矩阵 → `harness.py::ToolPermissionMatrix`
- 既有 builtin tool → `veadk.tools.builtin_tools.execute_skills`
- Executor 集成点 → `executor/executor.py::_invoke_registered_capability`
- 同 MCP 设计共享数据模型思路 → `docs/mcp-adapter-design.md`

## 2. 总体架构

```text
PlanAgent  ──┐
              │  capability_type="skills_sandbox"
              ▼
Executor._invoke_registered_capability
              │
              ▼
        SandboxAdapter (CapabilityAdapter)
              │
              ▼
        SandboxClient
        ├── submit(SandboxJobSpec) → SandboxJobHandle
        ├── poll(handle) → SandboxJobStatus
        ├── fetch_artifacts(handle) → list[SandboxArtifact]
        ├── cancel(handle)
        └── stream_logs(handle)   # 可选
              │
              ▼
  Remote Sandbox Backend (Skill Runner)
              │
              ▼
  Shared iDriver path (artifacts, logs, stdout/stderr snapshots)
```

数据流约束：

1. PlanAgent 输出 step 时声明 `capability_type="skills_sandbox"`，
   `metadata.skill` 指定 skill id；`metadata.inputs` 提供受 schema 校验的参数。
2. SandboxAdapter 在调用前执行：
   - `ToolPermissionMatrix.enforce(task_prompt)` 二次确认；
   - 按 (`account_id`, `user_id`, `skill_id`) 校验 skill 是否对该用户启用；
   - skill metadata 标注 `destructive=true` 时强制走审批回调。
3. SandboxClient 把请求转换为远程 backend 的 job submit。
4. 长任务进入轮询循环（带 hard timeout + 取消传播）。
5. 完成后从共享 iDriver 拉 artifact 元数据；正文不下载，仅返回引用 URL。

## 3. 角色与边界

| 角色 | 责任 |
|---|---|
| PlanAgent | 把意图拆成 atomic skills sandbox step，含 inputs / artifact 出口约定 |
| SandboxAdapter | capability 协议 → SandboxClient；权限、审计、状态归一化 |
| SandboxClient | 与远程 backend 的 transport，多 backend 可插拔 |
| Skill Runner Backend | 实际执行 shell/file/code 操作的受控进程/容器 |
| iDriver | artifact 与日志的持久化层，跨实例数据交换的唯一通道 |
| TaskServer | 任务 runtime 状态权威（artifact_id、state、final） |

## 4. 数据模型

### 4.1 SandboxJobSpec

```python
@dataclass(frozen=True)
class SandboxResourceLimits:
    cpu: float | None = None
    memory_mb: int | None = None
    timeout_seconds: float = 600.0
    max_artifact_bytes: int = 64 * 1024 * 1024
    network_egress: tuple[str, ...] = ()


@dataclass(frozen=True)
class SandboxJobSpec:
    skill_id: str                    # 注册过的 skill，例 "bash_runner"
    inputs: dict[str, Any]           # 经 JSON Schema 校验
    account_id: str
    user_id: str
    session_id: str
    task_id: str
    step_id: str
    trace_id: str
    idriver_workdir: str             # 任务运行目录，sandbox 写盘只允许在此
    expected_artifacts: list[str] = ()
    destructive: bool = False        # 高危操作（rm / push / drop 等）
    require_approval: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    resource_limits: SandboxResourceLimits = field(default_factory=SandboxResourceLimits)
```

### 4.2 SandboxJobHandle / SandboxJobStatus

```python
class SandboxJobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class SandboxJobHandle:
    job_id: str
    backend: str
    submitted_at: datetime
    spec: SandboxJobSpec


@dataclass(frozen=True)
class SandboxJobStatus:
    job_id: str
    state: SandboxJobState
    progress: float = 0.0
    exit_code: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    message: str = ""
    artifacts: list["SandboxArtifact"] = field(default_factory=list)
    logs_tail: list[str] = field(default_factory=list)
```

### 4.3 SandboxArtifact

```python
@dataclass(frozen=True)
class SandboxArtifact:
    artifact_id: str
    kind: str               # "file" | "dir" | "text" | "json"
    name: str
    idriver_path: str       # 共享网盘的相对路径
    size_bytes: int
    sha256: str
    mime_type: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
```

Supervisor 永远不下载 artifact 正文，只透传 `idriver_path`；下游消费者
（其他 sandbox / 用户前端）凭路径访问。

## 5. SandboxClient 协议

```python
class SandboxClient(Protocol):
    async def submit(self, spec: SandboxJobSpec) -> SandboxJobHandle: ...
    async def poll(self, handle: SandboxJobHandle) -> SandboxJobStatus: ...
    async def fetch_artifacts(self, handle: SandboxJobHandle) -> list[SandboxArtifact]: ...
    async def cancel(self, handle: SandboxJobHandle, *, reason: str = "") -> None: ...
    async def aclose(self) -> None: ...
```

具体实现：

- `InMemorySandboxClient`：测试用，把 skill handler 直接 await 跑掉。
- `HTTPSandboxClient`：基于 httpx 调用远程 Skill Runner API（`POST /jobs`、
  `GET /jobs/{id}`、`POST /jobs/{id}/cancel`、`GET /jobs/{id}/artifacts`）。
- 后续可接入 K8s Job / Volcano / 现有 execute_skills runtime。

## 6. 状态机与时序

```text
QUEUED ──(runner picked up)──▶ RUNNING ──(success)──▶ COMPLETED
   │                              │
   │                              ├─(failure)──▶ FAILED
   │                              ├─(hard timeout)──▶ TIMEOUT
   │                              └─(adapter cancel)──▶ CANCELLED
   └─(adapter cancel)──▶ CANCELLED
```

- `SandboxJobPoller` 是 adapter 内部的轮询协程：默认初始间隔 0.5s，
  指数退避到 5s，超过 `resource_limits.timeout_seconds` 触发 `cancel + TIMEOUT`。
- 取消语义：上层 Executor task 被取消 → adapter 在 `finally` 里调用
  `client.cancel(handle)`，避免长 job 泄漏。
- 幂等：`SandboxJobSpec` 自带 `trace_id`，backend 必须基于 `(account_id, trace_id)`
  做 dedup，防止 supervisor 重试时重复执行 destructive 操作。

## 7. 权限模型

| 操作类型 | 决策点 | 说明 |
|---|---|---|
| 任意 skill 提交 | `ToolPermissionMatrix.enforce(task_prompt)` | 已有规则不变 |
| skill 是否对当前租户/用户启用 | `SandboxPolicy.is_allowed(account_id, user_id, skill_id)` | 默认 deny，需后台开启 |
| destructive skill | `SandboxApprovalChecker` | 必须 user 显式确认；前端弹窗 |
| 资源 limit | spec.`resource_limits` + backend cap | adapter 拒绝超 backend cap 的请求 |
| 出口网络 | `resource_limits.network_egress` 白名单 | backend 在容器层执行 iptables/egress proxy |
| 工作目录 | 只能写 `idriver_workdir` | 由 backend 强制 chroot；supervisor 仅传路径 |

`SandboxPolicy` 支持按 (`account_id`, `user_id`) overrides，
default deny → 用户拿不到任何 skill，明确开启后才生效。

## 8. 错误归一化

所有 sandbox 异常派生自 `SandboxError`：

| 错误类 | 触发 | 映射 |
|---|---|---|
| `SandboxPermissionDenied` | 策略拒绝 | state="failed", result="permission denied: <reason>" |
| `SandboxValidationError` | 输入 schema 不合法 | state="failed", result=path+message |
| `SandboxSubmitError` | submit 阶段 backend 不可达 | state="failed", result="sandbox submit failed" |
| `SandboxTimeout` | 轮询达 hard timeout | state="failed", metadata.timeout=true |
| `SandboxCancelled` | 主动取消 | state="failed", metadata.cancelled=true |
| `SandboxJobFailed` | backend 返回 FAILED | state="failed", metadata.exit_code |
| `SandboxArtifactMissing` | 预期 artifact 缺失 | state="failed", metadata.missing=[...] |

成功结果：

```python
{
    "a2a_task_id": "",
    "state": "completed",
    "result": <text summary>,
    "artifact_id": f"sandbox::{job_id}",
    "artifacts": json.dumps([asdict(a) for a in artifacts]),
    "metadata": {"job_id": ..., "exit_code": 0, "duration_ms": ...},
}
```

## 9. 与现有模块集成

- `capability_registry.py`：新增 capability type 常量并把 sandbox 注册为
  内置能力；descriptor 中携带可用 skill 列表。
- `executor/executor.py`：已有非 A2A adapter 分发路径，sandbox adapter 直接挂上
  `register_adapter(CapabilityType.SKILLS_SANDBOX, SandboxExecutorAdapter)`。
- `harness.py`：保留权限矩阵；sandbox adapter 在 enforce 之外补充 skill 层 deny。
- `client/app_center_client.py`：sandbox 状态变更 / artifact 完成时通过
  `update_task` 同步 TaskServer，与 A2A 子任务一致。
- `intent/router.py`：当 IntentAgent 判定需要文件/shell/code 操作时，应直接
  路由到 `skills_sandbox`，禁止落入 direct answer。
- `storage/`：建议新增 `sandbox_jobs` 表持久化 (account_id, user_id, job_id,
  trace_id, state, artifact_root, started_at, completed_at)。

## 10. 配置形态（环境变量）

```bash
SUPERVISOR_SANDBOX_BACKEND=http               # in_memory | http | k8s
SUPERVISOR_SANDBOX_BASE_URL=https://skill-runner.internal
SUPERVISOR_SANDBOX_TIMEOUT=600
SUPERVISOR_SANDBOX_POLL_MIN=0.5
SUPERVISOR_SANDBOX_POLL_MAX=5
SUPERVISOR_SANDBOX_IDRIVER_ROOT=/idriver
SUPERVISOR_SANDBOX_POLICY='{
  "defaults": {"allow_skills": []},
  "accounts": {
    "acct-1": {"allow_skills": ["bash_runner", "file_io"],
                "destructive_skills": ["bash_runner"]}
  }
}'
```

## 11. 可观测性

每次 submit / status 变化 / 完成 emit 一条 structured log，统一字段：

```
event=sandbox.submit|sandbox.transition|sandbox.completed
account_id=...
user_id=...
session_id=...
task_id=...
step_id=...
job_id=...
skill_id=...
state=...
duration_ms=...
exit_code=...
artifact_count=...
trace_id=...
```

## 12. 实现拆解

| 阶段 | 内容 |
|---|---|
| P0 | 数据模型、SandboxError 体系、SandboxPolicy、SandboxApprovalChecker。 |
| P1 | `InMemorySandboxClient` + adapter + executor 集成 + 测试。 |
| P2 | **Done** ✅ `sandbox/http_client.py`：`POST /jobs / GET /jobs/{id} / POST /jobs/{id}/cancel / GET /jobs/{id}/artifacts`，4xx/5xx 归一化为 `SandboxSubmitError`，cancel 透传 reason；测试 `tests/test_sandbox_http_client.py` 6 case。 |
| P3 | Artifact 校验（缺失 / 超限）+ iDriver path 规范化。 |
| P4 | TaskServer 同步 + structured audit。 |
| P5 | 与 K8s Job / Skill Runner 真实联调。 |
| P6 | `sandbox_jobs` 表 + 历史查询。 |

## 13. 测试矩阵

详见 `tests/test_sandbox_adapter.py`，最小集：

1. 默认 deny：未启用 skill → `SandboxPermissionDenied`。
2. 普通 skill 调用成功 → state=completed，artifact 元数据透传。
3. destructive skill：未审批 → 拒绝；审批通过 → 正常执行。
4. submit 失败 → state=failed，metadata 含错误代码。
5. 轮询超时 → adapter 主动 cancel，state=failed，metadata.timeout。
6. 主动取消 → backend 收到 cancel，state=failed，metadata.cancelled。
7. 预期 artifact 缺失 → 失败，列出缺失项。
8. 跨用户隔离：另一个 user_id 拿不到非自己提交的 job。

## 14. 与 MCP adapter 的关系

MCP 是 ArkClaw 调外部工具的统一接口，sandbox 是 ArkClaw 自己运行受控代码的
统一接口。两者复用同一套权限矩阵和审计语义，但 lifecycle 不一样：MCP 调用是
single shot RPC，sandbox 是 long-running job。Adapter 两边都实现
`CapabilityAdapter`，Executor 不需要做特殊分发。
