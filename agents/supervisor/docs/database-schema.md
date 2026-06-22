# Database Schema

## 结论

数据库先收敛到最小可维护版本：

- Google ADK runtime 表以 ADK `DatabaseSessionService` 为准。
- Supervisor product schema 不再创建 `conversations/messages/tasks/task_steps/task_events/files/artifacts`。
- 当前只保留多租、能力开关和 Intent 审计这些 ADK 不负责的表。
- 后续确实需要 Chat UI 投影、文件元数据、任务本地缓存时，再新增 migration。

## ADK Session Schema

ADK 运行时需要的表：

- `sessions`
- `events`
- `app_states`
- `user_states`

ADK 会通过 `DatabaseSessionService` 自动创建这些表。本仓库保留一份 SQLite 参考 SQL：

```text
agents/supervisor/storage/adk_session_schema.sqlite.sql
```

注意：这份 SQL 是参考和本地检查用，权威来源仍是已安装的 Google ADK 代码。正常情况下不需要手动执行它。

本地如果想把 ADK 表也建到同一个 SQLite 文件里做检查：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db --include-adk-session-schema
```

## Product Schema

当前产品层 SQL：

```text
agents/supervisor/storage/schema.sql                         # snapshot / review
agents/supervisor/storage/migrations/0001_arkclaw_lite_minimal_product_schema.sql
```

初始化默认走 migration runner：

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db
```

检查 `schema.sql` snapshot 是否和 migrations 漂移：

```bash
python3 scripts/check_schema_drift.py
```

只有做人工审阅或紧急对比时才用 snapshot 建库：

```bash
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db --from-snapshot
```

## 保留表

### `schema_migrations`

记录 product schema 版本。

### `tenants`

租户根对象，对应 ArkClaw `account_id`。

保留原因：ADK session 只有 `app_name/user_id/session_id`，没有 account 维度。

### `users`

租户内用户，主键是 `(account_id, user_id)`。

保留原因：同一个 `user_id` 在不同租户中必须隔离。

### `capabilities`

全局能力注册表。A2A、MCP、AI Search、企业知识、文件问答、多模态、个人任务都可以先注册在这里。

保留原因：能力注册和 adapter 配置不是 ADK session 的职责。

### `tenant_capabilities`

租户能力 allowlist，主键是 `(account_id, capability_name)`。

保留原因：IntentAgent 和 Planner 必须知道当前租户启用了哪些能力。

### `intent_events`

IntentAgent 路由审计。

保留原因：这里记录的是业务决策和 grounding 结果，不是普通 ADK event。表内保留 `adk_app_name/adk_session_id/adk_event_id`，用于追溯回 ADK runtime 记录。

## Console chat 产品表（migration 0002）

`chat_projects / chat_threads / chat_messages / chat_shares` 由 migration
`0002_console_chat_threads.sql` 创建，用于支撑测试控制台的 SPA：

- `chat_threads.session_id` — 每个线程持有独立 `session_id`，files / file_qa
  session_recent / orchestrator state 都按它隔离；缺省时回落到
  `thread_id` 兼容老快照。
- `chat_messages` 保留原始正文 + `citations_json / metadata_json`，是会话
  历史的 authoritative 数据。压缩 / 摘要不能删除或覆盖这张表。
- `chat_shares.snapshot_json` 是分享链接对应的只读快照，已剥离
  `account_id / user_id`，token 本身即 capability。

`(account_id, user_id)` 是写入入口的硬隔离边界；application 层
（`SqliteThreadStore` / `InMemoryThreadStore`）再次校验，避免任何只凭
`thread_id` 的读取路径。

## Console 会话上下文 checkpoint（migration 0003）

`session_context_checkpoints` 由 `0003_session_context_checkpoints.sql`
创建，是 SessionContextManager 的派生压缩层：

- 复合 scope `(account_id, user_id, session_id, thread_id)`，配合
  `idx_session_context_checkpoints_scope_created`。
- `up_to_message_id` 锚定该 summary 覆盖到的最新 `chat_messages` 行；新于
  锚点的消息仍以原文形式拼入模型上下文。
- `summary_text / retained_facts_json / citations_json / open_tasks_json`
  是结构化压缩输出，让 citation / 任务 id / 审批待办即使在自然语言
  summary 截断时也能保留。
- `policy_version` 在写入时定版，方便 policy 升级后按版本重压。
- 由 `console_threads.SqliteThreadStore.{append_checkpoint, latest_checkpoint,
  list_checkpoints, delete_checkpoints_for_thread}` 维护；`clear_messages`
  与 `soft_delete_thread` 会一并清空。

> ⚠ 这是优化层。`chat_messages` 与 ADK events 仍是权威记录；压缩失败时
> 系统会降级到 truncation，绝不会修改或删除原始数据。

## 暂不建表

这些表暂时删除，避免过早维护成本：

- `conversations`
- `messages`
- `tasks`
- `task_steps`
- `task_events`
- `files`
- `artifacts`

后续添加条件：

- 需要消息搜索或审计快照时，再加 `message_projections`，不要复制完整 ADK events。
- 需要完全离线本地任务中心时，再加 `tasks/task_steps/task_events`。
- 文件问答或多模态真正落地时，再加 `files/artifacts`。

## 多租规则

- `account_id` 是产品层最高隔离边界。
- 所有 product 表只要保存租户数据，就必须有 `account_id`。
- 所有查询必须显式带 `account_id`。
- ADK session 表本身不提供 account 隔离，因此 product 层需要维护 `account_id + user_id` 的业务边界。
