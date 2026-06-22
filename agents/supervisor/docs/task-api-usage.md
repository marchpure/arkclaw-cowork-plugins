# Task API Usage

这份文档说明产品层统一入口和三类底层调用方式：

1. 产品统一入口：走 `/submit`，由服务端先做租户感知 Intent routing，返回 `mode` 和下一步动作。
2. 同步大模型对话：走 ADK `/run`，适合一次性问答、调试和不需要流式渲染的场景。
3. SSE 流式大模型对话：走 ADK `/run_sse`，适合 ChatGPT 式聊天窗口逐字/逐事件渲染。
4. 异步后台任务：走 `/create_task`、`/tasks/{task_id}/status`、`/run_task`，适合长任务、A2A/MCP/AI Search 编排和持续跟进。

## 1. 产品统一入口 `/submit`

前端聊天窗口优先调用 `/submit`。它不会盲目执行模型，而是先走 `TenantIntentRouter` + `IntentGrounder`：

- 可直接回答：默认返回 `mode=sse`，并给出应该转发到 `/run_sse` 的 `adk_request`。
- 简单服务端调用：传 `preferredMode=sync` 时，直接回答类请求返回 `mode=sync` 和 `/run` 请求体。
- 需要外部能力或长任务：返回 `mode=task`，并立即生成 `task_id`，后台进入规划。
- 需要澄清：返回 `mode=clarify`。
- 高风险操作：返回 `mode=confirm`。
- 当前租户未启用能力：返回 `mode=unsupported`。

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

直接回答类返回示例：

```json
{
  "Result": {
    "mode": "sse",
    "account_id": "local-account",
    "user_id": "local-user",
    "session_id": "chat-session-001",
    "adk_endpoint": "/run_sse",
    "adk_request": {}
  }
}
```

后台任务类返回示例：

```json
{
  "Result": {
    "mode": "task",
    "account_id": "local-account",
    "user_id": "local-user",
    "session_id": "chat-session-001",
    "task_id": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "status_url": "/tasks/task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx/status?accountId=local-account&userId=local-user"
  }
}
```

长程任务可以在 `/submit` 时直接注册通知：

```bash
curl -X POST http://127.0.0.1:8000/submit \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "chat-session-001",
    "preferredMode": "task",
    "prompt": "帮我完成一份竞品调研，完成后通知我",
    "notification": {
      "callbackUrl": "https://hooks.example.com/arkclaw/task",
      "callbackHeaders": {
        "x-hook-token": "replace-with-your-token"
      },
      "notifyOn": ["planned", "completed", "failed"],
      "reminderSeconds": 300,
      "reminderMessage": "任务已经运行超过 5 分钟，请查看进度。"
    }
  }'
```

`/submit` 是产品层推荐入口。下面的 `/run`、`/run_sse`、`/create_task` 仍然保留，方便前端按返回的 `mode` 精确调用，也方便调试。

## 2. 创建 ADK Session

同步 `/run` 和 SSE `/run_sse` 都依赖 ADK session。先创建 session：

```bash
curl -X POST http://127.0.0.1:8000/apps/superagent/users/local-user/sessions/chat-session-001 \
  -H 'Content-Type: application/json' \
  -d '{
    "state": {
      "account_id": "local-account"
    }
  }'
```

`sessionId` 是对话窗口的连续上下文标识。前端打开一个新聊天窗口时创建一个新 session；同一个窗口后续消息复用同一个 `sessionId`。

## 3. 同步大模型调用 `/run`

同步调用适合测试、一次性问答和不需要流式输出的后台服务调用。请求会等模型完成后一次性返回 ADK event 列表。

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

关键字段：

- `appName`：固定用 `superagent`。
- `userId`：当前用户标识。
- `sessionId`：ADK session 标识，也是对话上下文标识。
- `stateDelta.account_id`：当前租户标识，本地默认是 `local-account`。
- `newMessage.parts[].text`：用户输入。

同步模式没有后台 `task_id`。如果要追踪历史，使用 `sessionId` 读取 ADK session events。

## 4. SSE 流式大模型调用 `/run_sse`

SSE 调用适合 ChatGPT 式聊天窗口。客户端需要用 `curl -N` 或浏览器 `EventSource`/fetch stream 保持连接，服务端会按 ADK event 流式返回。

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

