# Supervisor Storage

这个目录管理 ArkClaw lite supervisor 的最小产品层数据库资产。它不是 ADK / veADK session store。

ADK / veADK session 数据由 `ShortTermMemory` 及 Google ADK `DatabaseSessionService` 管理。ADK 会维护 `sessions`、`events`、`app_states`、`user_states`。本目录默认不创建这些表，只保留一份参考 SQL。

## 状态

- Done: `schema.sql` 是本地 SQLite 初始化入口。
- Done: `migrations/0001_arkclaw_lite_minimal_product_schema.sql` 记录初始产品 schema。
- Done: `migrations/0002_console_chat_threads.sql` 引入 Console 聊天产品表 `chat_projects / chat_threads / chat_messages / chat_shares`（`chat_threads.session_id` 让每个线程独立 session）。
- Done: `migrations/0003_session_context_checkpoints.sql` 引入 SessionContextManager 派生压缩存储 `session_context_checkpoints`；scope 索引 `(account_id, user_id, session_id, thread_id, created_at)`。
- Done: `adk_session_schema.sqlite.sql` 保存 Google ADK session SQLite 参考表结构。
- Done: `schema_migrations` 表记录已应用版本（当前到 3）。
- Done: 产品 schema 仍不重建 ADK runtime 表；ADK events 与 chat_messages 都是 authoritative，compaction 是 additive 优化层。
- Todo: 增加 PostgreSQL 方言 schema 或迁移工具适配。
- Todo: 为读模型补充按 `account_id` 的 repository 查询方法，避免业务代码直接拼 SQL。

## 文件

- `schema.sql`：当前完整 schema snapshot，本地建库 / drift 检查使用。
- `migrations/0001_arkclaw_lite_minimal_product_schema.sql`：初始产品 schema migration。
- `migrations/0002_console_chat_threads.sql`：Console 聊天产品表（threads / messages / projects / shares）。
- `migrations/0003_session_context_checkpoints.sql`：SessionContextManager 派生压缩 checkpoint 表。
- `adk_session_schema.sqlite.sql`：Google ADK `DatabaseSessionService` 的 SQLite 参考 schema。
- `sqlite_store.py`：本地 SQLite store，封装初始化和少量产品层写入方法；`apply_migrations()` 按版本顺序执行 `migrations/*.sql`。

## 表必要性

详见 `../docs/database-design-review.md`。核心原则：

- ADK SessionService 是 runtime transcript/state 的权威来源。
- 产品 schema 保留 `tenants/users/capabilities/tenant_capabilities/intent_events`；测试控制台需要的聊天历史在 `chat_*` 表，是 product-level 数据。
- 任务缓存、文件、产物等仍按 "真实功能需要时再加" 原则保留为 Todo。
- `session_context_checkpoints` 是派生压缩层，不能替代或修改 `chat_messages` / ADK events。

## 多租要求

- `account_id` 是租户隔离边界。
- 所有租户数据表必须有 `account_id`。
- 查询必须显式带 `account_id`，不能只按 `user_id`、`session_id` 或 `task_id` 查。

## 初始化

```bash
cd /Users/liyi/dev/arkclaw/arkclaw-ee-gallery/agents/supervisor
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db
```

如果只是想本地查看 ADK session 表：

```bash
python3 scripts/init_local_db.py --db /tmp/supervisor-dev.db --include-adk-session-schema
```
