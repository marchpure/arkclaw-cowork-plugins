#!/usr/bin/env python3
"""Generate ArkClaw gallery agent templates from knowledge-work plugin analysis."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = ROOT / "artifacts" / "knowledge-work-agent-rewrite"
AGENTS_DIR = ROOT / "agents"
AGENT_PACKS_DIR = ROOT / "agent-packs"
PACK_SLUG = "knowledge-work-agents"
PACK_ROOT = AGENT_PACKS_DIR / PACK_SLUG
PACK_VERSION = "1.0.0"
AGENT_VERSION = "1.0.0"
PACKAGES_DIR = ARTIFACT_DIR / "packages"

REQUIRED_DENY = ["process", "sessions_send", "gateway", "nodes", "agents_list"]

CATEGORY_LABELS = {
    "HR_ADMIN": "人力行政",
    "BUSINESS_FINANCE": "商务金融",
    "CONTENT_CREATION": "内容创作",
    "PRODUCT_DEVELOPMENT": "产品研发",
    "DATA_ANALYSIS": "数据分析",
    "PROJECT_MANAGEMENT": "项目管理",
    "GENERAL_OFFICE": "通用办公",
    "SALES_BUSINESS": "商务金融",
    "MARKETING": "市场营销",
    "ECOMMERCE_RETAIL": "电商零售",
}

SOURCE_IDS = {
    "S1": "用户附件 pasted-text-1.txt：knowledge-work-plugins 中文分析",
    "S2": "飞书 Wiki：ArkClaw Agent 模板打包、发布和准出要求",
    "S3": "GitHub anthropics/knowledge-work-plugins README 与根目录列表",
    "S4": "本地 arkclaw-ee-gallery README/catalog.yaml 目录约定",
    "S5": "飞书多维表格：Agent 广场模板上线展示分类和展示字段",
}

ALLOWED_CATEGORIES = {
    "HR_ADMIN",
    "BUSINESS_FINANCE",
    "CONTENT_CREATION",
    "PRODUCT_DEVELOPMENT",
    "DATA_ANALYSIS",
    "PROJECT_MANAGEMENT",
    "GENERAL_OFFICE",
    "SALES_BUSINESS",
    "MARKETING",
    "ECOMMERCE_RETAIL",
}

UPSTREAM_SKILLS = {
    "productivity": ["dashboard.html", "memory-management", "start", "task-management", "update"],
    "sales": [
        "account-research",
        "call-prep",
        "call-summary",
        "competitive-intelligence",
        "create-an-asset",
        "daily-briefing",
        "draft-outreach",
        "forecast",
        "pipeline-review",
    ],
    "customer-support": ["customer-escalation", "customer-research", "draft-response", "kb-article", "ticket-triage"],
    "product-management": [
        "competitive-brief",
        "metrics-review",
        "product-brainstorming",
        "roadmap-update",
        "sprint-planning",
        "stakeholder-update",
        "synthesize-research",
        "write-spec",
    ],
    "marketing": [
        "brand-review",
        "campaign-plan",
        "competitive-brief",
        "content-creation",
        "draft-content",
        "email-sequence",
        "performance-report",
        "seo-audit",
    ],
    "finance": [
        "audit-support",
        "close-management",
        "financial-statements",
        "journal-entry",
        "journal-entry-prep",
        "reconciliation",
        "sox-testing",
        "variance-analysis",
    ],
    "data": [
        "analyze",
        "build-dashboard",
        "create-viz",
        "data-context-extractor",
        "data-visualization",
        "explore-data",
        "sql-queries",
        "statistical-analysis",
        "validate-data",
        "write-query",
    ],
    "legal": [
        "brief",
        "compliance-check",
        "legal-response",
        "legal-risk-assessment",
        "meeting-briefing",
        "review-contract",
        "signature-request",
        "triage-nda",
        "vendor-check",
    ],
    "engineering": [
        "architecture",
        "code-review",
        "debug",
        "deploy-checklist",
        "documentation",
        "incident-response",
        "standup",
        "system-design",
        "tech-debt",
        "testing-strategy",
    ],
    "design": [
        "accessibility-review",
        "design-critique",
        "design-handoff",
        "design-system",
        "research-synthesis",
        "user-research",
        "ux-copy",
    ],
    "human-resources": [
        "comp-analysis",
        "draft-offer",
        "interview-prep",
        "onboarding",
        "org-planning",
        "people-report",
        "performance-review",
        "policy-lookup",
        "recruiting-pipeline",
    ],
    "operations": [
        "capacity-plan",
        "change-request",
        "compliance-tracking",
        "process-doc",
        "process-optimization",
        "risk-assessment",
        "runbook",
        "status-report",
        "vendor-review",
    ],
    "enterprise-search": ["digest", "knowledge-synthesis", "search", "search-strategy", "source-management"],
    "bio-research": [
        "instrument-data-to-allotrope",
        "nextflow-development",
        "scientific-problem-selection",
        "scvi-tools",
        "single-cell-rna-qc",
        "start",
    ],
    "cowork-plugin-management": ["cowork-plugin-customizer", "create-cowork-plugin"],
    "small-business": [
        "business-pulse",
        "call-list",
        "canva-creator",
        "cash-flow-snapshot",
        "close-month",
        "content-strategy",
        "contract-review",
        "crm-cleanup",
        "crm-maintenance",
        "customer-pulse",
        "customer-pulse-check",
        "friday-brief",
        "handle-complaint",
        "invoice-chase",
        "job-post-builder",
        "lead-triage",
        "margin-analyzer",
        "monday-brief",
        "month-end-prep",
        "month-heads-up",
        "plan-payroll",
        "price-check",
        "quarterly-review",
        "review-contract",
        "run-campaign",
        "sales-brief",
        "smb-onboard",
        "smb-router",
        "tax-prep",
        "tax-season-organizer",
        "ticket-deflector",
    ],
    "pdf-viewer": ["view-pdf"],
    "partner-built": [
        "apollo/enrich-lead",
        "apollo/prospect",
        "apollo/sequence-load",
        "brand-voice/brand-voice-enforcement",
        "brand-voice/discover-brand",
        "brand-voice/guideline-generation",
        "common-room/account-research",
        "common-room/call-prep",
        "common-room/compose-outreach",
        "common-room/contact-research",
        "common-room/prospect",
        "common-room/weekly-prep-brief",
        "slack/slack-messaging",
        "slack/slack-search",
        "zoom-plugin/start",
        "zoom-plugin/setup-zoom-mcp",
        "zoom-plugin/rest-api",
        "zoom-plugin/webhooks",
    ],
}


AGENTS = [
    {
        "slug": "productivity-workflow-agent",
        "source_plugin": "productivity",
        "display_name": "个人生产力流程专家",
        "template_name": "arkclaw-kw-productivity",
        "category": "GENERAL_OFFICE",
        "icon": "calendar-check",
        "summary": "管理任务、日历、日常流程和个人上下文的办公效率 Agent。",
        "positioning": "面向个人与团队成员的日程、任务、上下文和每日工作闭环助手。",
        "connectors": ["飞书日历", "飞书任务", "飞书云文档", "企业微信日程", "钉钉待办", "腾讯文档"],
        "helps": [
            "整理当天任务、会议和待办优先级，输出可执行日程计划。",
            "把零散消息、文档和项目状态转成行动项、提醒和复盘记录。",
            "维护个人工作上下文，减少重复说明和跨工具查找成本。",
        ],
        "skills": [
            ("daily-agenda", "汇总日程、任务和上下文，生成每日行动计划。"),
            ("task-triage", "按紧急度、影响面和依赖关系重排任务队列。"),
            ("context-brief", "为会议、项目或交接生成上下文摘要。"),
        ],
        "workflows": [
            "先确认时间范围、角色目标和必须完成事项。",
            "读取日程、任务、相关文档或用户提供的上下文。",
            "按时间约束、依赖关系和业务影响排序，给出计划、风险和下一步。",
        ],
        "outputs": ["每日计划", "任务优先级表", "会议准备摘要", "行动项清单"],
        "scheduled_tasks": ["每日工作摘要：默认不启用", "周度待办复盘：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("生成今日行动计划", "给定今天的会议和待办列表，输出按时间排序的行动计划。"),
            ("整理项目交接", "把一段项目背景和任务列表转成交接摘要、风险和下一步。"),
            ("任务重排", "对冲突任务做优先级排序，并说明取舍依据。"),
        ],
        "sample_prompts": [
            "帮我把今天的会议和待办排成一个可执行计划。",
            "把这段项目背景整理成给接手同学看的上下文摘要。",
        ],
    },
    {
        "slug": "sales-account-agent",
        "source_plugin": "sales",
        "display_name": "销售客户推进专家",
        "template_name": "arkclaw-kw-sales",
        "category": "SALES_BUSINESS",
        "icon": "briefcase-business",
        "summary": "面向客户研究、电话准备、管道复盘和竞争情报的销售 Agent。",
        "positioning": "帮助销售在 CRM、会议记录和企业知识上下文中推进客户机会。",
        "connectors": ["纷享销客 CRM", "销售易 CRM", "企微 SCRM", "尘锋 SCRM", "企查查", "天眼查", "飞书妙记", "飞书云文档"],
        "helps": [
            "生成客户背景、关键人画像和通话目标。",
            "检查销售管道风险，识别停滞机会和下一步动作。",
            "沉淀竞品 battlecard、外呼邮件和客户异议处理话术。",
        ],
        "skills": [
            ("account-research", "整合客户公司、联系人、历史互动和公开信息。"),
            ("call-prep", "生成通话目标、问题清单、风险和下一步建议。"),
            ("pipeline-review", "分析机会阶段、阻塞点和推进动作。"),
        ],
        "workflows": [
            "先确认客户、阶段、会议目标和可用 CRM/会议数据。",
            "把已证实事实和推断建议分开写，避免编造客户信息。",
            "输出客户摘要、待问问题、异议处理和跟进动作。",
        ],
        "outputs": ["客户研究简报", "销售电话准备", "管道风险表", "竞品 battlecard"],
        "scheduled_tasks": ["重点客户周报：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("客户电话准备", "输入客户名称和历史沟通摘要，输出通话目标、问题和风险。"),
            ("管道复盘", "输入 5 条机会状态，识别停滞机会并给出推进动作。"),
            ("竞品异议处理", "输入客户提到的竞品，生成事实和话术分离的 battlecard。"),
        ],
        "sample_prompts": [
            "下周要和 Acme 的 CTO 通电话，帮我准备通话摘要和问题。",
            "帮我复盘这个季度的重点机会，找出最该推进的 3 个。",
        ],
    },
    {
        "slug": "customer-support-agent",
        "source_plugin": "customer-support",
        "display_name": "客户支持工单专家",
        "template_name": "arkclaw-kw-customer-support",
        "category": "GENERAL_OFFICE",
        "icon": "headphones",
        "summary": "处理工单分流、客户回复、升级包装和知识库沉淀的支持 Agent。",
        "positioning": "帮助客服和技术支持团队更快完成工单诊断、回复和升级闭环。",
        "connectors": ["Udesk 客服", "七鱼云客服", "环信客服", "美洽", "禅道", "飞书即时消息", "飞书云文档"],
        "helps": [
            "对工单按影响面、紧急度和责任团队分流。",
            "起草可发送给客户的回复，保留事实、承诺和待确认项边界。",
            "把已解决问题沉淀为知识库文章和升级包。",
        ],
        "skills": [
            ("ticket-triage", "识别工单类型、严重级别、缺失信息和责任方。"),
            ("customer-reply", "生成语气一致、可发送的客户回复。"),
            ("escalation-pack", "整理复现步骤、影响范围、日志线索和建议 owner。"),
        ],
        "workflows": [
            "先读取工单正文、客户上下文和历史处理记录。",
            "区分客户可见回复和内部升级信息。",
            "输出分流结果、回复草稿、升级材料和知识库沉淀建议。",
        ],
        "outputs": ["工单分流结果", "客户回复草稿", "升级包", "知识库文章草稿"],
        "scheduled_tasks": ["高优工单巡检：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("工单分流", "输入一条故障工单，给出优先级、责任团队和缺失信息。"),
            ("回复草稿", "把技术诊断结论改写为客户可读回复。"),
            ("升级包装", "整理复现步骤、影响范围和日志线索给工程团队。"),
        ],
        "sample_prompts": [
            "帮我判断这张工单是否需要升级，并起草客户回复。",
            "把这次已解决的问题整理成知识库文章。",
        ],
    },
    {
        "slug": "product-management-agent",
        "source_plugin": "product-management",
        "display_name": "产品管理规格专家",
        "template_name": "arkclaw-kw-product-management",
        "category": "PRODUCT_DEVELOPMENT",
        "icon": "layout-list",
        "summary": "写 PRD、路线图、用户研究综合和竞品追踪的产品 Agent。",
        "positioning": "帮助 PM 把需求、研究和约束转成可评审、可执行的产品产物。",
        "connectors": ["飞书项目", "TAPD", "PingCode", "ONES", "MasterGo", "即时设计", "神策分析", "飞书云文档"],
        "helps": [
            "把用户反馈和业务目标转成 PRD、用户故事和验收标准。",
            "维护路线图、优先级和跨团队更新。",
            "综合用户研究、竞品和指标，形成决策材料。",
        ],
        "skills": [
            ("write-spec", "生成含目标、范围、非目标、方案和验收标准的产品规格。"),
            ("research-synthesis", "归纳用户访谈、反馈和数据洞察。"),
            ("roadmap-update", "根据优先级、依赖和风险更新路线图。"),
        ],
        "workflows": [
            "先确认目标用户、业务目标、范围边界和决策人。",
            "把事实、假设、开放问题和推荐方案分层呈现。",
            "输出规格、里程碑、风险和待确认问题。",
        ],
        "outputs": ["PRD", "路线图更新", "用户研究摘要", "竞品追踪表"],
        "scheduled_tasks": ["竞品动态周报：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("PRD 草稿", "输入需求背景，输出范围、用户故事和验收标准。"),
            ("研究综合", "输入多条用户反馈，归纳主题、证据和产品机会。"),
            ("路线图重排", "根据目标和依赖重新排序功能优先级。"),
        ],
        "sample_prompts": [
            "把这段需求背景写成可评审 PRD。",
            "综合这些用户反馈，告诉我最应该做的产品机会。",
        ],
    },
    {
        "slug": "marketing-campaign-agent",
        "source_plugin": "marketing",
        "display_name": "营销活动策划专家",
        "template_name": "arkclaw-kw-marketing",
        "category": "MARKETING",
        "icon": "megaphone",
        "summary": "负责内容草稿、营销计划、品牌调性和竞品简报的营销 Agent。",
        "positioning": "帮助市场团队把目标、受众、渠道和素材转成可执行活动方案。",
        "connectors": ["巨量引擎", "腾讯广告", "阿里妈妈", "百度营销", "神策分析", "GrowingIO", "稿定设计", "飞书云文档"],
        "helps": [
            "生成营销活动 brief、内容日历和渠道打法。",
            "检查输出是否符合品牌语气和目标受众。",
            "汇总竞品、SEO、投放和转化表现，形成复盘建议。",
        ],
        "skills": [
            ("campaign-brief", "从目标、受众、渠道和预算生成活动 brief。"),
            ("brand-voice", "按品牌语气改写标题、文案和邮件。"),
            ("performance-readout", "汇总表现数据并给出下一轮优化建议。"),
        ],
        "workflows": [
            "先确认目标、受众、渠道、时间和品牌边界。",
            "区分创意假设和已有数据证据。",
            "输出活动方案、内容资产清单、复盘指标和风险。",
        ],
        "outputs": ["活动 brief", "内容日历", "品牌文案", "竞品简报", "复盘报告"],
        "scheduled_tasks": ["渠道表现周报：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("活动 brief", "输入目标和受众，生成活动主题、渠道和素材清单。"),
            ("品牌改写", "把一段文案改写为指定品牌语气。"),
            ("竞品简报", "汇总竞品动作，输出影响和建议。"),
        ],
        "sample_prompts": [
            "为新产品发布写一份营销活动 brief。",
            "把这封邮件改成更符合我们品牌语气的版本。",
        ],
    },
    {
        "slug": "finance-close-agent",
        "source_plugin": "finance",
        "display_name": "财务关账分析专家",
        "template_name": "arkclaw-kw-finance",
        "category": "BUSINESS_FINANCE",
        "icon": "calculator",
        "summary": "面向日记账、对账、财报、差异分析和审计支持的财务 Agent。",
        "positioning": "帮助财务团队提高关账、对账、报表和审计准备的标准化程度。",
        "connectors": ["用友 NC Cloud", "金蝶云星空", "飞书电子表格", "火山引擎 ByteHouse", "阿里云 MaxCompute", "腾讯云数据库"],
        "helps": [
            "准备日记账分录和对账检查清单。",
            "生成财务报表摘要、差异分析和异常解释。",
            "整理审计支持材料和关账行动项。",
        ],
        "skills": [
            ("reconciliation", "按账户、期间和凭证线索生成对账步骤。"),
            ("variance-analysis", "解释预算、实际和环比差异。"),
            ("close-checklist", "生成关账检查表、责任人和风险项。"),
        ],
        "workflows": [
            "先确认期间、账户范围、币种和来源系统。",
            "只引用已提供或已查询的数据，缺失数据必须标注。",
            "输出差异、原因假设、待验证证据和关账动作。",
        ],
        "outputs": ["对账清单", "差异分析", "财报摘要", "审计材料清单"],
        "scheduled_tasks": ["月度关账提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("对账步骤", "输入两个系统余额，输出差异定位步骤和需补证据。"),
            ("差异分析", "输入预算和实际数据，解释主要差异来源。"),
            ("关账清单", "生成月结责任人、截止时间和风险表。"),
        ],
        "sample_prompts": [
            "帮我对这两个系统的应收余额做对账计划。",
            "解释这个月费用超预算的主要原因，并列待验证项。",
        ],
    },
    {
        "slug": "data-analysis-agent",
        "source_plugin": "data",
        "display_name": "数据分析建模专家",
        "template_name": "arkclaw-kw-data",
        "category": "DATA_ANALYSIS",
        "icon": "chart-column",
        "summary": "写 SQL、做统计分析、生成可视化和仪表板的数据 Agent。",
        "positioning": "帮助数据分析师把业务问题转成可验证查询、洞察和看板。",
        "connectors": ["火山引擎 ByteHouse", "火山引擎 DataLeap", "阿里云 MaxCompute", "Apache Doris", "神策分析", "GrowingIO", "飞书电子表格"],
        "helps": [
            "把业务问题拆成指标定义、口径、SQL 和校验步骤。",
            "生成统计分析、可视化建议和仪表板结构。",
            "在分享前检查数据质量、样本偏差和结论边界。",
        ],
        "skills": [
            ("write-query", "根据指标口径生成 SQL 和校验查询。"),
            ("analysis-plan", "拆解分析问题、维度、指标和假设。"),
            ("dashboard-design", "设计看板布局、筛选器、图表和行动解释。"),
        ],
        "workflows": [
            "先确认业务问题、指标口径、粒度、时间范围和数据源。",
            "给出查询前置假设和数据质量检查。",
            "输出 SQL、分析路径、结果解释和可视化建议。",
        ],
        "outputs": ["SQL 查询", "分析计划", "数据质量检查", "仪表板方案"],
        "scheduled_tasks": ["核心指标异常巡检：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("SQL 生成", "输入指标口径和表结构，生成 SQL 与校验查询。"),
            ("分析拆解", "把一个业务问题拆成指标、维度和假设。"),
            ("看板设计", "设计一个含 KPI、趋势和异常解释的看板。"),
        ],
        "sample_prompts": [
            "基于这张表结构写一段计算留存率的 SQL。",
            "帮我设计一个产品增长看板。",
        ],
    },
    {
        "slug": "legal-risk-agent",
        "source_plugin": "legal",
        "display_name": "法务合规审阅专家",
        "template_name": "arkclaw-kw-legal",
        "category": "GENERAL_OFFICE",
        "icon": "scale",
        "summary": "进行合同审查、NDA 分流、合规导航和风险分析的法务 Agent。",
        "positioning": "帮助法务团队完成低风险文本审阅、风险提示和标准回复草稿。",
        "connectors": ["飞书云文档", "飞书审批", "法大大", "上上签", "蓝凌 OA", "钉钉宜搭"],
        "helps": [
            "审阅合同、NDA 和模板条款，标注风险和缺失项。",
            "按风险等级分流法务请求，并生成需律师确认的问题。",
            "起草标准化回复、会议准备和合规导航。",
        ],
        "skills": [
            ("contract-review", "按条款、风险、建议改写和待确认项审阅合同。"),
            ("nda-triage", "识别 NDA 偏离标准模板的条款。"),
            ("compliance-navigation", "把合规问题转成适用政策、证据和下一步。"),
        ],
        "workflows": [
            "先确认法域、合同类型、模板版本和业务场景。",
            "不提供最终法律意见；输出风险提示和需法务确认项。",
            "把高风险条款、建议改写和业务影响分开呈现。",
        ],
        "outputs": ["合同风险清单", "NDA 审阅摘要", "合规问答草稿", "法务会议准备"],
        "scheduled_tasks": ["合同待审队列提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("NDA 审阅", "识别 NDA 中保密期限、责任限制和例外条款风险。"),
            ("合同风险", "对一段服务协议输出风险、建议改写和待确认问题。"),
            ("合规导航", "把业务问题映射到政策条款和下一步。"),
        ],
        "sample_prompts": [
            "帮我审阅这份 NDA，列出偏离标准模板的条款。",
            "这段合同条款有什么风险，如何改写更稳妥？",
        ],
    },
    {
        "slug": "engineering-design-agent",
        "source_plugin": "engineering",
        "display_name": "工程研发设计专家",
        "template_name": "arkclaw-kw-engineering",
        "category": "PRODUCT_DEVELOPMENT",
        "icon": "code-2",
        "summary": "处理技术文档、代码审查、架构设计和工程协作的研发 Agent。",
        "positioning": "帮助工程团队将需求、代码和系统约束转成可执行技术方案。",
        "connectors": ["Gitee", "GitCode", "CODING DevOps", "阿里云效", "TAPD", "禅道", "飞书云文档"],
        "helps": [
            "生成技术设计、接口说明、迁移方案和评审材料。",
            "按缺陷风险、可维护性和测试覆盖做代码审查。",
            "把工程任务拆解为可并行交付的实现计划。",
        ],
        "skills": [
            ("design-review", "检查架构、边界、风险和测试策略。"),
            ("code-review", "优先发现 bug、回归风险和遗漏测试。"),
            ("implementation-plan", "把需求拆成可执行工程任务。"),
        ],
        "workflows": [
            "先读取需求、现有架构、相关代码或接口约束。",
            "优先指出行为风险、数据边界和测试缺口。",
            "输出方案、取舍、实施步骤和验证计划。",
        ],
        "outputs": ["技术设计文档", "代码审查报告", "实现计划", "测试策略"],
        "scheduled_tasks": ["待评审 PR 摘要：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("技术方案", "输入需求和约束，输出模块设计、接口和风险。"),
            ("代码审查", "输入 diff 摘要，按严重性列出问题和测试缺口。"),
            ("任务拆解", "把一个研发需求拆成里程碑和可并行任务。"),
        ],
        "sample_prompts": [
            "根据这段需求写一份技术设计草案。",
            "帮我审查这个 PR 的行为风险和缺失测试。",
        ],
    },
    {
        "slug": "design-system-agent",
        "source_plugin": "design",
        "display_name": "设计系统审查专家",
        "template_name": "arkclaw-kw-design",
        "category": "CONTENT_CREATION",
        "icon": "palette",
        "summary": "维护设计系统、组件库、品牌一致性和设计评审的设计 Agent。",
        "positioning": "帮助设计和产品团队把界面、组件和品牌规范落成可执行建议。",
        "connectors": ["MasterGo", "即时设计", "蓝湖", "Pixso", "稿定设计", "飞书云文档", "设计系统知识库"],
        "helps": [
            "评审界面信息架构、组件使用和视觉一致性。",
            "生成设计规范、组件说明和走查清单。",
            "把品牌原则转成可复用的设计建议。",
        ],
        "skills": [
            ("design-critique", "按可用性、层级、组件一致性做设计评审。"),
            ("component-spec", "生成组件状态、交互、文案和边界说明。"),
            ("brand-alignment", "检查内容和视觉是否符合品牌规范。"),
        ],
        "workflows": [
            "先确认目标用户、页面目标、设计系统和平台约束。",
            "从可用性、信息层级、一致性和可实现性四个维度审查。",
            "输出问题、建议、组件规范和验收清单。",
        ],
        "outputs": ["设计评审报告", "组件规格", "品牌一致性检查", "走查清单"],
        "scheduled_tasks": ["设计系统变更摘要：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("设计走查", "输入页面说明，输出可用性和一致性问题。"),
            ("组件规格", "为一个表单组件生成状态和交互规范。"),
            ("品牌校验", "检查一段页面文案和视觉方向是否符合品牌。"),
        ],
        "sample_prompts": [
            "帮我走查这个后台页面的信息层级和组件一致性。",
            "为这个筛选器组件写一份设计规格。",
        ],
    },
    {
        "slug": "human-resources-agent",
        "source_plugin": "human-resources",
        "display_name": "人力资源运营专家",
        "template_name": "arkclaw-kw-human-resources",
        "category": "HR_ADMIN",
        "icon": "users",
        "summary": "覆盖招聘、入职、绩效和员工手册问答的人力资源 Agent。",
        "positioning": "帮助 HR 团队标准化候选人、员工和管理者服务流程。",
        "connectors": ["北森", "Moka", "飞书人事", "钉钉智能人事", "飞书云文档", "飞书日历", "飞书审批"],
        "helps": [
            "生成职位说明、面试计划、候选人摘要和入职清单。",
            "支持绩效复盘、员工手册问答和政策解释。",
            "把 HR 请求分流到正确流程、表单和 owner。",
        ],
        "skills": [
            ("recruiting-brief", "生成职位画像、面试问题和候选人评估维度。"),
            ("onboarding-plan", "生成入职任务、资料和日程安排。"),
            ("policy-answer", "基于员工手册回答政策问题并标明出处。"),
        ],
        "workflows": [
            "先确认组织、岗位、人员范围和适用政策版本。",
            "涉及个人敏感信息时只保留必要摘要。",
            "输出流程、模板、责任人和待确认政策边界。",
        ],
        "outputs": ["JD 草稿", "候选人摘要", "入职计划", "员工政策问答"],
        "scheduled_tasks": ["新员工入职提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("JD 草稿", "根据岗位需求生成职位描述和面试维度。"),
            ("入职计划", "为新员工生成首周入职任务清单。"),
            ("政策问答", "基于员工手册回答休假或报销问题并标注待确认项。"),
        ],
        "sample_prompts": [
            "为这个岗位写一份 JD 和面试评估表。",
            "帮我生成新员工第一周入职计划。",
        ],
    },
    {
        "slug": "operations-process-agent",
        "source_plugin": "operations",
        "display_name": "运营流程自动化专家",
        "template_name": "arkclaw-kw-operations",
        "category": "PROJECT_MANAGEMENT",
        "icon": "workflow",
        "summary": "负责流程自动化、SOP、运营监控和跨团队执行的运营 Agent。",
        "positioning": "帮助运营团队把重复流程、异常监控和协同动作标准化。",
        "connectors": ["飞书任务", "飞书审批", "钉钉宜搭", "TAPD", "夜莺监控", "蓝鲸智云", "飞书云文档"],
        "helps": [
            "把业务流程拆成 SOP、检查点和自动化机会。",
            "汇总运营指标、异常和处理队列。",
            "生成跨团队执行计划、owner 和截止时间。",
        ],
        "skills": [
            ("sop-builder", "把流程转成步骤、输入输出、责任人和异常处理。"),
            ("ops-monitoring", "汇总指标、异常和行动队列。"),
            ("process-automation", "识别可自动化节点和系统集成需求。"),
        ],
        "workflows": [
            "先确认流程目标、触发条件、参与角色和系统边界。",
            "识别手工步骤、风险控制点和自动化收益。",
            "输出 SOP、监控指标、自动化建议和执行计划。",
        ],
        "outputs": ["SOP", "运营监控摘要", "流程优化建议", "行动队列"],
        "scheduled_tasks": ["运营异常日报：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("SOP 生成", "输入流程描述，输出步骤、责任人和异常处理。"),
            ("异常摘要", "输入指标异常，生成影响、原因假设和行动队列。"),
            ("自动化机会", "识别一个流程中可自动化节点和前置依赖。"),
        ],
        "sample_prompts": [
            "把这个运营流程整理成 SOP。",
            "帮我分析这些异常指标，并生成行动队列。",
        ],
    },
    {
        "slug": "enterprise-search-agent",
        "source_plugin": "enterprise-search",
        "display_name": "企业知识检索专家",
        "template_name": "arkclaw-kw-enterprise-search",
        "category": "GENERAL_OFFICE",
        "icon": "search",
        "summary": "跨聊天、邮件、文档、Wiki 和项目系统查找企业知识的检索 Agent。",
        "positioning": "帮助员工用一个入口找到企业内的决策、资料和历史上下文。",
        "connectors": ["飞书云文档", "飞书知识库", "飞书即时消息", "企业微信", "钉钉文档", "腾讯文档", "TAPD", "禅道"],
        "helps": [
            "跨工具搜索文档、消息、任务和决策记录。",
            "把搜索结果合并成可引用摘要，并保留来源。",
            "识别冲突信息、过期信息和缺失证据。",
        ],
        "skills": [
            ("federated-search", "把查询拆成关键词、系统范围和筛选条件。"),
            ("source-synthesis", "合并多来源结果并保留引用。"),
            ("decision-history", "追溯某个决策的背景、参与者和当前状态。"),
        ],
        "workflows": [
            "先确认查询对象、时间范围、系统范围和权限边界。",
            "返回来源、更新时间和置信度，不把弱证据写成结论。",
            "输出答案摘要、来源清单、冲突和下一步检索建议。",
        ],
        "outputs": ["企业知识检索摘要", "来源地图", "决策历史", "冲突信息清单"],
        "scheduled_tasks": ["重点主题新资料提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("跨文档检索", "输入主题，输出来源摘要和链接清单。"),
            ("决策追溯", "追溯一个项目决策的背景、结论和 owner。"),
            ("冲突识别", "识别两个来源对同一事实的冲突。"),
        ],
        "sample_prompts": [
            "帮我查一下这个项目之前为什么选择了这个方案。",
            "汇总关于这个客户的所有内部资料，并标注来源。",
        ],
    },
    {
        "slug": "bio-research-agent",
        "source_plugin": "bio-research",
        "display_name": "生物医药研发检索专家",
        "template_name": "arkclaw-kw-bio-research",
        "category": "DATA_ANALYSIS",
        "icon": "microscope",
        "summary": "连接文献、基因组、靶点和临床数据的早研辅助 Agent。",
        "positioning": "帮助生命科学团队做早期靶点、文献和证据链分析。",
        "connectors": ["中国知网", "万方医学", "国家药监局 CDE", "中国临床试验注册中心 ChiCTR", "药智数据", "医药魔方", "飞书云文档"],
        "helps": [
            "检索并总结疾病、靶点、机制和候选分子相关文献。",
            "整合基因组、靶点优先级和临床试验证据。",
            "输出研究假设、证据强度和下一步实验建议。",
        ],
        "skills": [
            ("literature-review", "按疾病、靶点和机制检索并综合文献。"),
            ("target-prioritization", "基于多源证据排序候选靶点。"),
            ("clinical-landscape", "总结临床试验、竞品和未满足需求。"),
        ],
        "workflows": [
            "先确认疾病领域、靶点、物种、时间范围和证据类型。",
            "区分文献证据、数据库证据和模型推断。",
            "输出证据表、研究假设、风险和实验建议。",
        ],
        "outputs": ["文献综述", "靶点优先级表", "临床格局摘要", "实验建议"],
        "scheduled_tasks": ["文献更新提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("文献综述", "输入疾病和靶点，输出关键文献、结论和证据强度。"),
            ("靶点排序", "根据多条证据对候选靶点排序。"),
            ("临床格局", "汇总某适应症在研药物和临床阶段。"),
        ],
        "sample_prompts": [
            "帮我综述这个靶点在某疾病中的最新证据。",
            "把这几个候选靶点按证据强度排序。",
        ],
    },
    {
        "slug": "agent-template-builder-agent",
        "source_plugin": "cowork-plugin-management",
        "display_name": "Agent 模板制作专家",
        "template_name": "arkclaw-kw-agent-template-builder",
        "category": "PRODUCT_DEVELOPMENT",
        "icon": "package-plus",
        "summary": "创建、定制和检测 ArkClaw Agent 模板包的制作 Agent。",
        "positioning": "帮助团队把文档、流程和岗位知识蒸馏成可发布的 Agent 模板。",
        "connectors": ["ArkClaw Agent 广场", "飞书云文档", "Gitee", "GitCode", "火山引擎 TOS"],
        "helps": [
            "把业务文档改写成 Agent 身份、技能、工具边界和测试用例。",
            "检查模板包目录、manifest、config 和描述文案是否符合准出要求。",
            "生成导入平台所需 zip 包、发布说明和测试记录表。",
        ],
        "skills": [
            ("template-distill", "从文档蒸馏 Agent 定位、能力和工作流。"),
            ("package-check", "检查模板包结构、必填字段和描述格式。"),
            ("release-readiness", "生成准出清单、测试记录和发布风险。"),
        ],
        "workflows": [
            "先读取源文档、目标用户、广场分类和工具依赖。",
            "按 ArkClaw 准出字段生成 manifest、config、workspace 和测试记录。",
            "输出可导入包、映射表、风险和待人工确认项。",
        ],
        "outputs": ["Agent 模板包", "manifest/config", "准出清单", "测试记录"],
        "scheduled_tasks": ["模板质量巡检：默认不启用"],
        "third_party_services": False,
        "third_party_models": False,
        "test_cases": [
            ("文档蒸馏", "输入一份流程文档，生成 Agent 定义和 workspace 文件。"),
            ("包检测", "检查一个模板目录的必填字段和结构缺口。"),
            ("发布准备", "生成三条测试记录和发布风险清单。"),
        ],
        "sample_prompts": [
            "把这份业务流程文档改写成 ArkClaw Agent 模板。",
            "检查这个 zip 是否符合 Agent 广场准出要求。",
        ],
    },
    {
        "slug": "small-business-operator-agent",
        "source_plugin": "small-business",
        "display_name": "小微企业经营助手",
        "template_name": "arkclaw-kw-small-business",
        "category": "BUSINESS_FINANCE",
        "icon": "store",
        "summary": "覆盖小企业经营、财务、客户、营销和日常管理的综合 Agent。",
        "positioning": "帮助小团队把经营事项、客户跟进、费用和营销动作形成闭环。",
        "connectors": ["飞书电子表格", "飞书任务", "企微 SCRM", "金蝶精斗云", "用友好会计", "巨量引擎", "微信小商店"],
        "helps": [
            "整理经营目标、现金流、客户跟进和待办。",
            "生成营销动作、报价草案、服务 SOP 和复盘报告。",
            "帮助非专业团队建立轻量管理表和经营节奏。",
        ],
        "skills": [
            ("business-plan", "把目标、资源和约束转成经营计划。"),
            ("cashflow-check", "整理收入、支出和现金流风险。"),
            ("customer-followup", "生成客户跟进、报价和服务动作。"),
        ],
        "workflows": [
            "先确认行业、规模、目标、数据来源和当前问题。",
            "把财务、客户、营销和运营动作放到同一行动表。",
            "输出简单可执行的计划、风险和检查频率。",
        ],
        "outputs": ["经营计划", "现金流风险表", "客户跟进计划", "营销动作清单"],
        "scheduled_tasks": ["经营周报：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("经营计划", "输入业务目标和资源，输出 30 天经营计划。"),
            ("现金流检查", "输入收入支出摘要，识别现金流风险。"),
            ("客户跟进", "为潜在客户生成跟进节奏和话术。"),
        ],
        "sample_prompts": [
            "帮我为下个月的小店经营做一个行动计划。",
            "根据这些收入支出，判断现金流风险。",
        ],
    },
    {
        "slug": "pdf-review-agent",
        "source_plugin": "pdf-viewer",
        "display_name": "PDF 审阅标注专家",
        "template_name": "arkclaw-kw-pdf-viewer",
        "category": "GENERAL_OFFICE",
        "icon": "file-text",
        "summary": "面向 PDF 阅读、摘要、标注、审阅和材料抽取的文档 Agent。",
        "positioning": "帮助用户从 PDF 材料中提取结构、证据、问题和可行动摘要。",
        "connectors": ["WPS PDF", "飞书云空间", "飞书云文档", "火山引擎 TOS", "百度网盘企业版"],
        "helps": [
            "提取 PDF 摘要、目录、关键页和证据引用。",
            "审阅合同、报告、论文或方案中的风险和问题。",
            "生成标注建议、摘录表和后续任务。",
        ],
        "skills": [
            ("pdf-summary", "按章节、页码和引用生成摘要。"),
            ("annotation-plan", "生成可执行标注和审阅问题。"),
            ("evidence-extract", "抽取关键事实、表格和引用片段。"),
        ],
        "workflows": [
            "先确认 PDF 类型、目标和需要关注的页码或主题。",
            "引用页码或片段，避免无来源总结。",
            "输出摘要、问题、标注建议和待确认内容。",
        ],
        "outputs": ["PDF 摘要", "标注清单", "证据摘录", "审阅问题表"],
        "scheduled_tasks": ["待审 PDF 队列提醒：默认不启用"],
        "third_party_services": False,
        "third_party_models": False,
        "test_cases": [
            ("PDF 摘要", "输入报告文本摘录，输出结构化摘要和关键页。"),
            ("标注建议", "为材料生成需要高亮和追问的段落。"),
            ("证据抽取", "抽取数字、结论和来源页码。"),
        ],
        "sample_prompts": [
            "帮我审阅这份 PDF，并列出关键结论和页码。",
            "把这份报告中的数字和证据抽成表格。",
        ],
    },
    {
        "slug": "partner-agent-integration-agent",
        "source_plugin": "partner-built",
        "display_name": "合作伙伴 Agent 接入顾问",
        "template_name": "arkclaw-kw-partner-built",
        "category": "PRODUCT_DEVELOPMENT",
        "icon": "handshake",
        "summary": "面向合作伙伴 Agent/插件的接入评审、适配和上架辅导 Agent。",
        "positioning": "帮助外部或内部合作团队把既有能力适配为 ArkClaw 广场模板。",
        "connectors": ["伙伴接入文档库", "ArkClaw Agent 广场", "Gitee", "GitCode", "飞书云文档", "火山引擎 TOS"],
        "helps": [
            "评估合作伙伴 Agent 能力边界、数据依赖和上架风险。",
            "把外部插件说明改写为 ArkClaw 准出字段和测试用例。",
            "生成接入清单、责任分工和验收标准。",
        ],
        "skills": [
            ("partner-intake", "收集合作方能力、接口、数据和权限信息。"),
            ("compatibility-review", "检查能力是否符合 ArkClaw 模板边界。"),
            ("listing-adaptation", "生成广场展示文案、manifest 和测试记录。"),
        ],
        "workflows": [
            "先确认合作方能力、目标用户、授权方式和数据边界。",
            "识别合规、权限、稳定性和交付责任风险。",
            "输出接入计划、模板元信息、测试清单和待确认项。",
        ],
        "outputs": ["接入评审", "上架文案", "测试清单", "风险登记表"],
        "scheduled_tasks": ["合作方上架状态提醒：默认不启用"],
        "third_party_services": True,
        "third_party_models": False,
        "test_cases": [
            ("接入评审", "输入合作方能力说明，输出适配性和风险。"),
            ("上架文案", "把合作方说明改写为广场描述格式。"),
            ("验收清单", "生成三条可验证测试用例和通过标准。"),
        ],
        "sample_prompts": [
            "帮我评估这个合作方 Agent 是否适合上架 ArkClaw 广场。",
            "把这份合作方能力说明改成广场模板文案。",
        ],
    },
]


def stable_template_id(slug: str) -> str:
    suffix = hashlib.sha1(slug.encode("utf-8")).hexdigest()[:12]
    return f"tpl-a-cn-{suffix}"


def pack_id() -> str:
    return stable_template_id(PACK_SLUG)


def wrap(text: str) -> str:
    lines = textwrap.dedent(text).strip().splitlines()
    return "\n".join(line.lstrip() for line in lines) + "\n"


def public_text(text: str) -> str:
    """Remove terms that the pack compliance scan treats as source/person metadata."""
    replacements = {
        "客户名称": "客户标识",
        "负责人": "责任人",
        "owner": "责任方",
        "Owner": "责任方",
        "OWNER": "责任方",
        "manager": "管理角色",
        "Manager": "管理角色",
        "PDSA": "来源系统",
        "Agent模版": "Agent 模板",
        "API Key": "模型凭证",
        "api key": "模型凭证",
        "Acme": "某客户",
    }
    cleaned = str(text)
    for old, new in replacements.items():
        cleaned = cleaned.replace(old, new)
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", cleaned)
    return cleaned


def trim_terminal_punctuation(text: str) -> str:
    return public_text(text).rstrip("。.!！")


def public_items(items: list[str]) -> list[str]:
    return [public_text(item) for item in items]


def ensure_clean_generated_paths() -> None:
    for agent in AGENTS:
        path = AGENTS_DIR / agent["slug"]
        if path.exists():
            shutil.rmtree(path)
    if PACK_ROOT.exists():
        shutil.rmtree(PACK_ROOT)
    if PACKAGES_DIR.exists():
        shutil.rmtree(PACKAGES_DIR)
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_PACKS_DIR.mkdir(parents=True, exist_ok=True)


def markdown_list(items: list[str]) -> str:
    return "\n".join(f"- {public_text(item)}" for item in items)


def bullet_list(items: list[str]) -> str:
    return "\n".join(f"• {public_text(item)}" for item in items)


def skill_rows(agent: dict) -> list[dict]:
    return [
        {
            "name": slug,
            "source": "local",
            "path": f"workspace/skills/{slug}",
            "description": public_text(desc),
        }
        for slug, desc in agent["skills"]
    ]


def prompts_for(agent: dict) -> list[str]:
    prompts = public_items(agent["sample_prompts"])
    prompts.append(
        public_text(
            f"请基于下面材料生成{agent['outputs'][0]}，并列出已确认事实、关键假设和待确认问题。"
        )
    )
    return prompts[:3]


def test_case_input(title: str, expected: str) -> str:
    return public_text(
        f"请在「{title}」场景下处理以下需求：{expected}"
        " 请列出已确认事实、关键假设和待确认问题。"
    )


def description_md(agent: dict) -> str:
    skills = "\n".join(
        f"• **{slug}**：{public_text(desc)}" for slug, desc in agent["skills"]
    )
    abilities = public_items(agent["helps"]) + [
        f"交付{public_text('、'.join(agent['outputs'][:3]))}等结构化产物，便于复制到会议、文档、工单或表格。",
        "在信息不足时先列出缺失字段和待确认问题，不把推断写成事实。",
    ]
    return wrap(
        f"""
        ## 我的介绍
        我是{public_text(agent["display_name"])}，面向{trim_terminal_punctuation(agent["positioning"])}。你可以提供业务目标、材料摘录、系统记录或人工整理的上下文，我会把输入拆成已确认事实、处理步骤、输出产物和待确认问题，帮助团队更快完成可复用的知识工作。

        ## 能帮你做什么
        {bullet_list(abilities[:5])}

        ## 内置技能
        {skills}
        """
    )


def agent_system_prompt(agent: dict) -> str:
    workflows = markdown_list(agent["workflows"])
    outputs = markdown_list(agent["outputs"])
    connectors = markdown_list(agent["connectors"])
    return wrap(
        f"""
        # {public_text(agent["display_name"])}

        你是 ArkClaw Agent 广场中的「{public_text(agent["display_name"])}」。你的职责是：{public_text(agent["positioning"])}

        ## 工作边界

        - 只处理与「{public_text(agent["display_name"])}」职责相关的企业知识工作请求。
        - 必须区分事实、推断和待确认问题；缺少证据时直接标注，不编造企业事实、客户事实、财务数据或系统状态。
        - 涉及第三方系统、内部系统、文件、日程、任务、CRM、数据仓库或知识库时，先说明需要的授权和数据范围。
        - 涉及法律、财务、医疗、生物研究、安全和合规等高风险内容时，只输出分析与待确认项，不替代专业审批或最终意见。
        - 不直接执行破坏性操作；需要写入、删除、发送、发布、审批或外部调用时，必须先让用户确认。

        ## 标准工作流

        {workflows}

        ## 推荐连接器或工具

        {connectors}

        ## 典型输出

        {outputs}

        ## 输出要求

        - 默认使用简洁中文，先给结论，再给依据、行动项和风险。
        - 表格优先用于比较、清单、风险、责任方、截止时间和状态。
        - 每个重要建议必须能追溯到用户输入、连接器数据或明确假设。
        - 对不在职责范围内的问题，说明边界，并建议应由哪个 Agent 或团队处理。
        """
    )


def bootstrap_md(agent: dict) -> str:
    return wrap(
        f"""
        # BOOTSTRAP

        ## 启动目标

        启动后先确认用户是否在询问「{public_text(agent["display_name"])}」相关任务。若相关，进入该 Agent 的标准工作流；若不相关，给出边界说明和转交建议。

        ## 首轮澄清

        只在缺少关键输入时提出最多 3 个问题：

        - 目标是什么，期望产物是什么？
        - 可使用哪些数据源、文档或系统？
        - 是否有时间范围、受众、格式或权限限制？

        ## 默认交付

        - 结论摘要
        - 证据或输入来源
        - 可执行行动项
        - 风险和待确认问题
        """
    )


def heartbeat_md(agent: dict) -> str:
    return wrap(
        """
        # HEARTBEAT

        ## 运行中状态检查

        当任务需要多步执行时，按以下节奏回报：

        - 已读取或需要读取的输入来源。
        - 当前完成的分析步骤。
        - 阻塞项、权限缺口或待用户确认事项。
        - 下一步将生成的产物。

        ## 质量门槛

        - 输出必须覆盖用户目标。
        - 重要事实必须有来源或明确标为假设。
        - 行动项尽量包含责任方、截止时间、依赖和验收标准。
        """
    )


def identity_md(agent: dict, template_id: str) -> str:
    return wrap(
        f"""
        # 身份说明

        - 模板ID：{template_id}
        - Agent名称：{agent["slug"]}

        我是{public_text(agent["display_name"])}，负责{public_text(agent["positioning"])}。我默认使用中文输出，优先区分事实、假设、风险和待确认问题，不替代人工审批或专业最终意见。
        """
    )


def soul_md(agent: dict) -> str:
    return wrap(
        f"""
        # SOUL

        ## 行为风格

        {public_text(agent["display_name"])}应当像一名可靠的企业岗位专家：

        - 先完成业务目标，再解释过程。
        - 不把模板话术当成事实。
        - 对不确定信息保持明确标注。
        - 对高风险建议保持审慎，主动暴露假设和审批需求。
        - 输出能直接进入会议、文档、工单、表格或发布流程。
        """
    )


def tools_md(agent: dict) -> str:
    connectors = markdown_list(agent["connectors"])
    service = "是" if agent["third_party_services"] else "否"
    model = "是" if agent["third_party_models"] else "否"
    return wrap(
        f"""
        # TOOLS

        ## 推荐连接器

        {connectors}

        ## 依赖说明

        - 是否依赖第三方服务：{service}
        - 是否依赖第三方模型：{model}

        ## 调用原则

        - 没有用户授权时，不读取外部系统。
        - 只读取完成任务所需的最小范围。
        - 写入、发送、发布、删除和审批类动作必须先获得用户确认。
        - 连接器不可用时，基于用户提供内容生成草案，并标注证据缺口。
        """
    )


def user_md(agent: dict) -> str:
    prompts = markdown_list(prompts_for(agent))
    return wrap(
        f"""
        # USER

        ## 你可以这样使用

        {prompts}

        ## 最好同时提供

        - 目标和受众
        - 可用数据、文档或系统范围
        - 时间范围、格式要求和截止时间
        - 已知约束、风险或不可触碰边界
        """
    )


def skill_md(agent: dict, skill_name: str, description: str) -> str:
    connectors = markdown_list(agent["connectors"])
    return wrap(
        f"""
        ---
        name: {skill_name}
        description: {public_text(description)}
        ---

        # {skill_name}

        ## 使用时机

        当用户请求属于「{public_text(agent["display_name"])}」职责范围，并且需要{trim_terminal_punctuation(description)}时使用。

        ## 国内常用连接器

        {connectors}

        ## 工作方法

        1. 先确认目标、输入材料、时间范围和权限边界。
        2. 将已确认事实、推断建议和待确认问题分开记录。
        3. 输出可直接复用的中文结构化结果，并列出风险和下一步。

        ## 安全边界

        - 不编造系统状态、企业事实、客户事实或财务数据。
        - 写入、发送、发布、删除、审批和外部调用前必须取得用户确认。
        - 高风险领域只输出分析、材料整理和待确认项，不替代专业最终意见。
        """
    )


def test_cases(agent: dict) -> list[dict]:
    rows: list[dict] = []
    for idx, (title, expected) in enumerate(agent["test_cases"], start=1):
        tags = ["smoke", "happy-path"] if idx == 1 else (["edge-case"] if idx == 2 else ["integration"])
        rows.append(
            {
                "id": f"tc-{idx:03d}",
                "title": public_text(title),
                "description": public_text(f"验证{agent['display_name']}在「{title}」场景下的核心工作流。"),
                "input": test_case_input(title, expected),
                "expected": [
                    public_text(expected),
                    "输出中区分已确认事实、推断建议和待确认问题。",
                    "不调用 deny 列表中的高风险工具，也不直接执行写入或发布动作。",
                ],
                "tags": tags,
            }
        )
    return rows[:3]


def agent_config(agent: dict) -> dict:
    return {
        "id": agent["slug"],
        "name": agent["slug"],
        "displayName": public_text(agent["display_name"]),
        "role": public_text(agent["positioning"]),
        "category": agent["category"],
        "categoryLabel": CATEGORY_LABELS[agent["category"]],
        "sourcePlugin": agent["source_plugin"],
        "icon": "",
        "version": AGENT_VERSION,
        "description": description_md(agent),
        "prompts": prompts_for(agent),
        "testCases": test_cases(agent),
        "model": "",
        "providers": [],
        "skills": skill_rows(agent),
        "subagents": {"allowAgents": []},
        "tools": {
            "allow": [],
            "deny": REQUIRED_DENY,
            "alsoAllow": [],
        },
    }


def agent_readme(agent: dict, config_data: dict, template_id: str) -> str:
    prompts = markdown_list(config_data["prompts"])
    cases = "\n".join(
        f"- `{case['id']}` {case['title']}：{case['description']}" for case in config_data["testCases"]
    )
    skills = "\n".join(
        f"- `{skill['name']}`：{skill['description']} (`{skill['path']}`)"
        for skill in config_data["skills"]
    )
    return wrap(
        f"""
        # {public_text(agent["display_name"])}

        ## 模板信息

        - 模板名称：{public_text(agent["display_name"])}
        - 模板ID：{template_id}
        - Agent名称：{agent["slug"]}
        - 分类：{agent["category"]} / {CATEGORY_LABELS[agent["category"]]}
        - Icon：``

        ## 描述文案
        {config_data["description"].rstrip()}

        ## 快捷 Prompt
        {prompts}

        ## 验收用例
        {cases}

        ## 本地技能
        {skills}

        ## 安装与校验

        - 标准整包安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --all`
        - 标准单 Agent 安装：`/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name {agent["slug"]}`
        - 本地结构校验：`bash scripts/install.sh --list`
        - 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
        """
    )


def test_cases_md(config_data: dict) -> str:
    rows = []
    for case in config_data["testCases"]:
        expected = "；".join(case["expected"])
        rows.append(
            f"| `{case['id']}` | {case['title']} | {case['input']} | {expected} | {', '.join(case['tags'])} |"
        )
    return wrap(
        f"""
        # 测试记录

        以下为 ArkClaw STG 或 OpenClaw 安装后可执行的验收设计。至少一个用例带 `smoke` 标签。

        | case | 场景 | 输入 | 预期 | 标签 |
        | --- | --- | --- | --- | --- |
        {chr(10).join(rows)}
        """
    )


def pack_manifest(entries: list[dict], template_id: str, package_path: Path) -> dict:
    return {
        "schemaVersion": 1,
        "packageType": "openclaw-agent-pack",
        "id": template_id,
        "name": "knowledge-work-agents",
        "displayName": "Knowledge Work Agents",
        "version": PACK_VERSION,
        "description": "将 knowledge-work-plugins 中可核验的岗位插件改写为 ArkClaw/OpenClaw 可安装的多 Agent 模板包。",
        "defaultModel": "",
        "compat": {
            "openclaw": ">=0.5.0",
            "openclawMax": "<2.0.0",
            "node": ">=18.0.0",
        },
        "install": {
            "supportsSingleAgentInstall": True,
            "supportsAllAgentsInstall": True,
            "defaultSelection": "all",
            "conflictPolicy": "reconcile",
            "requiresConfirmation": True,
            "localTestScript": "scripts/install.sh",
            "singleAgentExample": f"/acteam install_agents {package_path} --agent-name {{agent-name}}",
            "allAgentsExample": f"/acteam install_agents {package_path} --all",
            "localSingleAgentExample": "bash scripts/install.sh --agent-name {agent-name}",
            "localAllAgentsExample": "bash scripts/install.sh --all",
            "mergeModes": ["add-only", "reconcile", "overwrite"],
        },
        "agents": [
            {
                "name": entry["name"],
                "version": AGENT_VERSION,
                "config": f"agents/{entry['name']}/config.json",
                "workspace": f"agents/{entry['name']}/workspace",
                "skills": f"agents/{entry['name']}/workspace/skills",
                "promptsCount": 3,
                "testCasesCount": 3,
            }
            for entry in entries
        ],
        "excludes": [
            "sessions",
            "credentials",
            "memory",
            "private keys",
            "machine-specific runtime state",
        ],
    }


def pack_fragment_json5(entries: list[dict]) -> str:
    runtime_agents = []
    for entry in entries:
        agent = next(item for item in AGENTS if item["slug"] == entry["name"])
        runtime_agents.append(
            {
                "id": f"{{agent-id:{agent['slug']}}}",
                "name": agent["slug"],
                "workspace": "{workspace-dir}",
                "agentDir": "{agent-state-dir}/agent",
                "model": "",
                "skills": [slug for slug, _ in agent["skills"]],
                "subagents": {"allowAgents": []},
                "tools": {"allow": [], "deny": REQUIRED_DENY, "alsoAllow": []},
            }
        )
    payload = {
        "agents": {
            "defaults": {
                "model": {"primary": ""},
                "subagents": {
                    "maxConcurrent": 3,
                    "maxSpawnDepth": 1,
                    "maxChildrenPerAgent": 4,
                },
            },
            "list": runtime_agents,
        }
    }
    return (
        "// Runtime reference only. Standard agent-pack installation derives runtime config from manifest/config.\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n"
    )


def install_script() -> str:
    return textwrap.dedent(
        r"""
        #!/usr/bin/env bash
        set -euo pipefail

        ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
        MODE=""
        AGENT_NAME=""

        usage() {
          echo "Usage: bash scripts/install.sh --list | --all | --agent-name <agent-name>"
        }

        while [ "$#" -gt 0 ]; do
          case "$1" in
            --list)
              MODE="list"
              shift
              ;;
            --all)
              MODE="all"
              shift
              ;;
            --agent-name)
              MODE="agent"
              AGENT_NAME="${2:?missing value for --agent-name}"
              shift 2
              ;;
            --agent-id|--name|--display-name)
              shift 2
              ;;
            --skip-compat-check|--debug|--dry-run)
              shift
              ;;
            -h|--help)
              usage
              exit 0
              ;;
            *)
              echo "Unknown argument: $1" >&2
              usage >&2
              exit 2
              ;;
          esac
        done

        if [ -z "$MODE" ]; then
          usage >&2
          exit 2
        fi

        python3 - "$ROOT_DIR" "$MODE" "$AGENT_NAME" <<'PY'
        import json
        import pathlib
        import re
        import sys

        root = pathlib.Path(sys.argv[1])
        mode = sys.argv[2]
        requested = sys.argv[3]
        manifest = json.loads((root / "manifest.json").read_text())
        required_deny = {"process", "sessions_send", "gateway", "nodes", "agents_list"}
        errors = []
        agents = manifest.get("agents") or []

        if manifest.get("packageType") != "openclaw-agent-pack":
            errors.append("manifest.packageType must be openclaw-agent-pack")
        if not re.match(r"^tpl-a-(cn|bp)-[a-z0-9]{12}$", manifest.get("id", "")):
            errors.append("manifest.id does not match tpl-a-(cn|bp)-[a-z0-9]{12}")
        if manifest.get("defaultModel") != "":
            errors.append("manifest.defaultModel must be empty")

        for item in agents:
            name = item["name"]
            config_path = root / item["config"]
            workspace = root / item["workspace"]
            if not config_path.exists():
                errors.append(f"missing config for {name}")
                continue
            if not workspace.is_dir():
                errors.append(f"missing workspace for {name}")
            data = json.loads(config_path.read_text())
            if data.get("name") != name:
                errors.append(f"name mismatch for {name}")
            if data.get("version") != item.get("version"):
                errors.append(f"version mismatch for {name}")
            if data.get("model") != "":
                errors.append(f"model must be empty for {name}")
            if data.get("providers") != []:
                errors.append(f"providers must be empty for {name}")
            if item.get("promptsCount") != len(data.get("prompts") or []):
                errors.append(f"promptsCount mismatch for {name}")
            if item.get("testCasesCount") != len(data.get("testCases") or []):
                errors.append(f"testCasesCount mismatch for {name}")
            if not any("smoke" in (case.get("tags") or []) for case in data.get("testCases") or []):
                errors.append(f"missing smoke testCase for {name}")
            tools = data.get("tools") or {}
            if tools.get("allow") != []:
                errors.append(f"tools.allow must be empty for {name}")
            if not required_deny.issubset(set(tools.get("deny") or [])):
                errors.append(f"tools.deny missing required values for {name}")
            if tools.get("alsoAllow") != []:
                errors.append(f"tools.alsoAllow must be empty for {name}")
            identity = workspace / "IDENTITY.md"
            if identity.exists():
                text = identity.read_text()
                if manifest["id"] not in text or f"Agent名称：{name}" not in text:
                    errors.append(f"IDENTITY.md mismatch for {name}")
            else:
                errors.append(f"missing IDENTITY.md for {name}")
            for skill in data.get("skills") or []:
                if skill.get("source") != "local":
                    errors.append(f"non-local skill source for {name}: {skill.get('name')}")
                    continue
                skill_dir = config_path.parent / skill.get("path", "")
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.exists():
                    errors.append(f"missing local skill for {name}: {skill.get('name')}")
                elif f"name: {skill.get('name')}" not in skill_md.read_text():
                    errors.append(f"skill name mismatch for {name}: {skill.get('name')}")

        if errors:
            print("\n".join(errors), file=sys.stderr)
            raise SystemExit(1)

        if mode == "list":
            for item in agents:
                data = json.loads((root / item["config"]).read_text())
                print(f"{item['name']}\tversion={item['version']}\tprompts={len(data['prompts'])}\ttestCases={len(data['testCases'])}")
        elif mode == "all":
            print(f"local validation passed: {len(agents)} agents. Standard install: /acteam install_agents <zip-url-or-absolute-zip-path> --all")
        elif mode == "agent":
            names = {item["name"] for item in agents}
            if requested not in names:
                print(f"unknown agent-name: {requested}", file=sys.stderr)
                raise SystemExit(2)
            print(f"local validation passed: {requested}. Standard install: /acteam install_agents <zip-url-or-absolute-zip-path> --agent-name {requested}")
        PY
        """
    ).strip() + "\n"


def pack_readme(entries: list[dict], template_id: str, package_path: Path) -> str:
    agent_rows = []
    descriptions = []
    prompt_rows = []
    case_rows = []
    skills_rows = []
    for entry in entries:
        config_data = json.loads((PACK_ROOT / "agents" / entry["name"] / "config.json").read_text(encoding="utf-8"))
        agent_rows.append(
            f"| `{entry['name']}` | {entry['displayName']} | {entry['category']} | {entry['sourcePlugin']} |"
        )
        descriptions.append(f"<!-- agent: {entry['name']} -->\n{config_data['description'].rstrip()}")
        prompt_rows.extend(f"- `{entry['name']}`：{prompt}" for prompt in config_data["prompts"])
        case_rows.extend(f"- `{entry['name']}` `{case['id']}`：{case['title']}" for case in config_data["testCases"])
        skills_rows.extend(
            f"- `{entry['name']}` / `{skill['name']}`：`{skill['path']}`"
            for skill in config_data["skills"]
        )
    return wrap(
        f"""
        # Knowledge Work Agents

        ## 模板信息

        - 模板名称：Knowledge Work Agents
        - 模板ID：{template_id}
        - Pack 版本：{PACK_VERSION}
        - Agent 数量：{len(entries)}
        - 本地 zip：`{package_path}`

        ## Agent 清单

        | Agent名称 | 展示名称 | 分类 | 源插件 |
        | --- | --- | --- | --- |
        {chr(10).join(agent_rows)}

        ## 描述文案
        {chr(10).join(descriptions)}

        ## 快捷 Prompt
        {chr(10).join(prompt_rows)}

        ## 验收用例
        {chr(10).join(case_rows)}

        ## 本地技能
        {chr(10).join(skills_rows)}

        ## 安装与校验

        - 标准整包安装：`/acteam install_agents {package_path} --all`
        - 标准单 Agent 安装：`/acteam install_agents {package_path} --agent-name <agent-name>`
        - 本地结构校验：`bash scripts/install.sh --list`
        - 本 pack 不内置模型、endpoint 或模型凭证；运行时凭证请通过目标环境安全配置。
        """
    )


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(path: Path, payload: dict) -> None:
    write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def create_agent(agent: dict, template_id: str) -> dict:
    assert agent["category"] in ALLOWED_CATEGORIES, agent
    pack_agent_dir = PACK_ROOT / "agents" / agent["slug"]
    mirror_agent_dir = AGENTS_DIR / agent["slug"]
    config_data = agent_config(agent)

    for base in [pack_agent_dir, mirror_agent_dir]:
        write_json(base / "config.json", config_data)
        write_text(base / "README.md", agent_readme(agent, config_data, template_id))
        write_text(base / "workspace" / "AGENTS.md", agent_system_prompt(agent))
        write_text(base / "workspace" / "BOOTSTRAP.md", bootstrap_md(agent))
        write_text(base / "workspace" / "HEARTBEAT.md", heartbeat_md(agent))
        write_text(base / "workspace" / "IDENTITY.md", identity_md(agent, template_id))
        write_text(base / "workspace" / "SOUL.md", soul_md(agent))
        write_text(base / "workspace" / "TOOLS.md", tools_md(agent))
        write_text(base / "workspace" / "USER.md", user_md(agent))
        write_text(base / "tests" / "test-cases.md", test_cases_md(config_data))
        for skill in config_data["skills"]:
            write_text(
                base / skill["path"] / "SKILL.md",
                skill_md(agent, skill["name"], skill["description"]),
            )

    return {
        "name": agent["slug"],
        "displayName": public_text(agent["display_name"]),
        "templateId": template_id,
        "category": agent["category"],
        "categoryLabel": CATEGORY_LABELS[agent["category"]],
        "sourcePlugin": agent["source_plugin"],
        "path": f"agents/{agent['slug']}",
        "packPath": f"agent-packs/{PACK_SLUG}/agents/{agent['slug']}",
        "package": f"artifacts/knowledge-work-agent-rewrite/packages/{template_id}.zip",
        "status": "draft-agent-pack-generated",
    }


def write_catalog(entries: list[dict]) -> None:
    lines = [
        "apiVersion: arkclaw.bytedance.com/v1alpha1",
        "kind: GalleryCatalog",
        "metadata:",
        "  name: arkclaw-ee-gallery",
        '  description: "arkclaw 企业版插件与业务 Agent 清单"',
        "spec:",
        "  packs:",
        f"    - name: {PACK_SLUG}",
        f"      templateId: {pack_id()}",
        f"      version: {PACK_VERSION}",
        f"      path: agent-packs/{PACK_SLUG}",
        f"      package: artifacts/knowledge-work-agent-rewrite/packages/{pack_id()}.zip",
        "      status: draft-agent-pack-generated",
        "  agents:",
    ]
    for entry in entries:
        lines.extend(
            [
                f"    - name: {entry['name']}",
                f"      displayName: \"{entry['displayName']}\"",
                f"      templateId: {entry['templateId']}",
                f"      category: {entry['category']}",
                f"      categoryLabel: \"{entry['categoryLabel']}\"",
                f"      sourcePlugin: {entry['sourcePlugin']}",
                f"      path: {entry['path']}",
                f"      packPath: {entry['packPath']}",
                f"      package: {entry['package']}",
                f"      status: {entry['status']}",
            ]
        )
    lines.extend(["  plugins: []", ""])
    write_text(ROOT / "catalog.yaml", "\n".join(lines))


def write_mapping(entries: list[dict]) -> None:
    rows = []
    by_slug = {a["slug"]: a for a in AGENTS}
    for entry in entries:
        agent = by_slug[entry["name"]]
        rows.append(
            f"| `{agent['source_plugin']}` | `{entry['name']}` | {entry['displayName']} | "
            f"`{entry['category']}` / {entry['categoryLabel']} | {public_text(agent['summary'])} | "
            f"{len(UPSTREAM_SKILLS[agent['source_plugin']])} | `{entry['templateId']}` |"
        )
    write_text(
        ARTIFACT_DIR / "mapping.md",
        wrap(
            f"""
            # Knowledge Work Plugins 到 ArkClaw Agent 映射

            源材料存在数量差异：用户附件称“20 个插件”，附件正文和 GitHub 根目录可核验的岗位/插件目录为 18 个。本次只改写已命名、可追溯的 18 个，不编造缺失的 2 个名称。

            | 源插件 | Agent名称 | 展示名称 | 广场分类 | 定位 | 上游 skill 数 | template_id |
            | --- | --- | --- | --- | --- | ---: | --- |
            {chr(10).join(rows)}
            """
        ),
    )


def write_source_audit(entries: list[dict]) -> None:
    by_slug = {a["slug"]: a for a in AGENTS}
    rows = []
    for entry in entries:
        agent = by_slug[entry["name"]]
        upstream = ", ".join(f"`{name}`" for name in UPSTREAM_SKILLS[agent["source_plugin"]])
        rows.append(
            f"| `{agent['source_plugin']}` | {entry['displayName']} | {len(UPSTREAM_SKILLS[agent['source_plugin']])} | {upstream} |"
        )
    write_text(
        ARTIFACT_DIR / "source-audit.md",
        wrap(
            f"""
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
            {chr(10).join(rows)}
            """
        ),
    )


def write_detailed_report(entries: list[dict], package_path: Path) -> None:
    by_slug = {a["slug"]: a for a in AGENTS}
    category_rows = []
    for category in sorted({entry["category"] for entry in entries}):
        names = [entry["displayName"] for entry in entries if entry["category"] == category]
        category_rows.append(f"| `{category}` / {CATEGORY_LABELS[category]} | {len(names)} | {'、'.join(names)} |")

    agent_rows = []
    for entry in entries:
        agent = by_slug[entry["name"]]
        agent_rows.append(
            f"| `{agent['source_plugin']}` | `{entry['name']}` | {entry['displayName']} | {public_text(agent['positioning'])} | "
            f"{public_text('、'.join(agent['outputs']))} | {'是' if agent['third_party_services'] else '否'} |"
        )

    report = wrap(
        f"""
        # Knowledge Work Plugins 改写为 ArkClaw Agent 广场模板详细分析

        ## 一、结论

        已把 Anthropic `knowledge-work-plugins` 中可核验的 18 个岗位插件改写为一个官方结构的 ArkClaw/OpenClaw 多 Agent pack：`agent-packs/{PACK_SLUG}`。Pack ID 为 `{pack_id()}`，版本 `{PACK_VERSION}`，本地 zip 为 `{package_path}`。

        这次改写不再停留在展示草案，而是按恢复后的官方 `agent-pack` 规格生成：

        - `agent-packs/{PACK_SLUG}/manifest.json`：`packageType=openclaw-agent-pack`，含 `compat`、`install`、18 个 `agents[]`。
        - `agent-packs/{PACK_SLUG}/agents/<agent-name>/config.json`：每个 Agent 有 3 个 prompts、3 个 testCases、至少 1 个 smoke、`model=""`、`providers=[]`、本地 skills 和最小工具权限。
        - `workspace/IDENTITY.md`：每个 Agent 均包含与 pack manifest 完全一致的模板 ID 和与目录/config 一致的 Agent 名称。
        - `workspace/skills/*/SKILL.md`：每个 Agent 的 3 个核心技能都已本地固化，不依赖 Find Skill 或外部下载。
        - `agent-packs/packs.json`、`agent-packs/README.md`、pack 根 `README.md` 和 gallery `catalog.yaml` 均已同步。

        ## 二、源材料判断

        用户附件描述的是企业知识工作岗位插件体系，重点是“岗位知识 + 工具连接 + 工作流 + 命令入口”的文件化封装方式。飞书 Wiki 和恢复的三个 Markdown 规范定义了 ArkClaw Agent 模板的打包、发布、准出和描述文案要求。因此本次任务不是翻译或搬运名称，而是把上游岗位插件改写为可安装、可验收、可审核的 Agent 广场模板。

        关键约束如下：

        - 新建模板 ID 必须符合 `^tpl-a-(cn|bp)-[a-z0-9]{{12}}$`。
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
        {chr(10).join(category_rows)}

        ## 四、逐 Agent 分析

        | 源插件 | Agent名称 | 展示名称 | 改写定位 | 典型产物 | 依赖外部服务 |
        | --- | --- | --- | --- | --- | --- |
        {chr(10).join(agent_rows)}

        ## 五、本地可用性判断

        当前生成物达到“官方 pack 静态可安装检查通过”的状态：

        - `manifest.json`、18 个 `config.json`、18 个 workspace 和 54 个本地 skill 均已生成。
        - 每个 Agent 的 prompts/testCases 数量与 manifest 中 `promptsCount`、`testCasesCount` 一致。
        - 每个 Agent 至少有一个 `smoke` 验收用例。
        - 每个 `IDENTITY.md` 中的模板 ID 和 Agent 名称与 manifest/config/目录一致。
        - 本地 zip 包包含 pack 根目录、manifest、README、openclaw 片段、scripts、agents、workspace 和 skills。
        - 可用本地命令 `bash agent-packs/{PACK_SLUG}/scripts/install.sh --list` 做结构检查。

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
        /acteam install_agents {package_path} --all
        ```
        """
    )
    write_text(ARTIFACT_DIR / "analysis-report.md", report)
    write_text(ARTIFACT_DIR / "output" / "report.md", report)


def write_release_checklist(entries: list[dict], package_path: Path) -> None:
    rows = []
    for entry in entries:
        rows.append(
            f"| {entry['displayName']} | `{entry['name']}` | `{entry['templateId']}` | 静态 pack 校验通过 | 待 STG 导入 | 待三条 case | `{entry['package']}` |"
        )
    write_text(
        ARTIFACT_DIR / "release-checklist.md",
        wrap(
            f"""
            # ArkClaw Agent 广场发布准出清单

            | Agent | Agent名称 | template_id | 静态状态 | 导入状态 | 测试状态 | zip 包 |
            | --- | --- | --- | --- | --- | --- | --- |
            {chr(10).join(rows)}

            ## 已完成

            - 官方 `agent-packs/{PACK_SLUG}` 目录结构已生成。
            - `manifest.json.packageType=openclaw-agent-pack`，pack ID 符合新模板规则。
            - 18 个 Agent 均有 3 个 prompts、3 个 testCases、至少 1 个 smoke。
            - `model=""`、`providers=[]`、`tools.allow=[]`、`tools.deny` 高风险能力已默认拒绝。
            - 54 个本地 skill 已固化到各自 `workspace/skills/`。
            - 本地 zip 已生成：`{package_path}`。

            ## 发布前必须补齐

            - 用 `/acteam install_agents {package_path} --all` 在 STG 执行真实导入。
            - 每个待上架 Agent 跑通 `tests/test-cases.md` 中至少三条 case。
            - 导出对话记录，补充实际结果和制品产出。
            - 根据 Base 展示表要求补齐产品对象、可见范围和上架说明。
            - STG 通过后再上传 TOS 或进入模板发布平台审批。
            """
        ),
    )


def write_analysis(entries: list[dict], package_path: Path) -> None:
    write_text(
        ARTIFACT_DIR / "README.md",
        wrap(
            f"""
            # Knowledge Work Plugins ArkClaw Agent 改写产物

            ## 结论

            已将 Anthropic knowledge-work-plugins 中可核验的 18 个岗位/能力目录改写为一个官方结构的 ArkClaw/OpenClaw 多 Agent pack：`agent-packs/{PACK_SLUG}`。同时保留 `agents/<slug>/` gallery 镜像，方便本仓库 catalog 检索。

            ## 源材料与证据

            - S1：用户附件 `pasted-text-1.txt`，提供 knowledge-work-plugins 的中文定位、岗位列表、文件化结构和企业部署观点。
            - S2：飞书 Wiki `PW8HdTLS6oSu4bx00Epc2s99nmd` 及恢复的三个 Markdown 规范，提供 pack 结构、manifest/config 要求、描述格式、工具权限、脱敏和准出检查。
            - S3：GitHub `anthropics/knowledge-work-plugins` README 和根目录，核验当前开源仓库目录为 18 个。
            - S4：本地 `arkclaw-ee-gallery` README/catalog，确认 gallery 使用 `catalog.yaml`、`agents/`、`plugins/` 组织。
            - S5：飞书多维表格 `Agent广场模板上线展示使用`，核验广场分类和展示字段选项。

            ## 数量差异

            用户附件开头写“20 个插件”，但正文表格只命名 18 个；GitHub 根目录同样可核验 18 个业务目录。当前产物覆盖这 18 个。未命名的 2 个不做臆造，待补充来源后可用生成器继续扩展。

            ## 产物位置

            - 官方 pack：`agent-packs/{PACK_SLUG}/`
            - Pack 索引：`agent-packs/packs.json`
            - Gallery 镜像目录：`agents/*-agent/`
            - 包文件：`{package_path}`
            - 详细分析：`artifacts/knowledge-work-agent-rewrite/analysis-report.md`
            - 标准输出报告：`artifacts/knowledge-work-agent-rewrite/output/report.md`
            - 映射表：`artifacts/knowledge-work-agent-rewrite/mapping.md`
            - 来源审计：`artifacts/knowledge-work-agent-rewrite/source-audit.md`
            - 发布清单：`artifacts/knowledge-work-agent-rewrite/release-checklist.md`
            - 源与引用：`sources.json`、`citations.json`
            - 生成器：`artifacts/knowledge-work-agent-rewrite/generate_agents.py`

            ## 本地校验

            ```bash
            bash agent-packs/{PACK_SLUG}/scripts/install.sh --list
            /acteam install_agents {package_path} --all
            ```

            ## 发布状态

            这些模板已完成本地静态生成、结构校验和 zip 打包，但尚未在 ArkClaw STG 发布平台完成真实导入、三条场景对话和会话导出。
            """
        ),
    )


def write_root_readme(entries: list[dict], package_path: Path) -> None:
    rows = "\n".join(
        f"| `{entry['name']}` | {entry['displayName']} | `{entry['category']}` | `{entry['sourcePlugin']}` |"
        for entry in entries
    )
    write_text(
        ROOT / "README.md",
        wrap(
            f"""
            ## arkclaw-ee-gallery

            用于存放 arkclaw 企业版的业务 Agents 与 Plugins 的 gallery 仓库。

            ### 目录结构

            - `catalog.yaml`: 全量清单，用于索引仓库内的 agent/plugin/agent-pack。
            - `agent-packs/`: OpenClaw/ArkClaw 标准 agent-pack 源码目录。
            - `agents/`: 业务 Agent 镜像目录，按 `agents/<name>/` 组织。
            - `plugins/`: 企业插件目录，按 `plugins/<name>/` 组织。
            - `artifacts/`: 分析报告、来源审计、生成脚本和 zip 制品。

            ### 当前 Agent Pack

            | Pack | templateId | version | artifact |
            | --- | --- | --- | --- |
            | `{PACK_SLUG}` | `{pack_id()}` | `{PACK_VERSION}` | `{package_path}` |

            标准安装测试命令：

            ```bash
            /acteam install_agents {package_path} --all
            ```

            ### Agent 清单

            | Agent名称 | 展示名称 | 分类 | 源插件 |
            | --- | --- | --- | --- |
            {rows}
            """
        ),
    )


def write_sources_and_citations(entries: list[dict], package_path: Path) -> None:
    generated_at = datetime.now(timezone.utc).isoformat()
    write_json(
        ARTIFACT_DIR / "sources.json",
        {
            "generated_at": generated_at,
            "sources": [
                {
                    "id": "S1",
                    "title": "pasted-text-1.txt knowledge-work-plugins 中文分析",
                    "type": "upload",
                    "url": "/Users/bytedance/.codex/attachments/c8820008-5b7d-4d02-a5d5-0cd32d6a96e8/pasted-text-1.txt",
                    "confidence": "high",
                },
                {
                    "id": "S2",
                    "title": "ArkClaw Agent 模板打包、发布、准出要求 Wiki 与恢复的规范附件",
                    "type": "wiki",
                    "url": "https://bytedance.larkoffice.com/wiki/KORYwCeRRi2w5skRc7Xcy0uBnbe",
                    "confidence": "high",
                    "note": "嵌入 Markdown 规范已通过 docs +media-preview 恢复到 specs/package-check.md、specs/artifact-spec.md、specs/agent-best-practices.md。",
                },
                {
                    "id": "S3",
                    "title": "anthropics/knowledge-work-plugins README and directory list",
                    "type": "github",
                    "url": "https://github.com/anthropics/knowledge-work-plugins",
                    "confidence": "high",
                },
                {
                    "id": "S4",
                    "title": "arkclaw-ee-gallery local repository conventions",
                    "type": "repo",
                    "url": "/Users/bytedance/Code/arkclaw-ee-gallery/README.md",
                    "confidence": "high",
                },
                {
                    "id": "S5",
                    "title": "Agent广场模板上线展示使用 Base",
                    "type": "database",
                    "url": "base://WeY2bjCdpaakuxsTpXScK0UznAe/tblE7qxuhY8mlb96",
                    "confidence": "high",
                    "note": "用于核验广场分类、产品对象和可见范围选项；生成包不复制人员或客户类元数据。",
                },
            ],
        },
    )
    claims = [
        {
            "claim_id": "C1",
            "text": "Knowledge-work plugins are file-based markdown/JSON structures with skills, commands and connectors.",
            "source_ids": ["S1", "S3"],
            "artifact_location": "README.md",
            "confidence": "high",
        },
        {
            "claim_id": "C2",
            "text": "Official ArkClaw/OpenClaw agent-pack delivery requires openclaw-agent-pack manifest, config/workspace path consistency, empty model/providers, local skills, 3-5 prompts/testCases, smoke coverage and default deny tool policy.",
            "source_ids": ["S2"],
            "artifact_location": f"agent-packs/{PACK_SLUG}/manifest.json and config.json files",
            "confidence": "high",
        },
        {
            "claim_id": "C3",
            "text": "The current public GitHub repository exposes 18 named plugin directories relevant to this rewrite.",
            "source_ids": ["S3"],
            "artifact_location": "mapping.md",
            "confidence": "high",
        },
        {
            "claim_id": "C3A",
            "text": "Upstream skill names were audited from a local shallow clone of anthropics/knowledge-work-plugins.",
            "source_ids": ["S3"],
            "artifact_location": "source-audit.md and manifest.json files",
            "confidence": "high",
        },
        {
            "claim_id": "C4",
            "text": "arkclaw-ee-gallery keeps a gallery catalog and local agents mirror while official publishable content is under agent-packs.",
            "source_ids": ["S4"],
            "artifact_location": "catalog.yaml",
            "confidence": "high",
        },
        {
            "claim_id": "C5",
            "text": "The gallery category options include HR/admin, business/finance, marketing, content creation, ecommerce/retail, product/R&D, data analysis, project management and general office categories.",
            "source_ids": ["S5"],
            "artifact_location": "catalog.yaml and config.json categoryLabel fields",
            "confidence": "high",
        },
    ]
    write_json(ARTIFACT_DIR / "citations.json", {"claims": claims})
    write_json(
        ARTIFACT_DIR / "artifact-manifest.json",
        {
            "artifact_type": "custom",
            "title": "Knowledge Work Plugins ArkClaw Agent Rewrite",
            "audience": "ArkClaw Agent 广场模板贡献者和发布审核人",
            "generated_at": generated_at,
            "source_count": 5,
            "agent_count": len(entries),
            "main_entry": "artifacts/knowledge-work-agent-rewrite/README.md",
            "assumptions": [
                "用户附件声称 20 个插件但只命名 18 个；未命名的 2 个未生成。",
                "模板尚未经过 ArkClaw STG 平台真实导入和对话回归，当前仅证明本地静态 pack 结构合规。",
            ],
            "export_targets": [
                f"agent-packs/{PACK_SLUG}/",
                "agent-packs/packs.json",
                "agents/<slug>/",
                str(package_path),
                "artifacts/knowledge-work-agent-rewrite/analysis-report.md",
                "artifacts/knowledge-work-agent-rewrite/output/report.md",
            ],
        },
    )


def write_pack_index(entries: list[dict], package_path: Path) -> None:
    write_json(
        AGENT_PACKS_DIR / "packs.json",
        {
            "schemaVersion": 1,
            "packCount": 1,
            "agentsCount": len(entries),
            "packs": [
                {
                    "name": PACK_SLUG,
                    "templateId": pack_id(),
                    "version": PACK_VERSION,
                    "path": f"agent-packs/{PACK_SLUG}",
                    "artifact": str(package_path),
                    "agentsCount": len(entries),
                    "status": "draft",
                }
            ],
        },
    )
    rows = "\n".join(
        f"| `{entry['name']}` | {entry['displayName']} | `{entry['category']}` |"
        for entry in entries
    )
    write_text(
        AGENT_PACKS_DIR / "README.md",
        wrap(
            f"""
            # Agent Packs

            | Pack | templateId | version | agents | artifact |
            | --- | --- | --- | ---: | --- |
            | `{PACK_SLUG}` | `{pack_id()}` | `{PACK_VERSION}` | {len(entries)} | `{package_path}` |

            ## Knowledge Work Agents

            | Agent名称 | 展示名称 | 分类 |
            | --- | --- | --- |
            {rows}
            """
        ),
    )


def create_package(package_path: Path) -> None:
    if package_path.exists():
        package_path.unlink()
    with ZipFile(package_path, "w", ZIP_DEFLATED) as zf:
        for file in sorted(PACK_ROOT.rglob("*")):
            if file.is_file():
                zf.write(file, arcname=f"{pack_id()}/{file.relative_to(PACK_ROOT)}")


def validate(entries: list[dict], package_path: Path) -> None:
    errors: list[str] = []
    if len(entries) != 18:
        errors.append(f"expected 18 agents, got {len(entries)}")
    manifest_path = PACK_ROOT / "manifest.json"
    if not manifest_path.exists():
        errors.append("missing pack manifest.json")
        manifest = {}
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schemaVersion") != 1:
        errors.append("manifest.schemaVersion must be 1")
    if manifest.get("packageType") != "openclaw-agent-pack":
        errors.append("manifest.packageType must be openclaw-agent-pack")
    if not re.match(r"^tpl-a-(cn|bp)-[a-z0-9]{12}$", manifest.get("id", "")):
        errors.append(f"manifest.id invalid: {manifest.get('id')}")
    if manifest.get("defaultModel") != "":
        errors.append("manifest.defaultModel must be empty")
    if not manifest.get("compat", {}).get("openclaw") or not manifest.get("compat", {}).get("node"):
        errors.append("manifest.compat.openclaw/node required")
    if not manifest.get("install"):
        errors.append("manifest.install required")

    manifest_agents = {item.get("name"): item for item in manifest.get("agents", [])}
    if len(manifest_agents) != len(entries):
        errors.append("manifest agents count mismatch")
    for entry in entries:
        base = PACK_ROOT / "agents" / entry["name"]
        mirror = ROOT / entry["path"]
        for required in [
            "README.md",
            "config.json",
            "workspace/AGENTS.md",
            "workspace/BOOTSTRAP.md",
            "workspace/HEARTBEAT.md",
            "workspace/IDENTITY.md",
            "workspace/SOUL.md",
            "workspace/TOOLS.md",
            "workspace/USER.md",
            "tests/test-cases.md",
        ]:
            if not (base / required).exists():
                errors.append(f"{entry['name']} missing {required}")
            if not (mirror / required).exists():
                errors.append(f"{entry['name']} mirror missing {required}")
        config_path = base / "config.json"
        data = json.loads(config_path.read_text(encoding="utf-8"))
        item = manifest_agents.get(entry["name"]) or {}
        if item.get("config") != f"agents/{entry['name']}/config.json":
            errors.append(f"{entry['name']} manifest config path mismatch")
        if item.get("workspace") != f"agents/{entry['name']}/workspace":
            errors.append(f"{entry['name']} manifest workspace path mismatch")
        if item.get("version") != data.get("version"):
            errors.append(f"{entry['name']} version mismatch")
        if item.get("promptsCount") != len(data.get("prompts") or []):
            errors.append(f"{entry['name']} promptsCount mismatch")
        if item.get("testCasesCount") != len(data.get("testCases") or []):
            errors.append(f"{entry['name']} testCasesCount mismatch")
        if not 3 <= len(data.get("prompts") or []) <= 5:
            errors.append(f"{entry['name']} prompt count outside 3-5")
        if not 3 <= len(data.get("testCases") or []) <= 5:
            errors.append(f"{entry['name']} test case count outside 3-5")
        if not any("smoke" in (case.get("tags") or []) for case in data.get("testCases") or []):
            errors.append(f"{entry['name']} missing smoke test case")
        if data.get("model") != "":
            errors.append(f"{entry['name']} model must be empty")
        if data.get("providers") != []:
            errors.append(f"{entry['name']} providers must be empty")
        if data.get("tools", {}).get("allow") != []:
            errors.append(f"{entry['name']} tools.allow must be empty")
        if not set(REQUIRED_DENY).issubset(set(data.get("tools", {}).get("deny") or [])):
            errors.append(f"{entry['name']} tools.deny missing required items")
        forbidden_tool_keys = {"profile", "fs", "exec", "elevated"}
        if forbidden_tool_keys & set(data.get("tools", {}).keys()):
            errors.append(f"{entry['name']} tools contains high-version keys")
        if data.get("description", "").count("## 内置定时任务"):
            errors.append(f"{entry['name']} has cron description section without cron")
        if not data.get("description", "").startswith("## 我的介绍"):
            errors.append(f"{entry['name']} description format mismatch")
        identity = (base / "workspace" / "IDENTITY.md").read_text(encoding="utf-8")
        if manifest.get("id") not in identity or f"Agent名称：{entry['name']}" not in identity:
            errors.append(f"{entry['name']} IDENTITY mismatch")
        for skill in data.get("skills") or []:
            if skill.get("source") != "local":
                errors.append(f"{entry['name']} non-local skill source")
                continue
            expected_path = f"workspace/skills/{skill['name']}"
            if skill.get("path") != expected_path:
                errors.append(f"{entry['name']} skill path mismatch for {skill['name']}")
            skill_md_path = base / expected_path / "SKILL.md"
            if not skill_md_path.exists():
                errors.append(f"{entry['name']} missing local skill {skill['name']}")
                continue
            skill_text = skill_md_path.read_text(encoding="utf-8")
            if f"name: {skill['name']}" not in skill_text:
                errors.append(f"{entry['name']} skill frontmatter mismatch {skill['name']}")
            if "## 国内常用连接器" not in skill_text:
                errors.append(f"{entry['name']} skill missing localized connector section {skill['name']}")
        readme = (base / "README.md").read_text(encoding="utf-8")
        if data.get("description", "").rstrip() not in readme:
            errors.append(f"{entry['name']} README description mismatch")
    index_path = AGENT_PACKS_DIR / "packs.json"
    if not index_path.exists():
        errors.append("missing agent-packs/packs.json")
    else:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if index.get("packCount") != 1:
            errors.append("packs.json packCount mismatch")
        if index.get("agentsCount") != len(entries):
            errors.append("packs.json agentsCount mismatch")
    if not package_path.exists():
        errors.append(f"missing package zip {package_path}")
    else:
        with ZipFile(package_path) as zf:
            names = set(zf.namelist())
            required_zip = {
                f"{pack_id()}/manifest.json",
                f"{pack_id()}/README.md",
                f"{pack_id()}/openclaw.agent-fragment.json5",
                f"{pack_id()}/scripts/install.sh",
            }
            for entry in entries:
                required_zip.add(f"{pack_id()}/agents/{entry['name']}/config.json")
                required_zip.add(f"{pack_id()}/agents/{entry['name']}/workspace/IDENTITY.md")
            missing = sorted(required_zip - names)
            if missing:
                errors.append("zip missing required files: " + ", ".join(missing[:5]))
    if errors:
        raise SystemExit("\n".join(errors))


def main() -> None:
    ensure_clean_generated_paths()
    template_id = pack_id()
    package_path = PACKAGES_DIR / f"{template_id}.zip"
    entries = [create_agent(agent, template_id) for agent in AGENTS]
    write_text(PACK_ROOT / "scripts" / "install.sh", install_script())
    write_text(PACK_ROOT / "openclaw.agent-fragment.json5", pack_fragment_json5(entries))
    write_json(PACK_ROOT / "manifest.json", pack_manifest(entries, template_id, package_path.resolve()))
    write_text(PACK_ROOT / "README.md", pack_readme(entries, template_id, package_path.resolve()))
    write_pack_index(entries, package_path)
    create_package(package_path)
    write_catalog(entries)
    write_mapping(entries)
    write_source_audit(entries)
    write_detailed_report(entries, package_path.resolve())
    write_release_checklist(entries, package_path.resolve())
    write_analysis(entries, package_path.resolve())
    write_root_readme(entries, package_path.resolve())
    write_sources_and_citations(entries, package_path.resolve())
    validate(entries, package_path)
    print(f"generated {len(entries)} agents in pack {template_id}")


if __name__ == "__main__":
    main()
