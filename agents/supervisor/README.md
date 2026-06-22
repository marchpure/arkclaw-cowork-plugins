# Supervisor / SuperAgent

`agents/supervisor` 是 arkclaw 企业版的多智能体编排服务。代码目录名为 `supervisor`，运行时 ADK app 名称和 TaskServer `PlanType` 使用 `superagent`。

服务的核心职责是：

- 通过 Intent Agent 判断用户请求是否需要进入规划模式。
- 通过 Planning Agent 将用户目标拆成结构化 DAG 子任务。
- 通过 Executor 按依赖关系调用 A2A 子智能体执行。
- 当 Planning Agent 规划出 `summary_agent` 特殊节点时，通过 Summary Agent 汇总子任务结果，并生成面向用户最初问题的最终答案。
- 将任务、规划结果、子任务运行态、汇总结果和 artifact 同步到 AppCenter TaskServer。
- 通过 ResourceService 动态发现可用子智能体元数据。

## 设计原则补充

### 1. SuperAgent 内置 Session / Memory / Knowledge

SuperAgent 默认装配共享能力底座：

- Session 管理：基于 veADK `ShortTermMemory` 管理多会话上下文、状态持久化和上下文传递。
- Memory 能力：基于 veADK `LongTermMemory` 接入长期记忆，承载跨会话用户事实、偏好和执行经验。
- Knowledge 基座：基于 veADK `KnowledgeBase` 接入企业知识库检索。

`IntentAgent`、`PlanAgent` 和 ADK WebServer 共享同一套 Session / Memory / Knowledge 配置。

### 2. SuperAgent 永久禁用系统级直接操作

SuperAgent 本体禁止直接访问本地文件系统、执行 Bash/Shell 命令或直接管控底层系统资源。这类动作必须通过 Skills Sandbox 执行，SuperAgent 只负责决策、规划、路由和结果整合。

当前代码层保护：

- `capabilities.py` 默认只暴露 `web_search` 和 `execute_skills`，不暴露当前 runtime 的 `run_code`。
- `SUPERVISOR_SKILLS_MODE` 默认是 `skills_sandbox`，系统级动作应通过 `sandbox_delegate` skill 进入受控远程 sandbox。
- `PlanAgent` / `IntentAgent` 的系统约束要求文件、Shell、代码、进程、端口、Docker/K8s 等越界风险任务只能走 sandbox 或远程受控能力。
- `Executor` 在 A2A 和非 A2A adapter 执行前都会通过 `ToolPermissionMatrix` 拦截直接文件系统、直接 Shell 和系统资源操作。

只有显式设置 `SUPERVISOR_ENABLE_LOCAL_RUN_CODE=true` 时才会把 `run_code` 加回 builtin tools；生产环境禁止打开。

### 3. 基于共享 iDriver 网盘的跨沙箱数据共享

本地 skills 通过远程 skills sandbox 执行，并要求将可复用的中间产物和最终产物落到共享 iDriver。仓库内置 `sandbox_delegate` skill，用于把文件、命令、脚本、文档处理等系统级动作委托给受控 sandbox。

## 架构总览

```text
External Client / ADK UI
        |
        v
DriverServer (FastAPI + ADK WebServer)
        |
        +-- ADK conversation -> IntentAgent
        |                         |
        |                         +-- direct answer
        |                         |
        |                         +-- submit_plan_task tool
        |                                  |
        |                                  v
        |                              PlanAgent
        |
        +-- POST /create_task --------> PlanAgent
        |
        +-- POST /run_task -----------> Executor (LangGraph DAG)
        |                                  |
        |                                  v
        |                              SummaryAgent
        |
        +-- POST /callback/webhook <--- A2A sub-agent terminal callback

PlanAgent  <----> AppCenter TaskServer
Executor   <----> AppCenter TaskServer
Executor   -----> SummaryAgent
Driver     <----> ResourceService
Executor   <----> A2A sub-agents
```

## 核心模块