前端处理建议：

- 每收到一个 SSE event，就追加到当前 assistant 消息或内部事件列表。
- 以 `sessionId` 作为聊天窗口主标识。
- 如果 IntentAgent 判断要进入后台任务，模型回复里应明确返回任务已提交的信息；真正可轮询的后台任务标识来自 `/create_task` 返回的 `task_id`。

## 5. 异步提交后台任务 `/create_task`

后台任务适合需要拆计划、调用 A2A 子智能体、执行 MCP/AI Search adapter、最终汇总的场景。`/create_task` 是异步提交：接口返回只代表任务已提交，规划会在后台执行。

```bash
curl -X POST http://127.0.0.1:8000/create_task \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "task-session-001",
    "taskName": "企业AI工作台竞品分析",
    "prompt": "请拆解一个企业 AI 工作台的产品方案：包括 Chat、AI Search、Agent Gallery、企业知识搜索、文件问答、多模态和个人任务，并给出执行计划。"
  }'
```

如果请求里不传 `taskId`，服务会生成一个唯一 ID，返回格式：

```json
{
  "Result": {
    "task_id": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "session_id": "task-session-001"
  }
}
```

这个 `task_id` 就是后续查询、执行、日志关联和前端轮询的主标识。前端建议保存：

- `accountId`
- `userId`
- `sessionId`
- `task_id`

## 6. 查询异步任务状态 `/tasks/{task_id}/status`

轮询任务状态：

```bash
curl 'http://127.0.0.1:8000/tasks/task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx/status?accountId=local-account&userId=local-user'
```

返回示例：

```json
{
  "Result": {
    "task_id": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "account_id": "local-account",
    "user_id": "local-user",
    "session_id": "task-session-001",
    "local_status": "planned",
    "task_server_status": "running",
    "webhook_status": "completed",
    "updated_at": 1779580000.0,
    "task": {},
    "task_server_error": null,
    "local_error": null
  }
}
```

字段说明：

- `local_status`：Driver 本地轻量状态，覆盖 `submitted`、`planning`、`planned`、`running`、`completed`、`failed`。
- `task_server_status`：AppCenter TaskServer 返回的持久化状态，真实云侧任务以它为准。
- `webhook_status`：A2A webhook 终态，例如 `completed`、`failed`、`canceled`。
- `task`：TaskServer 原始任务载荷，可能包含 `Plan`、`RuntimeUpdates`、`Metadata` 等字段。
- `task_server_error`：本地未配置 AppCenter 或云侧不可达时，这里会返回错误文本，但不会影响读取本地状态。
- `local_error`：本地后台规划或执行失败时的错误摘要。

## 7. 执行已规划任务 `/run_task`

当 `/create_task` 已经生成 plan 后，调用：

```bash
curl -X POST http://127.0.0.1:8000/run_task \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "task-session-001",
    "taskId": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
  }'
```

返回：

```json
{
  "Result": {
    "task_id": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
  }
}
```

然后继续轮询 `/tasks/{task_id}/status`。

## 8. 后置注册任务通知 `/tasks/{task_id}/notification`

如果任务已经创建，也可以后置注册通知：

```bash
curl -X POST http://127.0.0.1:8000/tasks/task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx/notification \
  -H 'Content-Type: application/json' \
  -d '{
    "accountId": "local-account",
    "userId": "local-user",
    "sessionId": "task-session-001",
    "callbackUrl": "https://hooks.example.com/arkclaw/task",
    "callbackHeaders": {
      "x-hook-token": "replace-with-your-token"
    },
    "notifyOn": ["terminal"],
    "reminderSeconds": 600
  }'
```

通知 payload 示例：

```json
{
  "event": "task.status_changed",
  "accountId": "local-account",
  "userId": "local-user",
  "sessionId": "task-session-001",
  "taskId": "task-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "status": "completed",
  "updatedAt": 1779580000.0,
  "message": ""
}
```

提醒 payload 的 `event` 是 `task.reminder`。当前通知注册保存在进程内，服务重启后不会恢复；生产化需要持久化到 TaskServer 或 product DB。

安全要求：

- `callbackUrl` 必须是绝对 `http(s)` URL。
- 生产建议设置 `SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS`，只允许企业通知网关域名。
- `callbackHeaders` 可以放通知侧 token，但日志不会打印 header 明文。

