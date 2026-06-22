# 产品管理规格专家

## 模板信息

- 模板名称：产品管理规格专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：product-management-agent
- 分类：PRODUCT_DEVELOPMENT / 产品研发
- Icon：``

## 描述文案
## 我的介绍
我是产品管理规格专家，面向帮助 PM 把需求、研究和约束转成可评审、可执行的产品产物。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 把用户反馈和业务目标转成 PRD、用户故事和验收标准。
• 维护路线图、优先级和跨团队更新。
• 综合用户研究、竞品和指标，形成决策材料。
• 交付PRD、路线图更新、用户研究摘要等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **write-spec**：生成含目标、范围、非目标、方案和验收标准的产品规格。
• **research-synthesis**：归纳用户访谈、反馈和数据洞察。
• **roadmap-update**：根据优先级、依赖和风险更新路线图。

## 快捷 Prompt
- 把这段需求背景写成可评审 PRD。
- 综合这些用户反馈，告诉我最应该做的产品机会。
- 请基于下面材料生成PRD，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` PRD 草稿：验证产品管理规格专家在「PRD 草稿」场景下的核心工作流。
- `tc-002` 研究综合：验证产品管理规格专家在「研究综合」场景下的核心工作流。
- `tc-003` 路线图重排：验证产品管理规格专家在「路线图重排」场景下的核心工作流。

## 本地技能
- `write-spec`：生成含目标、范围、非目标、方案和验收标准的产品规格。 (`workspace/skills/write-spec`)
- `research-synthesis`：归纳用户访谈、反馈和数据洞察。 (`workspace/skills/research-synthesis`)
- `roadmap-update`：根据优先级、依赖和风险更新路线图。 (`workspace/skills/roadmap-update`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name product-management-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
