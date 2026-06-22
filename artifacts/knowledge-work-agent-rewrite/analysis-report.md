# Knowledge Work Plugins 改写为 ArkClaw Agent 广场模板详细分析

## 一、结论

已把 Anthropic `knowledge-work-plugins` 中可核验的 18 个岗位插件改写为一个官方结构的 ArkClaw/OpenClaw 多 Agent pack：`agent-packs/knowledge-work-agents`。Pack ID 为 `tpl-a-cn-7017289c8c3f`，版本 `1.0.0`，本地 zip 为 `/Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip`。

这次改写不再停留在展示草案，而是按恢复后的官方 `agent-pack` 规格生成：

- `agent-packs/knowledge-work-agents/manifest.json`：`packageType=openclaw-agent-pack`，含 `compat`、`install`、18 个 `agents[]`。
- `agent-packs/knowledge-work-agents/agents/<agent-name>/config.json`：每个 Agent 有 3 个 prompts、3 个 testCases、至少 1 个 smoke、`model=""`、`providers=[]`、本地 skills 和最小工具权限。
- `workspace/IDENTITY.md`：每个 Agent 均包含与 pack manifest 完全一致的模板 ID 和与目录/config 一致的 Agent 名称。
- `workspace/skills/*/SKILL.md`：每个 Agent 的 3 个核心技能都已本地固化，不依赖 Find Skill 或外部下载。
- `agent-packs/packs.json`、`agent-packs/README.md`、pack 根 `README.md` 和 gallery `catalog.yaml` 均已同步。

## 二、源材料判断

用户附件描述的是企业知识工作岗位插件体系，重点是“岗位知识 + 工具连接 + 工作流 + 命令入口”的文件化封装方式。飞书 Wiki 和恢复的三个 Markdown 规范定义了 ArkClaw Agent 模板的打包、发布、准出和描述文案要求。因此本次任务不是翻译或搬运名称，而是把上游岗位插件改写为可安装、可验收、可审核的 Agent 广场模板。

关键约束如下：

- 新建模板 ID 必须符合 `^tpl-a-(cn|bp)-[a-z0-9]{12}$`。
- `manifest.json.packageType` 必须是 `openclaw-agent-pack`。
- `config.json.model` 必须为 `""`，`providers` 必须为 `[]`，不在包内携带模型参数或凭证配置。
- 每个 Agent 必须有 3-5 个快捷 Prompt、3-5 个验收用例，且至少一个用例带 `smoke` 标签。
- 默认工具权限最小化，`allow=[]`，`deny` 至少包含 `process`、`sessions_send`、`gateway`、`nodes`、`agents_list`。
- 描述文案固定为 `## 我的介绍`、`## 能帮你做什么`、`## 内置技能`；没有声明 cron 时不追加 `## 内置定时任务`。
- 分发内容不得包含制作归属、人员归属、客户归属、真实凭证或模型密钥。

## 三、数量和覆盖

用户附件称“20 个插件”，但正文只命名 18 个；GitHub 当前根目录也只核验到 18 个公开目录。本次严格按已命名、可追溯源生成 18 个 Agent，不补造缺失的 2 个名称。

| ArkClaw 分类 | 数量 | Agent |
| --- | ---: | --- |
| `BUSINESS_FINANCE` / 商务金融 | 2 | 财务关账分析专家、小微企业经营助手 |
| `CONTENT_CREATION` / 内容创作 | 1 | 设计系统审查专家 |
| `DATA_ANALYSIS` / 数据分析 | 2 | 数据分析建模专家、生物医药研发检索专家 |
| `GENERAL_OFFICE` / 通用办公 | 5 | 个人生产力流程专家、客户支持工单专家、法务合规审阅专家、企业知识检索专家、PDF 审阅标注专家 |
| `HR_ADMIN` / 人力行政 | 1 | 人力资源运营专家 |
| `MARKETING` / 市场营销 | 1 | 营销活动策划专家 |
| `PRODUCT_DEVELOPMENT` / 产品研发 | 4 | 产品管理规格专家、工程研发设计专家、Agent 模板制作专家、合作伙伴 Agent 接入顾问 |
| `PROJECT_MANAGEMENT` / 项目管理 | 1 | 运营流程自动化专家 |
| `SALES_BUSINESS` / 商务金融 | 1 | 销售客户推进专家 |

## 四、逐 Agent 分析