## 9. 四种入口怎么选

| 模式 | API | 返回标识 | 适合场景 |
|---|---|---|---|
| 产品统一入口 | `/submit` | `mode` + `sessionId` / `task_id` | 前端聊天窗口、企业入口统一路由 |
| 同步对话 | `/run` | `sessionId` | 调试、简单问答、服务端一次性调用 |
| SSE 对话 | `/run_sse` | `sessionId` | ChatGPT 式聊天窗口、边生成边展示 |
| 异步任务 | `/create_task` + `/tasks/{task_id}/status` + `/run_task` | `task_id` + `sessionId` | 长任务、工具编排、A2A/MCP/AI Search、持续跟进状态 |

## 10. 前端推荐流程

1. 用户在 Chat 窗口输入复杂请求。
2. 前端先调用 `/submit`。
3. 如果返回 `mode=sse`：按 `adk_endpoint=/run_sse` 和 `adk_request` 开始流式渲染。
4. 如果返回 `mode=sync`：按 `adk_endpoint=/run` 做一次性调用。
5. 如果返回 `mode=task`：保存返回的 `task_id`，每 2 到 5 秒轮询 `status_url`。
6. 如果返回 `mode=clarify` / `confirm` / `unsupported`：直接展示 `guidance` 或 `blocked_reasons`，不要提交后台任务。
7. 状态进入 `completed` / `failed` / `canceled` 后停止轮询。
8. 如果任务需要实际执行 plan，再调用 `/run_task` 并继续轮询。

## 10.1 Console `/api/submit` 与多轮上下文

Console SPA 不走 driver 的 `/submit`；它有独立入口 `POST /api/submit`，由
`SessionContextManager` 处理多轮上下文：

- 请求体：`{ "prompt": "...", "thread_id": "..." }`
- 请求头：`X-Acct-Id` / `X-User-Id` / `X-Session-Id`（必须匹配 thread 的
  `session_id`，否则 409）。
- 响应附加 `context = {compacted, checkpoint_id, source_message_count,
  approx_input_tokens, policy_version, session_id}`，非敏感元信息；当前
  `policy_version` 为 `"v2"`（token-based + OR-trigger）。
- 仅 Console 链路应用 `SessionContextManager`；driver `/submit` / `/run` /
  `/run_sse` 暂不复用同一策略，已记为 implementation-status 中的 Todo。

```bash
curl -X POST http://127.0.0.1:8765/api/submit \
  -H 'X-Acct-Id: acct-demo' -H 'X-User-Id: alice' \
  -H 'X-Session-Id: <thread.session_id>' \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"再展开下", "thread_id":"<tid>"}'
```

主动压缩：

```bash
curl -X POST http://127.0.0.1:8765/api/threads/<tid>/compact \
  -H 'X-Acct-Id: acct-demo' -H 'X-User-Id: alice' \
  -H 'X-Session-Id: <thread.session_id>'
```

- 没有可压缩历史时返回 `200 + compacted=false`，不是错误。
- 默认依赖 `MODEL_AGENT_API_KEY`：配好真实 key 时走 `LLMSummarizer`，返回
  `compacted=true` 与结构化字段；缺 key / 占位 key 自动回落 `NoopSummarizer`
  （行为诚实）。亦可设 `SUPERVISOR_CONTEXT_SUMMARIZER=noop` 强制关闭。
- 跨账号 / 跨用户 / 跨 session 一律 403 或 409。

接入真实 LLM 时 `/api/submit` 的成功响应形如：

```json
{
  "ok": true, "compacted": true,
  "context": {
    "session_id": "S", "thread_id": "T",
    "checkpoint_id": "ckpt-xxxx", "up_to_message_id": "msg-yyyy",
    "approx_tokens": 1800, "policy_version": "v2",
    "covered_facts": 4, "covered_citations": 3, "covered_open_tasks": 1
  }
}
```

## 11. 多租户要求

所有后台任务状态查询必须带 `accountId` 和 `userId`。服务端本地状态缓存按：

```text
accountId:userId:taskId
```

隔离。TaskServer 查询也会携带 `AccountID`、`UserId`、`TaskId`，避免跨租户读取任务。
