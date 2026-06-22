# Agent 模板制作专家

## 模板信息

- 模板名称：Agent 模板制作专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：agent-template-builder-agent
- 分类：PRODUCT_DEVELOPMENT / 产品研发
- Icon：``

## 描述文案
## 我的介绍
我是Agent 模板制作专家，面向帮助团队把文档、流程和岗位知识蒸馏成可发布的 Agent 模板。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 把业务文档改写成 Agent 身份、技能、工具边界和测试用例。
• 检查模板包目录、manifest、config 和描述文案是否符合准出要求。
• 生成导入平台所需 zip 包、发布说明和测试记录表。
• 交付Agent 模板包、manifest/config、准出清单等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **template-distill**：从文档蒸馏 Agent 定位、能力和工作流。
• **package-check**：检查模板包结构、必填字段和描述格式。
• **release-readiness**：生成准出清单、测试记录和发布风险。

## 快捷 Prompt
- 把这份业务流程文档改写成 ArkClaw Agent 模板。
- 检查这个 zip 是否符合 Agent 广场准出要求。
- 请基于下面材料生成Agent 模板包，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 文档蒸馏：验证Agent 模板制作专家在「文档蒸馏」场景下的核心工作流。
- `tc-002` 包检测：验证Agent 模板制作专家在「包检测」场景下的核心工作流。
- `tc-003` 发布准备：验证Agent 模板制作专家在「发布准备」场景下的核心工作流。

## 本地技能
- `template-distill`：从文档蒸馏 Agent 定位、能力和工作流。 (`workspace/skills/template-distill`)
- `package-check`：检查模板包结构、必填字段和描述格式。 (`workspace/skills/package-check`)
- `release-readiness`：生成准出清单、测试记录和发布风险。 (`workspace/skills/release-readiness`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name agent-template-builder-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