| 源插件 | Agent名称 | 展示名称 | 改写定位 | 典型产物 | 依赖外部服务 |
| --- | --- | --- | --- | --- | --- |
| `productivity` | `productivity-workflow-agent` | 个人生产力流程专家 | 面向个人与团队成员的日程、任务、上下文和每日工作闭环助手。 | 每日计划、任务优先级表、会议准备摘要、行动项清单 | 是 |
| `sales` | `sales-account-agent` | 销售客户推进专家 | 帮助销售在 CRM、会议记录和企业知识上下文中推进客户机会。 | 客户研究简报、销售电话准备、管道风险表、竞品 battlecard | 是 |
| `customer-support` | `customer-support-agent` | 客户支持工单专家 | 帮助客服和技术支持团队更快完成工单诊断、回复和升级闭环。 | 工单分流结果、客户回复草稿、升级包、知识库文章草稿 | 是 |
| `product-management` | `product-management-agent` | 产品管理规格专家 | 帮助 PM 把需求、研究和约束转成可评审、可执行的产品产物。 | PRD、路线图更新、用户研究摘要、竞品追踪表 | 是 |
| `marketing` | `marketing-campaign-agent` | 营销活动策划专家 | 帮助市场团队把目标、受众、渠道和素材转成可执行活动方案。 | 活动 brief、内容日历、品牌文案、竞品简报、复盘报告 | 是 |
| `finance` | `finance-close-agent` | 财务关账分析专家 | 帮助财务团队提高关账、对账、报表和审计准备的标准化程度。 | 对账清单、差异分析、财报摘要、审计材料清单 | 是 |
| `data` | `data-analysis-agent` | 数据分析建模专家 | 帮助数据分析师把业务问题转成可验证查询、洞察和看板。 | SQL 查询、分析计划、数据质量检查、仪表板方案 | 是 |
| `legal` | `legal-risk-agent` | 法务合规审阅专家 | 帮助法务团队完成低风险文本审阅、风险提示和标准回复草稿。 | 合同风险清单、NDA 审阅摘要、合规问答草稿、法务会议准备 | 是 |
| `engineering` | `engineering-design-agent` | 工程研发设计专家 | 帮助工程团队将需求、代码和系统约束转成可执行技术方案。 | 技术设计文档、代码审查报告、实现计划、测试策略 | 是 |
| `design` | `design-system-agent` | 设计系统审查专家 | 帮助设计和产品团队把界面、组件和品牌规范落成可执行建议。 | 设计评审报告、组件规格、品牌一致性检查、走查清单 | 是 |
| `human-resources` | `human-resources-agent` | 人力资源运营专家 | 帮助 HR 团队标准化候选人、员工和管理者服务流程。 | JD 草稿、候选人摘要、入职计划、员工政策问答 | 是 |
| `operations` | `operations-process-agent` | 运营流程自动化专家 | 帮助运营团队把重复流程、异常监控和协同动作标准化。 | SOP、运营监控摘要、流程优化建议、行动队列 | 是 |
| `enterprise-search` | `enterprise-search-agent` | 企业知识检索专家 | 帮助员工用一个入口找到企业内的决策、资料和历史上下文。 | 企业知识检索摘要、来源地图、决策历史、冲突信息清单 | 是 |
| `bio-research` | `bio-research-agent` | 生物医药研发检索专家 | 帮助生命科学团队做早期靶点、文献和证据链分析。 | 文献综述、靶点优先级表、临床格局摘要、实验建议 | 是 |
| `cowork-plugin-management` | `agent-template-builder-agent` | Agent 模板制作专家 | 帮助团队把文档、流程和岗位知识蒸馏成可发布的 Agent 模板。 | Agent 模板包、manifest/config、准出清单、测试记录 | 否 |
| `small-business` | `small-business-operator-agent` | 小微企业经营助手 | 帮助小团队把经营事项、客户跟进、费用和营销动作形成闭环。 | 经营计划、现金流风险表、客户跟进计划、营销动作清单 | 是 |
| `pdf-viewer` | `pdf-review-agent` | PDF 审阅标注专家 | 帮助用户从 PDF 材料中提取结构、证据、问题和可行动摘要。 | PDF 摘要、标注清单、证据摘录、审阅问题表 | 否 |
| `partner-built` | `partner-agent-integration-agent` | 合作伙伴 Agent 接入顾问 | 帮助外部或内部合作团队把既有能力适配为 ArkClaw 广场模板。 | 接入评审、上架文案、测试清单、风险登记表 | 是 |

## 五、本地可用性判断

当前生成物达到“官方 pack 静态可安装检查通过”的状态：

- `manifest.json`、18 个 `config.json`、18 个 workspace 和 54 个本地 skill 均已生成。
- 每个 Agent 的 prompts/testCases 数量与 manifest 中 `promptsCount`、`testCasesCount` 一致。
- 每个 Agent 至少有一个 `smoke` 验收用例。
- 每个 `IDENTITY.md` 中的模板 ID 和 Agent 名称与 manifest/config/目录一致。
- 本地 zip 包包含 pack 根目录、manifest、README、openclaw 片段、scripts、agents、workspace 和 skills。
- 可用本地命令 `bash agent-packs/knowledge-work-agents/scripts/install.sh --list` 做结构检查。

尚未达到“已发布到生产广场”的状态：

- 未在 ArkClaw STG 发布平台执行真实 zip 导入。
- 未跑通三条真实对话并导出会话记录。
- 外部连接器未在目标环境配置授权，真实系统读写能力需平台侧验证。

## 六、发布建议

建议先用整包安装做结构验证，再按批次挑选 Agent 做 STG 对话回归：

- 第一批：`sales-account-agent`、`customer-support-agent`、`product-management-agent`、`data-analysis-agent`、`enterprise-search-agent`。
- 第二批：`finance-close-agent`、`legal-risk-agent`、`human-resources-agent`、`operations-process-agent`、`engineering-design-agent`、`design-system-agent`。
- 第三批：`bio-research-agent`、`small-business-operator-agent`、`pdf-review-agent`、`partner-agent-integration-agent`、`agent-template-builder-agent`、`productivity-workflow-agent`、`marketing-campaign-agent`。

## 七、风险和待补

- **数量风险**：源材料的“20 个插件”与可核验目录的 18 个不一致，缺失名称不可臆造。
- **连接器风险**：推荐连接器已替换为国内常用系统，但仍需要目标环境授权和平台侧真实 connector 可用性验证。
- **专业边界风险**：legal、finance、bio-research、HR 相关 Agent 必须保留人工审批和专业确认边界。
- **准出风险**：真实上架还需要 STG 导入、三条对话回归和会话导出记录。

## 八、安装测试命令

```bash
/acteam install_agents /Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip --all
```
