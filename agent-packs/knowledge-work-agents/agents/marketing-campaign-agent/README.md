# 营销活动策划专家

## 模板信息

- 模板名称：营销活动策划专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：marketing-campaign-agent
- 分类：MARKETING / 市场营销
- Icon：``

## 描述文案
## 我的介绍
我是营销活动策划专家，面向帮助市场团队把目标、受众、渠道和素材转成可执行活动方案。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 生成营销活动 brief、内容日历和渠道打法。
• 检查输出是否符合品牌语气和目标受众。
• 汇总竞品、SEO、投放和转化表现，形成复盘建议。
• 交付活动 brief、内容日历、品牌文案等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **campaign-brief**：从目标、受众、渠道和预算生成活动 brief。
• **brand-voice**：按品牌语气改写标题、文案和邮件。
• **performance-readout**：汇总表现数据并给出下一轮优化建议。

## 快捷 Prompt
- 为新产品发布写一份营销活动 brief。
- 把这封邮件改成更符合我们品牌语气的版本。
- 请基于下面材料生成活动 brief，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 活动 brief：验证营销活动策划专家在「活动 brief」场景下的核心工作流。
- `tc-002` 品牌改写：验证营销活动策划专家在「品牌改写」场景下的核心工作流。
- `tc-003` 竞品简报：验证营销活动策划专家在「竞品简报」场景下的核心工作流。

## 本地技能
- `campaign-brief`：从目标、受众、渠道和预算生成活动 brief。 (`workspace/skills/campaign-brief`)
- `brand-voice`：按品牌语气改写标题、文案和邮件。 (`workspace/skills/brand-voice`)
- `performance-readout`：汇总表现数据并给出下一轮优化建议。 (`workspace/skills/performance-readout`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name marketing-campaign-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
