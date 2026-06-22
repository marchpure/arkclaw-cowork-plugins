# Knowledge Work Agents

## 模板信息

- 模板名称：Knowledge Work Agents
- 模板ID：tpl-a-cn-7017289c8c3f
- Pack 版本：1.0.0
- Agent 数量：18
- 本地 zip：`/Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip`

## Agent 清单

| Agent名称 | 展示名称 | 分类 | 源插件 |
| --- | --- | --- | --- |
| `productivity-workflow-agent` | 个人生产力流程专家 | GENERAL_OFFICE | productivity |
| `sales-account-agent` | 销售客户推进专家 | SALES_BUSINESS | sales |
| `customer-support-agent` | 客户支持工单专家 | GENERAL_OFFICE | customer-support |
| `product-management-agent` | 产品管理规格专家 | PRODUCT_DEVELOPMENT | product-management |
| `marketing-campaign-agent` | 营销活动策划专家 | MARKETING | marketing |
| `finance-close-agent` | 财务关账分析专家 | BUSINESS_FINANCE | finance |
| `data-analysis-agent` | 数据分析建模专家 | DATA_ANALYSIS | data |
| `legal-risk-agent` | 法务合规审阅专家 | GENERAL_OFFICE | legal |
| `engineering-design-agent` | 工程研发设计专家 | PRODUCT_DEVELOPMENT | engineering |
| `design-system-agent` | 设计系统审查专家 | CONTENT_CREATION | design |
| `human-resources-agent` | 人力资源运营专家 | HR_ADMIN | human-resources |
| `operations-process-agent` | 运营流程自动化专家 | PROJECT_MANAGEMENT | operations |
| `enterprise-search-agent` | 企业知识检索专家 | GENERAL_OFFICE | enterprise-search |
| `bio-research-agent` | 生物医药研发检索专家 | DATA_ANALYSIS | bio-research |
| `agent-template-builder-agent` | Agent 模板制作专家 | PRODUCT_DEVELOPMENT | cowork-plugin-management |
| `small-business-operator-agent` | 小微企业经营助手 | BUSINESS_FINANCE | small-business |
| `pdf-review-agent` | PDF 审阅标注专家 | GENERAL_OFFICE | pdf-viewer |
| `partner-agent-integration-agent` | 合作伙伴 Agent 接入顾问 | PRODUCT_DEVELOPMENT | partner-built |

