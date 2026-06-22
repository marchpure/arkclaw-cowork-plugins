# Claude Code 执行任务：按 Session 实现聊天上下文与自动压缩

## 任务目标

在 `agents/supervisor` 当前代码基础上，实现可用于 Console Chat 的多轮上下文和按 session 隔离的上下文压缩能力。

最终效果：

1. 同一个聊天 thread / session 的后续提问会携带必要的历史上下文调用模型。
2. 不同 `account_id`、`user_id`、`session_id` 的历史、摘要和文件上下文严格隔离。
3. 历史过长时自动生成可追溯的 context checkpoint，模型输入使用“压缩摘要 + 最近原文 + 当前问题”。
4. 支持用户手动压缩当前会话。
5. ADK events 继续作为运行时权威记录；压缩不能删除、篡改或替代原始运行事件。

本任务需要直接实现代码、migration、测试和文档，不只写设计稿。

## 开始前必须确认的事实

请先读取当前工作区代码和未提交变更，**不要 reset 或覆盖其他人已经实现的修改**。当前已知基线如下，以实际代码为最终准：

- `console_threads.py` 已提供 chat thread/message store，每个 thread 持有独立 `session_id`。
- `storage/migrations/0002_console_chat_threads.sql` 已新增 `chat_threads`、`chat_messages`、`chat_projects`、`chat_shares`。
- `webui/app.js` 当前通过 `POST /api/submit` 发送对话，并在响应完成后将 user/assistant 消息持久化到 thread。
- `console_routes.py` 的 `/api/submit` 接收 `thread_id`，但当前主要用于任务记录，并未将 thread 历史拼入 LLM 调用。
- `console_chat.py::_llm_chat()` 当前仅发送本轮 `prompt`，因此 Console Chat 还不是真正的多轮模型对话。
- `context_engine.py` 当前处理的是 task step 依赖结果的预算和摘要，不是用户聊天 session 的压缩实现。
- ADK `/run`、`/run_sse` 及 session/events 由 Google ADK / veADK 管理，产品侧不能复制或覆盖其权威运行态。

## 铁律与边界

实施时必须遵守 `agents/supervisor/agent.md`，尤其是租户隔离、安全执行和日志规范，并满足以下要求：

### 多租与权限

- 压缩作用域唯一键为 `(account_id, user_id, session_id)`；若绑定产品线程，还必须验证 `thread_id` 属于同一身份和 session。
- `account_id` / `user_id` 必须来自已解析的请求身份，不能信任 body 传入的身份字段。
- 任意读取、写入、压缩、删除 checkpoint 的路径都必须校验 `account_id + user_id + session_id`，不能仅凭 `thread_id` 或 `session_id` 查询。
- 不允许从其他 thread、其他 user 或其他 tenant 注入对话摘要、文件证据、任务状态。
- 压缩摘要不得改变权限、审批状态、sandbox 策略和数据访问范围；这些属于不可压缩的系统约束。

### 数据与审计

- 不删除原始 `chat_messages`，不删除或重写 ADK events。
- checkpoint 是派生的模型输入优化层，必须记录覆盖到哪个 message，以及生成策略版本。
- summary 中如保留 citation、artifact、task id、审批状态，必须使用结构化字段，不能仅依赖一段自由文本。
- 日志只能在 `INFO` 记录范围、数量、耗时和 ID，不得输出原始聊天正文或敏感 summary；正文只允许按既有日志规则进入受控 `DEBUG`。

### 范围控制

- 本任务只实现上下文链路和必要的小范围 Console 提示，不重构整个页面视觉布局。
- 不把 Console mock `/api/submit` 冒充 ADK `/run_sse` 已经共享压缩逻辑：如暂未统一，文档中明确 Todo。
- 不将长期记忆 index 当作 session checkpoint；长期记忆仍按租户隔离，聊天压缩另行存储。

## 交付内容

### 1. SessionContextManager

新增一个清晰独立的模块，建议为：

```text
agents/supervisor/session_context.py
```

也可以按现有代码风格拆成 `context/` 包，但不要把聊天压缩混入任务执行专用的 `context_engine.py`。

建议包含下列职责和可测试的数据结构：

