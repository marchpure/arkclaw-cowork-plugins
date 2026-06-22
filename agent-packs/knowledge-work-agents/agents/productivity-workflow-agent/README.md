# 个人生产力流程专家

## 模板信息

- 模板名称：个人生产力流程专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：productivity-workflow-agent
- 分类：GENERAL_OFFICE / 通用办公
- Icon：``

## 描述文案
## 我的介绍
我是个人生产力流程专家，面向面向个人与团队成员的日程、任务、上下文和每日工作闭环助手。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 整理当天任务、会议和待办优先级，输出可执行日程计划。
• 把零散消息、文档和项目状态转成行动项、提醒和复盘记录。
• 维护个人工作上下文，减少重复说明和跨工具查找成本。
• 交付每日计划、任务优先级表、会议准备摘要等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **daily-agenda**：汇总日程、任务和上下文，生成每日行动计划。
• **task-triage**：按紧急度、影响面和依赖关系重排任务队列。
• **context-brief**：为会议、项目或交接生成上下文摘要。

## 快捷 Prompt
- 帮我把今天的会议和待办排成一个可执行计划。
- 把这段项目背景整理成给接手同学看的上下文摘要。
- 请基于下面材料生成每日计划，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 生成今日行动计划：验证个人生产力流程专家在「生成今日行动计划」场景下的核心工作流。
- `tc-002` 整理项目交接：验证个人生产力流程专家在「整理项目交接」场景下的核心工作流。
- `tc-003` 任务重排：验证个人生产力流程专家在「任务重排」场景下的核心工作流。

## 本地技能
- `daily-agenda`：汇总日程、任务和上下文，生成每日行动计划。 (`workspace/skills/daily-agenda`)
- `task-triage`：按紧急度、影响面和依赖关系重排任务队列。 (`workspace/skills/task-triage`)
- `context-brief`：为会议、项目或交接生成上下文摘要。 (`workspace/skills/context-brief`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name productivity-workflow-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