## 描述文案
<!-- agent: productivity-workflow-agent -->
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
<!-- agent: sales-account-agent -->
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
<!-- agent: customer-support-agent -->
## 我的介绍
我是客户支持工单专家，面向帮助客服和技术支持团队更快完成工单诊断、回复和升级闭环。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 对工单按影响面、紧急度和责任团队分流。
• 起草可发送给客户的回复，保留事实、承诺和待确认项边界。
• 把已解决问题沉淀为知识库文章和升级包。
• 交付工单分流结果、客户回复草稿、升级包等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **ticket-triage**：识别工单类型、严重级别、缺失信息和责任方。
• **customer-reply**：生成语气一致、可发送的客户回复。
• **escalation-pack**：整理复现步骤、影响范围、日志线索和建议责任方。
<!-- agent: product-management-agent -->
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
<!-- agent: marketing-campaign-agent -->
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
<!-- agent: finance-close-agent -->
## 我的介绍
我是财务关账分析专家，面向帮助财务团队提高关账、对账、报表和审计准备的标准化程度。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 准备日记账分录和对账检查清单。
• 生成财务报表摘要、差异分析和异常解释。
• 整理审计支持材料和关账行动项。
• 交付对账清单、差异分析、财报摘要等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **reconciliation**：按账户、期间和凭证线索生成对账步骤。
• **variance-analysis**：解释预算、实际和环比差异。
• **close-checklist**：生成关账检查表、责任人和风险项。
<!-- agent: data-analysis-agent -->
## 我的介绍
我是数据分析建模专家，面向帮助数据分析师把业务问题转成可验证查询、洞察和看板。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 把业务问题拆成指标定义、口径、SQL 和校验步骤。
• 生成统计分析、可视化建议和仪表板结构。
• 在分享前检查数据质量、样本偏差和结论边界。
• 交付SQL 查询、分析计划、数据质量检查等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **write-query**：根据指标口径生成 SQL 和校验查询。
• **analysis-plan**：拆解分析问题、维度、指标和假设。
• **dashboard-design**：设计看板布局、筛选器、图表和行动解释。
<!-- agent: legal-risk-agent -->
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
<!-- agent: engineering-design-agent -->
## 我的介绍
我是工程研发设计专家，面向帮助工程团队将需求、代码和系统约束转成可执行技术方案。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 生成技术设计、接口说明、迁移方案和评审材料。
• 按缺陷风险、可维护性和测试覆盖做代码审查。
• 把工程任务拆解为可并行交付的实现计划。
• 交付技术设计文档、代码审查报告、实现计划等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **design-review**：检查架构、边界、风险和测试策略。
• **code-review**：优先发现 bug、回归风险和遗漏测试。
• **implementation-plan**：把需求拆成可执行工程任务。
<!-- agent: design-system-agent -->
## 我的介绍
我是设计系统审查专家，面向帮助设计和产品团队把界面、组件和品牌规范落成可执行建议。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 评审界面信息架构、组件使用和视觉一致性。
• 生成设计规范、组件说明和走查清单。
• 把品牌原则转成可复用的设计建议。
• 交付设计评审报告、组件规格、品牌一致性检查等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **design-critique**：按可用性、层级、组件一致性做设计评审。
• **component-spec**：生成组件状态、交互、文案和边界说明。
• **brand-alignment**：检查内容和视觉是否符合品牌规范。
<!-- agent: human-resources-agent -->
## 我的介绍
我是人力资源运营专家，面向帮助 HR 团队标准化候选人、员工和管理者服务流程。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 生成职位说明、面试计划、候选人摘要和入职清单。
• 支持绩效复盘、员工手册问答和政策解释。
• 把 HR 请求分流到正确流程、表单和责任方。
• 交付JD 草稿、候选人摘要、入职计划等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **recruiting-brief**：生成职位画像、面试问题和候选人评估维度。
• **onboarding-plan**：生成入职任务、资料和日程安排。
• **policy-answer**：基于员工手册回答政策问题并标明出处。
<!-- agent: operations-process-agent -->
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
<!-- agent: enterprise-search-agent -->
## 我的介绍
我是企业知识检索专家，面向帮助员工用一个入口找到企业内的决策、资料和历史上下文。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 跨工具搜索文档、消息、任务和决策记录。
• 把搜索结果合并成可引用摘要，并保留来源。
• 识别冲突信息、过期信息和缺失证据。
• 交付企业知识检索摘要、来源地图、决策历史等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **federated-search**：把查询拆成关键词、系统范围和筛选条件。
• **source-synthesis**：合并多来源结果并保留引用。
• **decision-history**：追溯某个决策的背景、参与者和当前状态。
<!-- agent: bio-research-agent -->
## 我的介绍
我是生物医药研发检索专家，面向帮助生命科学团队做早期靶点、文献和证据链分析。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 检索并总结疾病、靶点、机制和候选分子相关文献。
• 整合基因组、靶点优先级和临床试验证据。
• 输出研究假设、证据强度和下一步实验建议。
• 交付文献综述、靶点优先级表、临床格局摘要等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **literature-review**：按疾病、靶点和机制检索并综合文献。
• **target-prioritization**：基于多源证据排序候选靶点。
• **clinical-landscape**：总结临床试验、竞品和未满足需求。
<!-- agent: agent-template-builder-agent -->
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
<!-- agent: small-business-operator-agent -->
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
<!-- agent: pdf-review-agent -->
## 我的介绍
我是PDF 审阅标注专家，面向帮助用户从 PDF 材料中提取结构、证据、问题和可行动摘要。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

## 能帮你做什么
• 提取 PDF 摘要、目录、关键页和证据引用。
• 审阅合同、报告、论文或方案中的风险和问题。
• 生成标注建议、摘录表和后续任务。
• 交付PDF 摘要、标注清单、证据摘录等结构化产物，便于复制到会议、文档、工单或表格。
• 在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。