```python
@dataclass(frozen=True)
class SessionContextPolicy:
    max_input_chars: int
    compact_trigger_chars: int
    recent_message_count: int
    max_summary_chars: int
    policy_version: str

@dataclass
class SessionContextCheckpoint:
    checkpoint_id: str
    account_id: str
    user_id: str
    session_id: str
    thread_id: str
    up_to_message_id: str
    summary_text: str
    retained_facts: list[dict]
    citations: list[dict]
    open_tasks: list[dict]
    approx_tokens: int
    policy_version: str
    created_at: str

@dataclass
class SessionContextBundle:
    messages: list[dict[str, str]]
    checkpoint: SessionContextCheckpoint | None
    compacted: bool
    source_message_count: int
    approx_input_tokens: int
```

核心方法至少包含：

```python
build_context(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    thread_id: str,
    current_prompt: str,
) -> SessionContextBundle

compact_session(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    thread_id: str,
    force: bool = False,
) -> SessionContextCheckpoint | None
```

实现要求：

- 必须通过 thread store 的身份校验读取当前线程。
- `build_context()` 读取的是已落库历史，再将 `current_prompt` 显式追加为最后一条 user message。当前前端在回答返回后才持久化本轮消息，不能遗漏当前输入。
- 预算未超限时：使用当前 thread 的近期历史和本轮 prompt，不生成 checkpoint。
- 预算超限时：压缩较早消息，保留最近若干轮原文，并把 checkpoint 与当前 prompt 拼装进模型上下文。
- 如已存在 checkpoint，只压缩该 checkpoint 后新增且已越过保留窗口的消息，避免每次重复汇总全部历史。
- 预算计算首期可采用稳定的字符数估算 token，例如 `ceil(chars / 4)`；设计成可替换策略，后续可接 tokenizer。
- 压缩器必须可注入，以便单测使用 deterministic fake summarizer，不依赖真实模型 key。

推荐环境变量，提供安全默认值并补到 `.env.example`：

```bash
SUPERVISOR_CONTEXT_COMPACTION_ENABLED=true
SUPERVISOR_CONTEXT_COMPACT_TRIGGER_CHARS=16000
SUPERVISOR_CONTEXT_MAX_INPUT_CHARS=24000
SUPERVISOR_CONTEXT_RECENT_MESSAGES=12
SUPERVISOR_CONTEXT_MAX_SUMMARY_CHARS=4000
```

### 2. 存储与 Migration

新增 migration：

```text
agents/supervisor/storage/migrations/0003_session_context_checkpoints.sql
```

同时更新 `storage/schema.sql` 的当前完整快照，增加类似下表的产品层派生存储：

```sql
CREATE TABLE IF NOT EXISTS session_context_checkpoints (
  checkpoint_id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '',
  up_to_message_id TEXT NOT NULL,
  summary_text TEXT NOT NULL DEFAULT '',
  retained_facts_json TEXT NOT NULL DEFAULT '[]',
  citations_json TEXT NOT NULL DEFAULT '[]',
  open_tasks_json TEXT NOT NULL DEFAULT '[]',
  approx_tokens INTEGER NOT NULL DEFAULT 0,
  policy_version TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  FOREIGN KEY (thread_id) REFERENCES chat_threads(thread_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_session_context_checkpoints_scope_created
  ON session_context_checkpoints(
    account_id, user_id, session_id, thread_id, created_at
  );
```

存储要求：

- 扩充 `ThreadStore` 或新增专用 `SessionContextCheckpointStore`；两种选择都必须同时支持 `InMemoryThreadStore` 和 `SqliteThreadStore` 测试路径。
- 查询 checkpoint 必须使用完整 scope 字段，并再次验证 thread ownership。
- `clear_messages` 与删除 thread 的处理必须明确：推荐清空消息时一并删除该 thread checkpoint；soft delete 后 checkpoint 不再允许读用于模型上下文。
- 更新 `storage/README.md`、`docs/database-schema.md`、`docs/module-design.md` 中已经过时的“暂不创建 chat messages”描述；现有 `0002` 已经创建了聊天产品表。

### 3. Console 多轮模型调用

修改下列模块，将 SessionContextManager 接入现有 Console 对话主流程：

```text
agents/supervisor/console_chat.py
agents/supervisor/console_routes.py
```

必要行为：

- `/api/submit` 接收到非空 `thread_id` 时，先验证当前身份对该 thread 的访问权，并确保请求 session 与 thread session 一致；不一致返回 `403` 或 `409`，不得静默使用错误 session。
- 将 `thread_id` 透传至 `ChatOrchestrator.run()`。
- 在 direct LLM 以及 adapter result + LLM synthesis 路径中使用 context bundle，而不是只传本轮 prompt。
- 将 `_llm_chat()` 从单字符串 prompt 改为接受标准 `messages` 数组；确保最后一条始终是本次用户输入。
- adapter 实际执行请求仍应只使用本轮明确指令与 adapter 所需结构化上下文，不能把整段聊天历史无差别传给 MCP 或 sandbox。
- 返回值中新增非敏感上下文元信息，便于前端提示和观测：

