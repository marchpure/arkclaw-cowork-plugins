# 来源审计

## 读取到的源结构

- 用户附件给出了 knowledge-work-plugins 的中文产品定位、岗位插件列表和 markdown/JSON 文件化结构。
- GitHub `anthropics/knowledge-work-plugins` 根目录核验到 18 个公开目录：`bio-research`、`cowork-plugin-management`、`customer-support`、`data`、`design`、`engineering`、`enterprise-search`、`finance`、`human-resources`、`legal`、`marketing`、`operations`、`partner-built`、`pdf-viewer`、`product-management`、`productivity`、`sales`、`small-business`。
- 飞书 Wiki 正文提供打包流程、发布流程和准出要求；3 个嵌入 Markdown 规范已通过 `docs +media-preview` 恢复到 `artifacts/knowledge-work-agent-rewrite/specs/`。
- 恢复的 `package-check.md`、`artifact-spec.md`、`agent-best-practices.md` 明确要求 `agent-packs/*/manifest.json`、`config.json.model=""`、`providers=[]`、3-5 个 prompts/testCases、至少一个 smoke、默认工具 deny、高风险元数据脱敏和本地 skill 固化。
- “Agent广场模板上线展示使用”多维表格已通过 Base token 读取，分类选项包括 `人力行政`、`商务金融`、`市场营销`、`内容创作`、`电商零售`、`产品研发`、`数据分析`、`项目管理`、`通用办公`。
- 本轮已把 workspace 中的推荐连接器本地化为国内常用系统：飞书、企业微信、钉钉、腾讯文档、纷享销客、销售易、企微 SCRM、Udesk、七鱼、TAPD、ONES、PingCode、MasterGo、即时设计、巨量引擎、腾讯广告、神策、GrowingIO、ByteHouse、DataLeap、MaxCompute、Doris、金蝶、用友、法大大、上上签、Gitee、GitCode、CODING、云效、蓝鲸、夜莺、知网、万方、CDE、ChiCTR、药智、医药魔方等。

## 限制

- 用户附件声称 20 个插件，但附件正文和 GitHub 根目录均只核验到 18 个已命名目录；未命名的 2 个没有生成。
- 当前完成本地静态结构与准出校验，尚未在 ArkClaw STG 平台执行真实导入和对话回归。
- 部分 Agent 的推荐连接器需要目标环境授权后才能执行真实系统操作；未授权时仅能基于用户输入生成草案。

## 上游 skill 覆盖表

| 源插件 | 生成 Agent | 上游 skill 数 | 上游 skill 名称 |
| --- | --- | ---: | --- |
| `productivity` | 个人生产力流程专家 | 5 | `dashboard.html`, `memory-management`, `start`, `task-management`, `update` |
| `sales` | 销售客户推进专家 | 9 | `account-research`, `call-prep`, `call-summary`, `competitive-intelligence`, `create-an-asset`, `daily-briefing`, `draft-outreach`, `forecast`, `pipeline-review` |
| `customer-support` | 客户支持工单专家 | 5 | `customer-escalation`, `customer-research`, `draft-response`, `kb-article`, `ticket-triage` |
| `product-management` | 产品管理规格专家 | 8 | `competitive-brief`, `metrics-review`, `product-brainstorming`, `roadmap-update`, `sprint-planning`, `stakeholder-update`, `synthesize-research`, `write-spec` |
| `marketing` | 营销活动策划专家 | 8 | `brand-review`, `campaign-plan`, `competitive-brief`, `content-creation`, `draft-content`, `email-sequence`, `performance-report`, `seo-audit` |
| `finance` | 财务关账分析专家 | 8 | `audit-support`, `close-management`, `financial-statements`, `journal-entry`, `journal-entry-prep`, `reconciliation`, `sox-testing`, `variance-analysis` |
| `data` | 数据分析建模专家 | 10 | `analyze`, `build-dashboard`, `create-viz`, `data-context-extractor`, `data-visualization`, `explore-data`, `sql-queries`, `statistical-analysis`, `validate-data`, `write-query` |
| `legal` | 法务合规审阅专家 | 9 | `brief`, `compliance-check`, `legal-response`, `legal-risk-assessment`, `meeting-briefing`, `review-contract`, `signature-request`, `triage-nda`, `vendor-check` |
| `engineering` | 工程研发设计专家 | 10 | `architecture`, `code-review`, `debug`, `deploy-checklist`, `documentation`, `incident-response`, `standup`, `system-design`, `tech-debt`, `testing-strategy` |
| `design` | 设计系统审查专家 | 7 | `accessibility-review`, `design-critique`, `design-handoff`, `design-system`, `research-synthesis`, `user-research`, `ux-copy` |
| `human-resources` | 人力资源运营专家 | 9 | `comp-analysis`, `draft-offer`, `interview-prep`, `onboarding`, `org-planning`, `people-report`, `performance-review`, `policy-lookup`, `recruiting-pipeline` |
| `operations` | 运营流程自动化专家 | 9 | `capacity-plan`, `change-request`, `compliance-tracking`, `process-doc`, `process-optimization`, `risk-assessment`, `runbook`, `status-report`, `vendor-review` |
| `enterprise-search` | 企业知识检索专家 | 5 | `digest`, `knowledge-synthesis`, `search`, `search-strategy`, `source-management` |
| `bio-research` | 生物医药研发检索专家 | 6 | `instrument-data-to-allotrope`, `nextflow-development`, `scientific-problem-selection`, `scvi-tools`, `single-cell-rna-qc`, `start` |
| `cowork-plugin-management` | Agent 模板制作专家 | 2 | `cowork-plugin-customizer`, `create-cowork-plugin` |
| `small-business` | 小微企业经营助手 | 31 | `business-pulse`, `call-list`, `canva-creator`, `cash-flow-snapshot`, `close-month`, `content-strategy`, `contract-review`, `crm-cleanup`, `crm-maintenance`, `customer-pulse`, `customer-pulse-check`, `friday-brief`, `handle-complaint`, `invoice-chase`, `job-post-builder`, `lead-triage`, `margin-analyzer`, `monday-brief`, `month-end-prep`, `month-heads-up`, `plan-payroll`, `price-check`, `quarterly-review`, `review-contract`, `run-campaign`, `sales-brief`, `smb-onboard`, `smb-router`, `tax-prep`, `tax-season-organizer`, `ticket-deflector` |
| `pdf-viewer` | PDF 审阅标注专家 | 1 | `view-pdf` |
| `partner-built` | 合作伙伴 Agent 接入顾问 | 18 | `apollo/enrich-lead`, `apollo/prospect`, `apollo/sequence-load`, `brand-voice/brand-voice-enforcement`, `brand-voice/discover-brand`, `brand-voice/guideline-generation`, `common-room/account-research`, `common-room/call-prep`, `common-room/compose-outreach`, `common-room/contact-research`, `common-room/prospect`, `common-room/weekly-prep-brief`, `slack/slack-messaging`, `slack/slack-search`, `zoom-plugin/start`, `zoom-plugin/setup-zoom-mcp`, `zoom-plugin/rest-api`, `zoom-plugin/webhooks` |
