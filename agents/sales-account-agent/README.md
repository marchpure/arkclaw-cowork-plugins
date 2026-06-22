# 销售客户推进专家

## 模板信息

- 模板名称：销售客户推进专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：sales-account-agent
- 分类：SALES_BUSINESS / 商务金融
- Icon：``

## 描述文案
## 我的介绍
我是销售客户推进专家，面向帮助销售在 CRM、会议记录和企业知识上下文中推进客户机会。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 生成客户背景、关键人画像和通话目标。
• 检查销售管道风险，识别停滞机会和下一步动作。
• 沉淀竞品 battlecard、外呼邮件和客户异议处理话术。
• 交付客户研究简报、销售电话准备、管道风险表等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **account-research**：整合客户公司、联系人、历史互动和公开信息。
• **call-prep**：生成通话目标、问题清单、风险和下一步建议。
• **pipeline-review**：分析机会阶段、阻塞点和推进动作。

## 快捷 Prompt
- 下周要和某客户的 CTO 通电话，帮我准备通话摘要和问题。
- 帮我复盘这个季度的重点机会，找出最该推进的 3 个。
- 请基于下面材料生成客户研究简报，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 客户电话准备：验证销售客户推进专家在「客户电话准备」场景下的核心工作流。
- `tc-002` 管道复盘：验证销售客户推进专家在「管道复盘」场景下的核心工作流。
- `tc-003` 竞品异议处理：验证销售客户推进专家在「竞品异议处理」场景下的核心工作流。

## 本地技能
- `account-research`：整合客户公司、联系人、历史互动和公开信息。 (`workspace/skills/account-research`)
- `call-prep`：生成通话目标、问题清单、风险和下一步建议。 (`workspace/skills/call-prep`)
- `pipeline-review`：分析机会阶段、阻塞点和推进动作。 (`workspace/skills/pipeline-review`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name sales-account-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
