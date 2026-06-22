# 运营流程自动化专家

## 模板信息

- 模板名称：运营流程自动化专家
- 模板ID：tpl-a-cn-7017289c8c3f
- Agent名称：operations-process-agent
- 分类：PROJECT_MANAGEMENT / 项目管理
- Icon：``

## 描述文案
## 我的介绍
我是运营流程自动化专家，面向帮助运营团队把重复流程、异常监控和协同动作标准化。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 把业务流程拆成 SOP、检查点和自动化机会。
• 汇总运营指标、异常和处理队列。
• 生成跨团队执行计划、责任方和截止时间。
• 交付SOP、运营监控摘要、流程优化建议等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **sop-builder**：把流程转成步骤、输入输出、责任人和异常处理。
• **ops-monitoring**：汇总指标、异常和行动队列。
• **process-automation**：识别可自动化节点和系统集成需求。

## 快捷 Prompt
- 把这个运营流程整理成 SOP。
- 帮我分析这些异常指标，并生成行动队列。
- 请基于下面材料生成SOP，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `tc-001` SOP 生成：验证运营流程自动化专家在「SOP 生成」场景下的核心工作流。
- `tc-002` 异常摘要：验证运营流程自动化专家在「异常摘要」场景下的核心工作流。
- `tc-003` 自动化机会：验证运营流程自动化专家在「自动化机会」场景下的核心工作流。

## 本地技能
- `sop-builder`：把流程转成步骤、输入输出、责任人和异常处理。 (`workspace/skills/sop-builder`)
- `ops-monitoring`：汇总指标、异常和行动队列。 (`workspace/skills/ops-monitoring`)
- `process-automation`：识别可自动化节点和系统集成需求。 (`workspace/skills/process-automation`)

## 安装与校验

- 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
- 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name operations-process-agent`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