| 模块 | 文件 | 作用 |
| --- | --- | --- |
| Driver | `driver/driver.py` | FastAPI 入口、ADK WebServer 装配、REST API、Webhook 接收、子智能体发现 |
| Intent | `intent/intent.py` | 判断是否直接回答或进入 Plan 模式；支持 `submit_plan_task` tool 和 `<<启用Plan模式>>` 回调触发 |
| Planner | `planner/planner.py` | 使用 VeADK Runner 生成 `PlanningResult`，并同步规划到 TaskServer |
| Executor | `executor/executor.py` | 解析规划、校验 DAG、构建 LangGraph、调用 A2A 子智能体并更新运行态 |
| Summary | `summary/summary.py` | 执行 planner 规划出的 `summary_agent` 特殊节点，结合用户最初问题和依赖子任务结果生成最终答案 |
| Memory | `memory/` | 提供本地 `ShortTermMemory` 包装器；默认透传 VeADK backend，`api` backend 通过 HTTP 管理 ADK session |
| Mock Session Server | `mock/session_server.py` | API backend 的 mock server，直连 PostgreSQL session 数据库 |
| AppCenter Client | `client/app_center_client.py` | 调用 AppCenter `CreateTask`、`UpdateTask`、`GetTask` |
| Resource Client | `client/resource_client.py` | 调用 ResourceService `GetResource` 获取子智能体 AgentCard、URL、鉴权配置 |

## 启动逻辑

入口是 `driver/driver.py`：

1. `DriverServer.__init__` 读取 `SUPERVISOR_RESOURCE_IDS`，缺省使用代码内置的 resource id 列表。
2. `_fetch_sub_agents` 逐个调用 `get_resource_by_id`，校验并解析 ResourceService 返回的数据。
3. 每个资源会被转换成 `SubAgentEndpoint`：
   - `agent_name`: Resource `Name`
   - `description`: Resource `Description`
   - `base_url`: Resource `Data.url`
   - `agent_card_id`: resource id
   - `agent_card`: `AgentCardStr` 反序列化结果
   - `auth_config`: Resource `AuthConfig`
   - `source`: `A2aConfig.Source`
4. 创建共享的 `SupervisorCapabilities`，装配 Session / Memory / Knowledge / skills。
5. 创建共享的 `PlanAgent`。
6. 创建 `IntentAgent`，并复用同一个 `PlanAgent` 和 capabilities。
7. 通过 `AdkWebServer` 暴露 ADK 对话服务，并在同一个 FastAPI app 上注册业务 REST API。
8. 校验 `ACTUAL_URL` 和 `ACTUAL_URL_API_KEY`，用于生成 A2A webhook 地址和注册 token。

直接运行：

```bash
cd agents/supervisor
python3 driver/driver.py
```

默认监听 `0.0.0.0:8000`。

## ShortTermMemory API Backend

默认配置不变，`PlanAgent`、`IntentAgent`、`SummaryAgent` 仍使用 PostgreSQL：

```bash
SUPERVISOR_SHORT_TERM_MEMORY_BACKEND=postgresql
```

切换到 API session server：

```bash
SUPERVISOR_SHORT_TERM_MEMORY_BACKEND=api
SUPERVISOR_SESSION_SERVER_URL=http://127.0.0.1:18080
SUPERVISOR_SESSION_SERVER_API_KEY=optional-token
```

本地启动 mock session server：

```bash
cd agents/supervisor
SESSION_SERVER_POSTGRESQL_HOST=<host>
SESSION_SERVER_POSTGRESQL_PORT=5432
SESSION_SERVER_POSTGRESQL_USER=<user>
SESSION_SERVER_POSTGRESQL_PASSWORD=<password>
SESSION_SERVER_POSTGRESQL_DATABASE=<database>
SESSION_SERVER_PORT=18080 python3 mock/session_server.py
```

也可以用 `SESSION_SERVER_POSTGRESQL_DB_URL` 直接指定数据库连接串；未设置 `SESSION_SERVER_POSTGRESQL_*` 时会回退读取 VeADK 兼容的 `DATABASE_POSTGRESQL_*` 配置。

API backend 实现 ADK `BaseSessionService` 的 `create_session`、`get_session`、`list_sessions`、`delete_session`、`append_event`，因此可以直接传给 `Runner(session_service=...)`。Mock server 不依赖 VeADK PostgreSQL backend，也不依赖 ADK `DatabaseSessionService`；它会自行构造 PostgreSQL 连接串，并用 `asyncpg` 直接 SQL 查询和写入 ADK session 数据库；单测中会注入 `InMemorySessionService`，避免测试依赖真实数据库。

## 数据交互链路

### 1. ADK 对话链路：Intent 通过 Tool 启动规划

这条链路由 ADK WebServer 承载，适合用户在对话里直接向 SuperAgent 提需求。

