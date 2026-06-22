# Database Design Review

## 决策

先以 Google ADK 的 session 表为准，不再维护自己的 conversation/message/task 投影表。

当前保留最小 product schema：

| 表 | 状态 | 原因 |
| --- | --- | --- |
| `tenants` | Done | 保存 `account_id`，补足 ADK session 没有租户维度的问题。 |
| `users` | Done | 保存 `(account_id, user_id)`，支持同 user 多租户隔离。 |
| `capabilities` | Done | 能力注册不属于 ADK session。 |
| `tenant_capabilities` | Done | 租户能力 allowlist 不属于 ADK session。 |
| `intent_events` | Done | Intent 路由审计和 grounding 是业务审计，不是普通对话事件。 |

当前删除/暂缓：

| 表 | 状态 | 何时再加 |
| --- | --- | --- |
| `conversations` | Removed | 需要 Chat UI 会话列表、归档、置顶、标题搜索时，加 `chat_threads`。 |
| `messages` | Removed | 需要消息搜索或审计快照时，加 `message_projections`，只存摘要，不复制 ADK event。 |
| `tasks` | Removed | 需要完全离线本地任务中心时再加。生产优先用 AppCenter TaskServer。 |
| `task_steps` | Removed | 需要本地任务 DAG 缓存/调试 UI 时再加。 |
| `task_events` | Removed | 需要本地任务 timeline 时再加。 |
| `files` | Removed | 文件问答真正实现上传/解析/索引后再加。 |
| `artifacts` | Removed | 产物存储策略明确后再加。 |

## ADK Runtime 表

ADK `DatabaseSessionService` 管理：

- `sessions`
- `events`
- `app_states`
- `user_states`

本仓库提供参考 SQL：

```text
storage/adk_session_schema.sqlite.sql
```

这份 SQL 不作为 product migration。正常运行时让 ADK 自己创建表。

## 原则

- 不复制 ADK event 全量内容。
- 不提前建未来也许需要的 UI 投影表。
- 只保存 ADK 不负责的产品概念：租户、租户用户、能力开关、Intent 审计。
- 每次新表必须先说明产品功能、权威来源、生命周期和多租隔离字段。