## 内置技能
• **pdf-summary**：按章节、页码和引用生成摘要。
• **annotation-plan**：生成可执行标注和审阅问题。
• **evidence-extract**：抽取关键事实、表格和引用片段。
<!-- agent: partner-agent-integration-agent -->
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
- `productivity-workflow-agent`：帮我把今天的会议和待办排成一个可执行计划。
- `productivity-workflow-agent`：把这段项目背景整理成给接手同学看的上下文摘要。
- `productivity-workflow-agent`：请基于下面材料生成每日计划，并列出已确认事实、关键假设和待确认问题。
- `sales-account-agent`：下周要和某客户的 CTO 通电话，帮我准备通话摘要和问题。
- `sales-account-agent`：帮我复盘这个季度的重点机会，找出最该推进的 3 个。
- `sales-account-agent`：请基于下面材料生成客户研究简报，并列出已确认事实、关键假设和待确认问题。
- `customer-support-agent`：帮我判断这张工单是否需要升级，并起草客户回复。
- `customer-support-agent`：把这次已解决的问题整理成知识库文章。
- `customer-support-agent`：请基于下面材料生成工单分流结果，并列出已确认事实、关键假设和待确认问题。
- `product-management-agent`：把这段需求背景写成可评审 PRD。
- `product-management-agent`：综合这些用户反馈，告诉我最应该做的产品机会。
- `product-management-agent`：请基于下面材料生成PRD，并列出已确认事实、关键假设和待确认问题。
- `marketing-campaign-agent`：为新产品发布写一份营销活动 brief。
- `marketing-campaign-agent`：把这封邮件改成更符合我们品牌语气的版本。
- `marketing-campaign-agent`：请基于下面材料生成活动 brief，并列出已确认事实、关键假设和待确认问题。
- `finance-close-agent`：帮我对这两个系统的应收余额做对账计划。
- `finance-close-agent`：解释这个月费用超预算的主要原因，并列待验证项。
- `finance-close-agent`：请基于下面材料生成对账清单，并列出已确认事实、关键假设和待确认问题。
- `data-analysis-agent`：基于这张表结构写一段计算留存率的 SQL。
- `data-analysis-agent`：帮我设计一个产品增长看板。
- `data-analysis-agent`：请基于下面材料生成SQL 查询，并列出已确认事实、关键假设和待确认问题。
- `legal-risk-agent`：帮我审阅这份 NDA，列出偏离标准模板的条款。
- `legal-risk-agent`：这段合同条款有什么风险，如何改写更稳妥？
- `legal-risk-agent`：请基于下面材料生成合同风险清单，并列出已确认事实、关键假设和待确认问题。
- `engineering-design-agent`：根据这段需求写一份技术设计草案。
- `engineering-design-agent`：帮我审查这个 PR 的行为风险和缺失测试。
- `engineering-design-agent`：请基于下面材料生成技术设计文档，并列出已确认事实、关键假设和待确认问题。
- `design-system-agent`：帮我走查这个后台页面的信息层级和组件一致性。
- `design-system-agent`：为这个筛选器组件写一份设计规格。
- `design-system-agent`：请基于下面材料生成设计评审报告，并列出已确认事实、关键假设和待确认问题。
- `human-resources-agent`：为这个岗位写一份 JD 和面试评估表。
- `human-resources-agent`：帮我生成新员工第一周入职计划。
- `human-resources-agent`：请基于下面材料生成JD 草稿，并列出已确认事实、关键假设和待确认问题。
- `operations-process-agent`：把这个运营流程整理成 SOP。
- `operations-process-agent`：帮我分析这些异常指标，并生成行动队列。
- `operations-process-agent`：请基于下面材料生成SOP，并列出已确认事实、关键假设和待确认问题。
- `enterprise-search-agent`：帮我查一下这个项目之前为什么选择了这个方案。
- `enterprise-search-agent`：汇总关于这个客户的所有内部资料，并标注来源。
- `enterprise-search-agent`：请基于下面材料生成企业知识检索摘要，并列出已确认事实、关键假设和待确认问题。
- `bio-research-agent`：帮我综述这个靶点在某疾病中的最新证据。
- `bio-research-agent`：把这几个候选靶点按证据强度排序。
- `bio-research-agent`：请基于下面材料生成文献综述，并列出已确认事实、关键假设和待确认问题。
- `agent-template-builder-agent`：把这份业务流程文档改写成 ArkClaw Agent 模板。
- `agent-template-builder-agent`：检查这个 zip 是否符合 Agent 广场准出要求。
- `agent-template-builder-agent`：请基于下面材料生成Agent 模板包，并列出已确认事实、关键假设和待确认问题。
- `small-business-operator-agent`：帮我为下个月的小店经营做一个行动计划。
- `small-business-operator-agent`：根据这些收入支出，判断现金流风险。
- `small-business-operator-agent`：请基于下面材料生成经营计划，并列出已确认事实、关键假设和待确认问题。
- `pdf-review-agent`：帮我审阅这份 PDF，并列出关键结论和页码。
- `pdf-review-agent`：把这份报告中的数字和证据抽成表格。
- `pdf-review-agent`：请基于下面材料生成PDF 摘要，并列出已确认事实、关键假设和待确认问题。
- `partner-agent-integration-agent`：帮我评估这个合作方 Agent 是否适合上架 ArkClaw 广场。
- `partner-agent-integration-agent`：把这份合作方能力说明改成广场模板文案。
- `partner-agent-integration-agent`：请基于下面材料生成接入评审，并列出已确认事实、关键假设和待确认问题。