```text
User message
  -> ADK WebServer
  -> IntentAgent
  -> LLM 判断是否需要 Plan 模式
       |
       +-- 不需要：直接回答用户
       |
       +-- 需要：调用 submit_plan_task tool
                  |
                  v
             submit_plan_task(tool_context)
                  |
                  +-- 生成 uuid task_id
                  +-- 从 tool_context.state 读取 accountId；为空时回退到 ACCOUNT_ID
                  +-- 从 tool_context 读取 user_id、session_id、原始 prompt
                  +-- ThreadPoolExecutor 后台提交 PlanAgent.exec_plan_task
                  +-- 立即返回 {"task_id": "<task_id>"}
```

`IntentAgent` 只负责路由判断和启动规划，不直接执行子任务。`submit_plan_task` 是异步 tool，提交后台规划任务后立即返回，不等待 Planning Agent 完成。

兼容链路：当 tool 不可用时，Intent 模型响应最后一个非空行可以输出 `<<启用Plan模式>>`，`after_model_callback` 会生成 `task_id`、后台提交 `PlanAgent.exec_plan_task`，并在 LLM response `customMetadata` 写入 `task_id`。

### 2. REST 创建规划链路：POST /create_task

这条链路绕过 Intent Agent，调用方明确要求创建规划任务。

```text
POST /create_task
  -> DriverServer.create_task
  -> FastAPI BackgroundTasks
  -> PlanAgent.exec_plan_task
  -> AppCenter CreateTask
  -> Planning Agent LLM 生成 PlanningResult
  -> 为 sub_task_id 和 deps 添加 "{task_id}_" 前缀
  -> AppCenter UpdateTask(plan_type="superagent", plan=<json>)
```

`PlanAgent` 使用长期后台 event loop 运行 `Runner.run`，避免每次规划创建和销毁事件循环。Planning Agent 的 LLM session 不复用用户对话 session，而是使用 `plan_s_{task_id}` 格式的新 session，例如 `plan_s_task-1`。规划失败时会调用 `UpdateTask(status="failed")` 标记任务失败。

规划输出模型：

```json
{
  "task_list": [
    {
      "sub_task_id": "1",
      "sub_task_name": "获取北京天气",
      "sub_agent": "weather_reporter",
      "task_prompt": "获取北京市当前天气，返回温度、湿度、天气状况和风速。",
      "deps": []
    },
    {
      "sub_task_id": "2",
      "sub_task_name": "生成穿衣建议",
      "sub_agent": "clothing_suggester",
      "task_prompt": "基于依赖步骤的天气结果生成穿衣建议。",
      "deps": ["1"]
    }
  ]
}
```

写入 TaskServer 前会变成：

```json
{
  "task_list": [
    {
      "sub_task_id": "<task_id>_1",
      "sub_task_name": "获取北京天气",
      "sub_agent": "weather_reporter",
      "task_prompt": "获取北京市当前天气，返回温度、湿度、天气状况和风速。",
      "deps": []
    },
    {
      "sub_task_id": "<task_id>_2",
      "sub_task_name": "生成穿衣建议",
      "sub_agent": "clothing_suggester",
      "task_prompt": "基于依赖步骤的天气结果生成穿衣建议。",
      "deps": ["<task_id>_1"]
    }
  ]
}
```

### 3. REST 执行链路：POST /run_task

```text
POST /run_task
  -> DriverServer.run_task
  -> 重新读取 SUPERVISOR_RESOURCE_IDS 并获取子智能体资源
  -> AppCenter GetTask(account_id, user_id, task_id)
  -> 读取 Result.Plan
  -> Executor.build_graph(account_id, user_id, planning_input)
       |
       +-- 解析 task_list
       +-- 校验 sub_agent 是否存在
       +-- 校验 step_id 唯一、deps 合法、无循环依赖
       +-- 构建 LangGraph StateGraph
  -> FastAPI BackgroundTasks 调用 Executor.execute(task_id)
  -> 每个 DAG 节点按 planner 结果执行
       |
       +-- 普通 sub_agent 节点调用对应 A2A sub-agent
       +-- summary_agent 节点调用本地 SummaryAgent
  -> AppCenter UpdateTask(runtime_updates=[...])
```

`ExecutorGraphState` 包含：

- `task_id`: 当前任务 id。
- `results`: 子任务结果缓存，按 `sub_task_id` 聚合。
- `node_status`: 子任务状态缓存。
- `summary`: 执行到 `summary_agent` 节点时生成的最终汇总答案。

对于有依赖的节点，Executor 会把上游结果拼成上下文：

