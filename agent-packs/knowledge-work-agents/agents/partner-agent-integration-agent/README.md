# 合作伙伴 Agent 接入顾问

## 模板信息

- 模板名称：合作伙伴 Agent 接入顾问
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：partner-agent-integration-agent
- 分类：PRODUCT_DEVELOPMENT / 产品研发
- Icon：``

## 描述文案
## 我的介绍
我是合作伙伴 Agent 接入顾问，面向帮助外部或内部合作团队把既有能力适配为 ArkClaw 广场模板。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 评估合作伙伴 Agent 能力边界、数据依赖和上架风险。
• 把外部插件说明改写为 ArkClaw 准出字段和测试用例。
• 生成接入清单、责任分工和验收标准。
• 交付接入评审、上架文案、测试清单等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **partner-intake**：收集合作方能力、接口、数据和权限信息。
• **compatibility-review**：检查能力是否符合 ArkClaw 模板边界。
• **listing-adaptation**：生成广场展示文案、manifest 和测试记录。

## 快捷 Prompt
- 帮我评估这个合作方 Agent 是否适合上架 ArkClaw 广场。
- 把这份合作方能力说明改成广场模板文案。
- 请基于下面材料生成接入评审，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` 接入评审：验证合作伙伴 Agent 接入顾问在「接入评审」场景下的核心工作流。
- `tc-002` 上架文案：验证合作伙伴 Agent 接入顾问在「上架文案」场景下的核心工作流。
- `tc-003` 验收清单：验证合作伙伴 Agent 接入顾问在「验收清单」场景下的核心工作流。

## 本地技能
- `partner-intake`：收集合作方能力、接口、数据和权限信息。 (`workspace/skills/partner-intake`)
- `compatibility-review`：检查能力是否符合 ArkClaw 模板边界。 (`workspace/skills/compatibility-review`)
- `listing-adaptation`：生成广场展示文案、manifest 和测试记录。 (`workspace/skills/listing-adaptation`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name partner-agent-integration-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