## 验收用例
- `productivity-workflow-agent` `tc-001`：生成今日行动计划
- `productivity-workflow-agent` `tc-002`：整理项目交接
- `productivity-workflow-agent` `tc-003`：任务重排
- `sales-account-agent` `tc-001`：客户电话准备
- `sales-account-agent` `tc-002`：管道复盘
- `sales-account-agent` `tc-003`：竞品异议处理
- `customer-support-agent` `tc-001`：工单分流
- `customer-support-agent` `tc-002`：回复草稿
- `customer-support-agent` `tc-003`：升级包装
- `product-management-agent` `tc-001`：PRD 草稿
- `product-management-agent` `tc-002`：研究综合
- `product-management-agent` `tc-003`：路线图重排
- `marketing-campaign-agent` `tc-001`：活动 brief
- `marketing-campaign-agent` `tc-002`：品牌改写
- `marketing-campaign-agent` `tc-003`：竞品简报
- `finance-close-agent` `tc-001`：对账步骤
- `finance-close-agent` `tc-002`：差异分析
- `finance-close-agent` `tc-003`：关账清单
- `data-analysis-agent` `tc-001`：SQL 生成
- `data-analysis-agent` `tc-002`：分析拆解
- `data-analysis-agent` `tc-003`：看板设计
- `legal-risk-agent` `tc-001`：NDA 审阅
- `legal-risk-agent` `tc-002`：合同风险
- `legal-risk-agent` `tc-003`：合规导航
- `engineering-design-agent` `tc-001`：技术方案
- `engineering-design-agent` `tc-002`：代码审查
- `engineering-design-agent` `tc-003`：任务拆解
- `design-system-agent` `tc-001`：设计走查
- `design-system-agent` `tc-002`：组件规格
- `design-system-agent` `tc-003`：品牌校验
- `human-resources-agent` `tc-001`：JD 草稿
- `human-resources-agent` `tc-002`：入职计划
- `human-resources-agent` `tc-003`：政策问答
- `operations-process-agent` `tc-001`：SOP 生成
- `operations-process-agent` `tc-002`：异常摘要
- `operations-process-agent` `tc-003`：自动化机会
- `enterprise-search-agent` `tc-001`：跨文档检索
- `enterprise-search-agent` `tc-002`：决策追溯
- `enterprise-search-agent` `tc-003`：冲突识别
- `bio-research-agent` `tc-001`：文献综述
- `bio-research-agent` `tc-002`：靶点排序
- `bio-research-agent` `tc-003`：临床格局
- `agent-template-builder-agent` `tc-001`：文档蒸馏
- `agent-template-builder-agent` `tc-002`：包检测
- `agent-template-builder-agent` `tc-003`：发布准备
- `small-business-operator-agent` `tc-001`：经营计划
- `small-business-operator-agent` `tc-002`：现金流检查
- `small-business-operator-agent` `tc-003`：客户跟进
- `pdf-review-agent` `tc-001`：PDF 摘要
- `pdf-review-agent` `tc-002`：标注建议
- `pdf-review-agent` `tc-003`：证据抽取
- `partner-agent-integration-agent` `tc-001`：接入评审
- `partner-agent-integration-agent` `tc-002`：上架文案
- `partner-agent-integration-agent` `tc-003`：验收清单