```text
步骤 <dep_id> 的执行结果:
<dep_result>
```

然后追加到当前子任务 prompt 中发送给子智能体。

### 4. A2A 子智能体调用链路

Executor 调用 `_dispatch_to_sub_agent`：

1. 构造子任务消息：
   - 无依赖时只包含 `子任务`。
   - 有依赖时包含 `子任务` 和 `上下文`。
2. 根据 `SubAgentEndpoint.auth_config` 生成请求头：
   - 有 `ApikeyConfig` 时添加 `Authorization: Bearer <Apikey>`
   - 无认证配置时不添加 `Authorization`
   - `X-Target-Agent-Id: main`
   - `Target-Agent-Id: main`
   - `x-agent-name: main`
   - `agent-name: main`
3. 使用 `A2AClient.send_message` 创建远端 A2A task。
4. Claw 类型会额外调用 `/a2a/push/register` 注册 webhook。
5. 使用 `A2AClient.get_task` 每 5 秒轮询一次，最多 60 次。
6. `completed` 时提取文本结果、artifact id 和 artifacts。
7. 失败终态会抛出 `SubAgentTerminalError`。

当前代码中 `_dispatch_to_sub_agent` 会把 `source_type` 强制设为 `"Claw"`。即使 ResourceService 返回 `Standard`，执行时也会走 Claw 注册和轮询分支。

### 5. Webhook 回调链路

回调入口是：

```text
POST /callback/webhook?session_id=<session_id>
```

收到 A2A webhook 后：

1. 解析为 `A2AWebhookPayload`。
2. 只处理终态：
   - `completed`
   - `failed`
   - `canceled`
   - `rejected`
   - `input-required`
   - `auth-required`
   - `unknown`
3. 非终态直接返回 `{"status": "skipped"}`。
4. 终态结果写入 `webhook_results[task_id]`。
5. 如果 `webhook_events[task_id]` 存在，则触发对应 `asyncio.Event`。

当前执行路径仍以 poll 结果为主，webhook 主要作为终态事件接收和缓存。

## HTTP 接口

所有业务接口返回 200，并在响应体中使用 `Result` 或 `Error` 表达结果。FastAPI/Pydantic 校验错误也会被统一转换成 `{"Error": ...}`。

### GET /health

响应：

```json
{
  "status": "ok"
}
```

### POST /create_task

创建规划任务并后台生成 plan。

请求体支持 camelCase 字段：

```json
{
  "accountId": "account-1",
  "userId": "user-1",
  "sessionId": "session-1",
  "taskId": "task-1",
  "taskName": "查询天气并给出穿衣建议",
  "taskDesc": "可选描述",
  "prompt": "帮我查询北京天气，并给出穿衣建议。"
}
```

成功响应：

```json
{
  "Result": {
    "task_id": "task-1",
    "session_id": "session-1"
  }
}
```

失败响应：

```json
{
  "Error": {
    "Code": 400,
    "Message": "error message"
  }
}
```

### POST /run_task

读取已有 plan，构建 DAG 并后台执行。

请求体：

```json
{
  "accountId": "account-1",
  "userId": "user-1",
  "sessionId": "session-1",
  "taskId": "task-1"
}
```

成功响应：

```json
{
  "Result": {
    "task_id": "task-1"
  }
}
```

失败响应：

```json
{
  "Error": {
    "Code": 400,
    "Message": "error message"
  }
}
```

### POST /callback/webhook

A2A 子智能体终态回调。

请求体形状：

```json
{
  "kind": "task",
  "id": "a2a-task-id",
  "contextId": "optional-context-id",
  "status": {
    "state": "completed"
  },
  "history": [],
  "artifacts": []
}
```

成功响应：

```json
{
  "status": "success"
}
```

非终态响应：

```json
{
  "status": "skipped",
  "reason": "non-terminal state: working"
}
```

## AppCenter / ResourceService 交互

### ResourceService GetResource

`client/resource_client.py` 调用 `arkclaw` 服务的 `GetResource`：

```json
{
  "Id": "<resource_id>"
}
```

返回会被规整为：

```json
{
  "ok": true,
  "data": {
    "Name": "agent_name",
    "Description": "agent description",
    "AuthConfig": {},
    "Url": "https://example/a2a/jsonrpc",
    "AgentCardStr": "{...}",
    "Source": "Claw"
  },
  "error": null
}
```

### AppCenter CreateTask

`PlanAgent.exec_plan_task` 开始时调用：

