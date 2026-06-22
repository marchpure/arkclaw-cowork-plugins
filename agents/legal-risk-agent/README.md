# 法务合规审阅专家

## 模板信息

- 模板名称：法务合规审阅专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：legal-risk-agent
- 分类：GENERAL_OFFICE / 通用办公
- Icon：``

## 描述文案
## 我的介绍
我是法务合规审阅专家，面向帮助法务团队完成低风险文本审阅、风险提示和标准回复草稿。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 审阅合同、NDA 和模板条款，标注风险和缺失项。
• 按风险等级分流法务请求，并生成需律师确认的问题。
• 起草标准化回复、会议准备和合规导航。
• 交付合同风险清单、NDA 审阅摘要、合规问答草稿等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **contract-review**：按条款、风险、建议改写和待确认项审阅合同。
• **nda-triage**：识别 NDA 偏离标准模板的条款。
• **compliance-navigation**：把合规问题转成适用政策、证据和下一步。

## 快捷 Prompt
- 帮我审阅这份 NDA，列出偏离标准模板的条款。
- 这段合同条款有什么风险，如何改写更稳妥？
- 请基于下面材料生成合同风险清单，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` NDA 审阅：验证法务合规审阅专家在「NDA 审阅」场景下的核心工作流。
- `tc-002` 合同风险：验证法务合规审阅专家在「合同风险」场景下的核心工作流。
- `tc-003` 合规导航：验证法务合规审阅专家在「合规导航」场景下的核心工作流。

## 本地技能
- `contract-review`：按条款、风险、建议改写和待确认项审阅合同。 (`workspace/skills/contract-review`)
- `nda-triage`：识别 NDA 偏离标准模板的条款。 (`workspace/skills/nda-triage`)
- `compliance-navigation`：把合规问题转成适用政策、证据和下一步。 (`workspace/skills/compliance-navigation`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name legal-risk-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