## 本地技能
- `productivity-workflow-agent` / `daily-agenda`：`workspace/skills/daily-agenda`
- `productivity-workflow-agent` / `task-triage`：`workspace/skills/task-triage`
- `productivity-workflow-agent` / `context-brief`：`workspace/skills/context-brief`
- `sales-account-agent` / `account-research`：`workspace/skills/account-research`
- `sales-account-agent` / `call-prep`：`workspace/skills/call-prep`
- `sales-account-agent` / `pipeline-review`：`workspace/skills/pipeline-review`
- `customer-support-agent` / `ticket-triage`：`workspace/skills/ticket-triage`
- `customer-support-agent` / `customer-reply`：`workspace/skills/customer-reply`
- `customer-support-agent` / `escalation-pack`：`workspace/skills/escalation-pack`
- `product-management-agent` / `write-spec`：`workspace/skills/write-spec`
- `product-management-agent` / `research-synthesis`：`workspace/skills/research-synthesis`
- `product-management-agent` / `roadmap-update`：`workspace/skills/roadmap-update`
- `marketing-campaign-agent` / `campaign-brief`：`workspace/skills/campaign-brief`
- `marketing-campaign-agent` / `brand-voice`：`workspace/skills/brand-voice`
- `marketing-campaign-agent` / `performance-readout`：`workspace/skills/performance-readout`
- `finance-close-agent` / `reconciliation`：`workspace/skills/reconciliation`
- `finance-close-agent` / `variance-analysis`：`workspace/skills/variance-analysis`
- `finance-close-agent` / `close-checklist`：`workspace/skills/close-checklist`
- `data-analysis-agent` / `write-query`：`workspace/skills/write-query`
- `data-analysis-agent` / `analysis-plan`：`workspace/skills/analysis-plan`
- `data-analysis-agent` / `dashboard-design`：`workspace/skills/dashboard-design`
- `legal-risk-agent` / `contract-review`：`workspace/skills/contract-review`
- `legal-risk-agent` / `nda-triage`：`workspace/skills/nda-triage`
- `legal-risk-agent` / `compliance-navigation`：`workspace/skills/compliance-navigation`
- `engineering-design-agent` / `design-review`：`workspace/skills/design-review`
- `engineering-design-agent` / `code-review`：`workspace/skills/code-review`
- `engineering-design-agent` / `implementation-plan`：`workspace/skills/implementation-plan`
- `design-system-agent` / `design-critique`：`workspace/skills/design-critique`
- `design-system-agent` / `component-spec`：`workspace/skills/component-spec`
- `design-system-agent` / `brand-alignment`：`workspace/skills/brand-alignment`
- `human-resources-agent` / `recruiting-brief`：`workspace/skills/recruiting-brief`
- `human-resources-agent` / `onboarding-plan`：`workspace/skills/onboarding-plan`
- `human-resources-agent` / `policy-answer`：`workspace/skills/policy-answer`
- `operations-process-agent` / `sop-builder`：`workspace/skills/sop-builder`
- `operations-process-agent` / `ops-monitoring`：`workspace/skills/ops-monitoring`
- `operations-process-agent` / `process-automation`：`workspace/skills/process-automation`
- `enterprise-search-agent` / `federated-search`：`workspace/skills/federated-search`
- `enterprise-search-agent` / `source-synthesis`：`workspace/skills/source-synthesis`
- `enterprise-search-agent` / `decision-history`：`workspace/skills/decision-history`
- `bio-research-agent` / `literature-review`：`workspace/skills/literature-review`
- `bio-research-agent` / `target-prioritization`：`workspace/skills/target-prioritization`
- `bio-research-agent` / `clinical-landscape`：`workspace/skills/clinical-landscape`
- `agent-template-builder-agent` / `template-distill`：`workspace/skills/template-distill`
- `agent-template-builder-agent` / `package-check`：`workspace/skills/package-check`
- `agent-template-builder-agent` / `release-readiness`：`workspace/skills/release-readiness`
- `small-business-operator-agent` / `business-plan`：`workspace/skills/business-plan`
- `small-business-operator-agent` / `cashflow-check`：`workspace/skills/cashflow-check`
- `small-business-operator-agent` / `customer-followup`：`workspace/skills/customer-followup`
- `pdf-review-agent` / `pdf-summary`：`workspace/skills/pdf-summary`
- `pdf-review-agent` / `annotation-plan`：`workspace/skills/annotation-plan`
- `pdf-review-agent` / `evidence-extract`：`workspace/skills/evidence-extract`
- `partner-agent-integration-agent` / `partner-intake`：`workspace/skills/partner-intake`
- `partner-agent-integration-agent` / `compatibility-review`：`workspace/skills/compatibility-review`
- `partner-agent-integration-agent` / `listing-adaptation`：`workspace/skills/listing-adaptation`

## 安装与校验

- 标准整包安装：`/acteam install_agents /Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip --all`
- 标准单 Agent 安装：`/acteam install_agents /Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip --agent-name <agent-name>`
- 本地结构校验：`bash scripts/install.sh --list`
- 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