```json
{
  "UserId": "user-1",
  "AccountID": "account-1",
  "SessionId": "session-1",
  "TaskId": "task-1",
  "TaskName": "task-1",
  "TaskDesc": "",
  "Prompt": "user prompt",
  "Model": "<MODEL_AGENT_NAME>",
  "Mode": "automatic"
}
```

### AppCenter UpdateTask: 写入规划

规划完成后调用：

```json
{
  "UserId": "user-1",
  "AccountID": "account-1",
  "SessionId": "session-1",
  "TaskId": "task-1",
  "PlanType": "superagent",
  "Plan": "{\"task_list\": [...]}"
}
```

### AppCenter GetTask

`/run_task` 调用：

```json
{
  "AccountID": "account-1",
  "UserId": "user-1",
  "TaskId": "task-1"
}
```

返回的 `Result.Plan` 会作为 Executor 的 `planning_input`。

### AppCenter UpdateTask: 写入运行态

每个子任务完成后，Executor 调用：

```json
{
  "UserId": "user-1",
  "AccountID": "account-1",
  "TaskId": "task-1",
  "RuntimeUpdates": [
    {
      "SubTaskId": "task-1_1",
      "A2aTaskId": "a2a-task-1",
      "State": "completed",
      "Final": true,
      "AgentCardId": "agent-card-id",
      "ArtifactEvent": {
        "ArtifactId": "artifact-1",
        "Artifact": "[]",
        "IsComplete": true
      }
    }
  ]
}
```

节点执行异常时，会写入：

```json
{
  "RuntimeUpdates": [
    {
      "SubTaskId": "task-1_1",
      "State": "failed"
    }
  ]
}
```

## 环境变量

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `ACTUAL_URL` | 是 | 无 | 服务外部可访问地址，用于生成 A2A webhook URL |
| `ACTUAL_URL_API_KEY` | 是 | 无 | 注册 webhook 时传给子智能体的 token |
| `SUPERVISOR_RESOURCE_IDS` | 否 | 代码内置 5 个 resource id | 子智能体 Resource ID，逗号分隔 |
| `SUPERVISOR_A2A_TIMEOUT` | 否 | `120` | A2A HTTP 客户端超时时间，单位秒 |
| `SUPERVISOR_APP_NAME` | 否 | `superagent` | Session / Memory / Knowledge 共用 app name |
| `SUPERVISOR_SESSION_BACKEND` | 否 | `postgresql` | 短期会话存储后端 |
| `SUPERVISOR_SESSION_BACKEND_CONFIG` | 否 | 无 | `ShortTermMemory` backend 配置，JSON object |
| `SUPERVISOR_SESSION_DB_KWARGS` | 否 | 无 | 会话数据库额外参数，JSON object |
| `SUPERVISOR_SESSION_DB_URL` | 否 | 无 | 显式指定会话 DB URL |
| `SUPERVISOR_SESSION_SQLITE_PATH` | 否 | `/tmp/superagent_session.db` | sqlite session backend 使用的本地路径 |
| `SUPERVISOR_ENABLE_MEMORY` | 否 | `true` | 是否启用长期记忆 |
| `SUPERVISOR_MEMORY_BACKEND` | 否 | `viking` | 长期记忆后端 |
| `SUPERVISOR_MEMORY_INDEX` | 否 | `superagent` | 长期记忆索引名 |
| `SUPERVISOR_MEMORY_BACKEND_CONFIG` | 否 | 无 | `LongTermMemory` backend 配置，JSON object |
| `SUPERVISOR_AUTO_SAVE_SESSION` | 否 | `true` | 是否自动将会话回流到长期记忆 |
| `SUPERVISOR_ENABLE_KNOWLEDGEBASE` | 否 | `true` | 是否启用知识库 |
| `SUPERVISOR_KNOWLEDGE_BACKEND` | 否 | `viking` | 知识库后端 |
| `SUPERVISOR_KNOWLEDGE_INDEX` | 否 | `superagent` | 知识库索引名 |
| `SUPERVISOR_KNOWLEDGE_BACKEND_CONFIG` | 否 | 无 | `KnowledgeBase` backend 配置，JSON object |
| `SUPERVISOR_KNOWLEDGE_ENABLE_PROFILE` | 否 | `false` | 是否启用 knowledge profile |
| `SUPERVISOR_KNOWLEDGE_QUERY_WITH_USER_PROFILE` | 否 | `false` | 检索知识库时是否结合用户画像 |
| `SUPERVISOR_SKILLS_MODE` | 否 | `skills_sandbox` | skills 执行模式，默认走远程 sandbox |
| `SUPERVISOR_SKILLS_DIRS` | 否 | `agents/supervisor/skills` | 额外本地 skills 目录，逗号分隔 |
| `SUPERVISOR_ENABLE_DYNAMIC_LOAD_SKILLS` | 否 | `false` | 是否启用动态技能装载 |
| `SUPERVISOR_ENABLE_SKILLS_CHECKLIST` | 否 | `false` | 是否启用 skills checklist |
| `VOLCENGINE_ACCESS_KEY` | 否 | 无 | 火山引擎 AK；缺省时尝试从 VE FaaS IAM 获取 |
| `VOLCENGINE_SECRET_KEY` | 否 | 无 | 火山引擎 SK；缺省时尝试从 VE FaaS IAM 获取 |
| `Region` | 否 | `cn-beijing` | 火山引擎区域 |
| `MODEL_AGENT_NAME` | 否 | `unknow` | 写入 TaskServer 的模型名称 |