```json
{
  "context": {
    "session_id": "...",
    "compacted": true,
    "checkpoint_id": "...",
    "source_message_count": 24,
    "approx_input_tokens": 3600
  }
}
```

- 若模型 key 未配置，echo/fallback 路径也必须能够通过测试断言它构造了正确的 context bundle；不要因为本地没有模型就跳过上下文逻辑。

注意当前顺序：

```text
webui 发 /api/submit -> 得到回答 -> 再 POST /api/threads/{id}/messages 保存 user/assistant
```

因此首期不要要求本轮 prompt 预先存在于 `chat_messages`。服务端读取旧历史并追加本轮 prompt 即可。如果决定将持久化移动到服务端，必须保证：

- 不会因前端现有持久化产生重复消息。
- 请求重试有幂等策略。
- 对应前端和回归测试一起更新。

在没有完成这三点前，保持当前持久化协议。

### 4. 手动压缩 API

新增当前 thread 的显式压缩接口：

```http
POST /api/threads/{thread_id}/compact
```

行为：

- 从 `_identity(request)` 获取身份和 session。
- 校验 thread ownership 与 thread session。
- 调用 `compact_session(..., force=True)`。
- 返回 checkpoint 元信息，不返回不必要的原始消息正文。
- 没有可压缩历史时返回 `200` 和 `compacted=false`，而不是报错。

响应示例：

```json
{
  "ok": true,
  "compacted": true,
  "context": {
    "session_id": "session-001",
    "checkpoint_id": "ckpt-001",
    "covered_messages": 18,
    "retained_recent_messages": 12,
    "approx_tokens": 1800
  }
}
```

前端本任务只需最小接入：

- API 可供后续 `/compact` 快捷指令或菜单使用。
- 如当前 UI 已有命令面板且改动很小，可接入 `/compact`；否则在文档中标记 UI 按钮为 Todo，不要扩展为整体界面重构。

### 5. ADK `/run` 与 `/run_sse` 边界

本次必须调查当前 Google ADK / veADK 版本是否已有原生 event compaction 或可配置 context processor。

- 如果当前依赖提供可靠原生能力：写清配置方式，并补最小集成测试。
- 如果没有，**不要伪造已接入结论**。本次完成 Console `/api/submit` 链路，并在文档中将 `/run`、`/run_sse` 统一上下文组装标记为下一阶段 Todo。
- 原始 ADK events 保留为 runtime authority，禁止仅为实现 Console 压缩而清理 ADK event 历史。

## 摘要内容契约

checkpoint 的摘要必须保留以下信息，必要时放在 JSON 结构字段中：

- 用户持续有效的目标、范围、偏好和输出要求。
- 已经得出的关键结论及其引用来源。
- 文件引用、citation、artifact、task_id、尚在进行的异步任务。
- 高风险操作的审批状态和待确认事项。
- 尚未解决的问题或下一步承诺。

禁止摘要模型生成或修改：

- 身份信息与权限判断结论。
- `account_id` 可访问的数据范围。
- sandbox / 本机执行安全规则。
- 用户未作出的审批。

summary prompt 需要明确以上规则，测试至少覆盖“不得把未确认高风险动作写成已批准”。

## API 与兼容性

必须保持现有接口兼容：

- 保留 `POST /api/submit` 的已有字段和 mode 行为。
- 保留 deprecated `/api/chat/send` 可调用；可以让它无 thread 时继续单轮，有合法 thread 时复用新 context manager，并在文档写明行为。
- 不删除 `/run`、`/run_sse`、`/create_task`、`/run_task`。
- 新增字段必须是向后兼容的可选响应字段。

## 测试用例

至少补齐以下测试。测试必须使用多个独立 `account_id`，不得只测单租户 happy path。

### Unit：ContextManager

建议新增：

```text
agents/supervisor/tests/test_session_context.py
```

覆盖：

1. 同一 `(account-a, alice, session-a)` 的历史按顺序拼入模型 messages，最后追加当前 prompt。
2. `account-b` 使用相同 `session_id` 不能读到 `account-a` 的消息或 checkpoint。
3. 同 account 下不同 user 不能互读。
4. 同 user 下不同 session/thread 不能互读。
5. 未到预算阈值不生成 checkpoint。
6. 超阈值生成 checkpoint，只保留最近消息原文。
7. 存在旧 checkpoint 时只压缩增量旧历史，不重复无限膨胀。
8. checkpoint 保留 citation / open task / approval pending 的结构字段。
9. 清空 thread messages 后旧 checkpoint 不再注入上下文。

