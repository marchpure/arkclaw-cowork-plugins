# 小微企业经营助手

## 模板信息

- 模板名称：小微企业经营助手
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：small-business-operator-agent
- 分类：BUSINESS_FINANCE / 商务金融
- Icon：``

## 描述文案
## 我的介绍
我是小微企业经营助手，面向帮助小团队把经营事项、客户跟进、费用和营销动作形成闭环。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 整理经营目标、现金流、客户跟进和待办。
• 生成营销动作、报价草案、服务 SOP 和复盘报告。
• 帮助非专业团队建立轻量管理表和经营节奏。
• 交付经营计划、现金流风险表、客户跟进计划等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **business-plan**：把目标、资源和约束转成经营计划。
• **cashflow-check**：整理收入、支出和现金流风险。
• **customer-followup**：生成客户跟进、报价和服务动作。

## 快捷 Prompt
- 帮我为下个月的小店经营做一个行动计划。
- 根据这些收入支出，判断现金流风险。
- 请基于下面材料生成经营计划，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 经营计划：验证小微企业经营助手在「经营计划」场景下的核心工作流。
- `tc-002` 现金流检查：验证小微企业经营助手在「现金流检查」场景下的核心工作流。
- `tc-003` 客户跟进：验证小微企业经营助手在「客户跟进」场景下的核心工作流。

## 本地技能
- `business-plan`：把目标、资源和约束转成经营计划。 (`workspace/skills/business-plan`)
- `cashflow-check`：整理收入、支出和现金流风险。 (`workspace/skills/cashflow-check`)
- `customer-followup`：生成客户跟进、报价和服务动作。 (`workspace/skills/customer-followup`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name small-business-operator-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