## 部署与构建

Dockerfile 使用基础镜像：

```text
agentkit-cn-beijing.cr.volces.com/base/py-simple:python3.12-bookworm-slim_v1031_1
```

构建：

```bash
cd agents/supervisor
TARGET=linux ./build.sh
```

可选变量：

```bash
REGISTRY=agentkit-cn-beijing.cr.volces.com \
IMAGE_NAME=arkclaw/supervisor \
TAG=latest \
TARGET=linux \
./build.sh
```

镜像入口：

```text
python ./driver/driver.py
```

暴露端口：

```text
8000
```

## 依赖

核心依赖定义在 `requirements.txt`：

```text
langgraph==1.0.7
veadk-python==0.5.28
grandalf==0.8
asyncpg==0.31.0
```

代码还依赖 `veadk-python` 间接提供的 ADK、A2A、鉴权和 Volcengine 签名能力。

## 测试

在 `agents/supervisor` 目录运行：

```bash
python3 -m unittest discover -s tests
```

当前测试覆盖重点：

- Driver 请求模型字段解析。
- AppCenter 请求模型序列化。
- Capabilities 默认配置和环境变量覆盖。
- Intent Agent 的 `submit_plan_task` tool 提交后台规划并立即返回 `task_id`。
- Intent Agent 的 marker 回调触发规划和 `task_id` metadata。
- PlanAgent 后台 event loop 复用。
- Executor 写入运行态时携带 `user_id` 和 `account_id`，并支持 `summary_agent` 汇总节点。

## 目录结构

```text
agents/supervisor/
├── driver/
│   └── driver.py
├── intent/
│   └── intent.py
├── planner/
│   └── planner.py
├── executor/
│   └── executor.py
├── client/
│   ├── app_center_client.py
│   └── resource_client.py
├── capabilities.py
├── examples/
│   └── sub_agents.py
├── memory/
├── skills/
│   └── sandbox_delegate/
│       └── SKILL.md
├── summary/
│   └── summary.py
├── tests/
├── Dockerfile
├── build.sh
├── requirements.txt
└── README.md
```

## 当前实现注意点

- `DriverServer` 初始化时必须能读取 `ACTUAL_URL` 和 `ACTUAL_URL_API_KEY`，否则服务启动失败。
- `IntentAgent`、`PlanAgent` 和 ADK WebServer 共享一套 Session / Memory / Knowledge 配置。
- 默认 skills 模式是 `skills_sandbox`：SuperAgent 本体只加载本地 skills 元信息，实际系统操作在远程 sandbox 中完成；默认不暴露 `run_code`。
- `/run_task` 会在每次请求时重新拉取子智能体资源，规划阶段使用的是启动时拉取的子智能体列表。
- `Executor._dispatch_to_sub_agent` 当前强制 `source_type = "Claw"`，Standard 分支不会实际生效。
- Webhook 回调已经接收并缓存终态事件，但当前执行完成判断主要依赖 poll。
- `PlanAgent` 会将子任务 id 和依赖统一加上 `task_id` 前缀，Executor 看到的是全局唯一的 `sub_task_id`。
- Intent 自动规划链路优先使用 context state 中的 `accountId`；为空时回退到环境变量 `ACCOUNT_ID`。
- Planning Agent 的 Runner session 使用 `plan_s_{task_id}`，TaskServer 记录仍保留调用方传入的业务 `session_id`。