### Store 与 Migration

扩充或新增测试覆盖：

1. migration runner 应用 `0003` 后表与索引存在。
2. SQLite checkpoint round-trip。
3. 不带完整 scope 或身份错误时拒绝读取/写入。
4. `soft_delete_thread` 后不能通过 compact API 读取摘要。

### API 与模型请求

扩充：

```text
agents/supervisor/tests/test_console_chat_threads.py
agents/supervisor/tests/test_console_routes_api.py
```

覆盖：

1. `/api/submit` 对合法 thread 生成包含历史的 LLM messages；使用 fake/injected LLM，不请求外网。
2. body 中 thread 属于 account-a，但请求 header 为 account-b 时拒绝。
3. 请求 header 的 session 与 thread 的 `session_id` 不一致时拒绝。
4. `/api/threads/{thread_id}/compact` 只压缩当前身份可见 thread。
5. 达到阈值的提交响应返回 `context.compacted=true` 和 checkpoint ID。
6. adapter 调用不收到未经选择的完整聊天历史，避免向 MCP/sandbox 泄露上下文。

### 建议执行命令

Claude Code 应根据环境调整，但至少运行：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 -m pytest tests/test_session_context.py tests/test_console_chat_threads.py tests/test_console_routes_api.py tests/test_local_sqlite_store.py -q
python3 scripts/check_schema_drift.py
```

如果 pytest 因 sandbox 的本机端口限制而失败，应说明原因，并在允许的环境中重新执行；不能把未执行写成测试通过。

## 文档更新要求

实现完成后同步更新：

```text
agents/supervisor/docs/implementation-status.md
agents/supervisor/docs/module-design.md
agents/supervisor/docs/database-schema.md
agents/supervisor/docs/local-testing.md
agents/supervisor/docs/task-api-usage.md
agents/supervisor/docs/README.md
agents/supervisor/storage/README.md
agents/supervisor/agent.md
```

文档必须明确标注：

- `Done`：Console thread 独立 session、多轮 context、checkpoint migration、手动/自动压缩、隔离测试。
- `Todo`：如果本次没有打通，则标记 ADK `/run` / `/run_sse` 与 Console 使用同一 context policy 为 Todo。
- `Todo`：如未接生产 tokenizer、分布式 checkpoint store、摘要质量 eval，则明确记录后续工作。

在 `agent.md` 中新增开发规则：

- 新的对话入口必须通过 session context policy 构造模型上下文。
- context checkpoint 与消息读取必须按完整租户作用域授权。
- 原始会话/event 不得因压缩删除；摘要只能是派生层。
- 敏感上下文不得记录至 `INFO` / `WARNING` / `ERROR` 日志。

## 验收标准

以下条件全部满足，任务才算完成：

- 在同一 Console thread 连续提问时，第二轮模型输入能看到第一轮必要上下文。
- 切换至新 thread 或新 tenant 后，模型输入不含旧 thread 的任何摘要或消息。
- 超预算的 session 自动创建可审计 checkpoint，并保留最近消息原文。
- 手动 compact API 生效，且跨租户/跨用户/跨 session 请求被拒绝。
- 原始 `chat_messages` 与 ADK events 未因压缩被删除。
- migration、store、API、隔离和模型 messages 组装测试通过。
- 文档对 Done/Todo 的描述与实际代码一致。

## 可直接发送给 Claude Code 的指令

```text
请执行 agents/supervisor/docs/task-session-context-compaction.md 中定义的任务。

要求：
1. 先阅读 agents/supervisor/agent.md、现有未提交变更和任务文档列出的相关模块，保留并兼容当前已有实现，不 reset、不覆盖无关修改。
2. 直接完成代码、SQL migration、测试和文档更新，不只给方案。
3. 重点确保 account_id/user_id/session_id/thread_id 的严格隔离；原始 chat messages 与 ADK events 不因压缩被删除。
4. Console /api/submit 必须成为真实多轮上下文入口；超预算时生成 checkpoint；提供 POST /api/threads/{thread_id}/compact。
5. 使用 fake/injected summarizer 和 fake LLM 补齐多租测试，避免单测访问外网。
6. 完成后列出改动文件、API 示例、Done/Todo 状态和实际执行的测试结果。
```
