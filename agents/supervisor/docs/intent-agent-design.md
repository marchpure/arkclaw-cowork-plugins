# Tenant-Aware IntentAgent Design

## 背景

ArkClaw lite 的入口 Agent 面向类似 ChatGPT 的聊天窗口，但它不是单纯问答模型。它需要判断用户请求是否应该：

- 直接回答。
- 追问澄清。
- 调用 A2A 子智能体。
- 调用 MCP 工具。
- 使用 AI Search。
- 查询企业知识。
- 做文件问答。
- 做多模态解析。
- 创建或管理个人任务。

在多租户场景下，同一句话可能有不同路由。例如“查客户合同”在一个租户中应走 CRM MCP，在另一个租户中可能没有 CRM 能力，只能提示不可用或转企业知识。因此 IntentAgent 需要租户感知能力。

## 设计目标

IntentAgent 从单次 LLM 判断器升级为 Tenant-Aware Intent Router：

```text
User Message
  -> Tenant Context Loader
  -> Policy Pre-router
  -> Intent Decision
  -> Capability Grounding
  -> Direct Answer / Clarification / Plan Mode
```

核心目标：

- 让 Intent 判断依赖租户启用能力，而不是全局能力。
- 用业务词典提升租户术语识别准确度。
- 用结构化 `IntentDecision` 记录意图、置信度、候选能力和风险。
- 用 grounding 保证模型或规则选中的能力真实存在且当前租户可用。
- 用 eval 数据沉淀可回放的路由样例。

## 三步增强

### 1. 结构化 IntentDecision

文件：`intent/schemas.py`

核心模型：

```python
IntentDecision:
  intent_type: direct_answer | plan | search | enterprise_knowledge | file_qa | multimodal | personal_task | clarification | unsupported
  confidence: 0.0 - 1.0
  capability_candidates: [{name, type, reason}]
  missing_slots: []
  risk_level: low | medium | high
  tenant_terms: []
  reasoning_summary: ""
```

这让 Intent 的判断可记录、可测试、可评估，而不是只停留在自然语言 prompt 里。

### 2. TenantIntentContext

文件：`intent/tenant_context.py`

租户上下文包含：

- 当前租户启用的 capabilities。
- 业务词典。
- 路由策略。
- 默认知识范围。
- 权限画像。
- few-shot / eval 示例。

环境变量配置：

```bash
export SUPERVISOR_TENANT_INTENT_CONFIG='{
  "default": {
    "enabled_capabilities": ["ai_search", "enterprise_knowledge", "file_qa"],
    "business_glossary": {
      "制度": "enterprise_knowledge"
    }
  },
  "accounts": {
    "account-1": {
      "enabled_capabilities": ["crm_mcp", "ai_search"],
      "business_glossary": {
        "客户": "crm_mcp",
        "合同": "crm_mcp"
      },
      "routing_policy": {
        "high_risk_keywords": ["删除", "转账", "清空"]
      }
    }
  }
}'
```

合并规则：

- `default` 提供全局默认配置。
- `accounts[account_id]` 覆盖或扩展默认配置。
- `enabled_capabilities` 为空时表示使用 registry 中全部能力。

### 3. Capability Grounding

文件：`intent/grounding.py`

Grounding 负责做最后一道校验：

- 候选能力是否存在。
- 候选能力是否属于当前租户启用能力。
- 候选能力类型是否匹配。
- 置信度是否足够。
- 是否缺少必要槽位。
- 是否高风险，需要确认。

输出：

```python
GroundedIntent:
  status: allowed | clarify | unsupported | need_confirmation
  decision: IntentDecision
  allowed_capabilities: []
  blocked_reasons: []
  guidance: ""
```

这样即使 LLM 或规则误选了能力，也不会直接进入执行。

## 代码落点

新增文件：

- `intent/schemas.py`
- `intent/tenant_context.py`
- `intent/grounding.py`
- `intent/router.py`
- `intent/evals/tenant_intent_eval.jsonl`

修改文件：

- `intent/intent.py`
- `driver/driver.py`

`IntentAgent` 初始化时会创建：

```python
self.capability_registry
self.tenant_context_loader
self.intent_router
```

构建 prompt 时会注入默认租户上下文：

```python
tenant_context = self.tenant_context_loader.load()
tenant_context_block = tenant_context.describe_for_prompt()
```

调用 `submit_plan_task` 前会做一次本地 route + grounding：

```python
grounded_intent = self.classify_intent(
    prompt=prompt,
    account_id=account_id,
    user_id=tool_context.user_id,
)
tool_context.state["intent_grounding"] = grounded_intent.to_state()
```

注意：当前为了兼容原有行为，`submit_plan_task` 的返回值仍然只返回 `{"task_id": ...}`，不改变前端协议。`intent_grounding` 先写入 session state，后续 Planner 可以消费该 hint。

## 路由策略

`TenantIntentRouter` 当前提供轻量规则预路由：

- 命中高风险关键词：`need_confirmation`。
- 命中租户业务词典：按词典映射能力。
- 命中文件关键词：`file_qa`。
- 命中图片/音视频/OCR 关键词：`multimodal`。
- 命中企业内部知识关键词：`enterprise_knowledge`。
- 命中搜索/最新/新闻/价格等关键词：`ai_search`。
- 命中提醒/待办/日程等关键词：`personal_task`。
- 否则默认 direct answer。

后续可以把这层替换或增强为 LLM 结构化分类器，但 grounding 层仍然应保留。

## Eval 数据

初始评估集：

```text
intent/evals/tenant_intent_eval.jsonl
```

每行包含：

```json
{
  "account_id": "demo",
  "query": "查一下张三最近的客户合同",
  "expected_intent_type": "plan",
  "expected_capability": "crm_mcp",
  "notes": "租户词典可把客户/合同路由到 CRM MCP。"
}
```

后续建议：

- 把线上纠错、用户追问、人工标注沉淀到 eval。
- 对每个租户维护小规模高质量样例。
- CI 中加入 intent eval runner，避免路由策略回归。

## 后续演进

1. 增加 LLM-based structured classifier，输出 `IntentDecision`。
2. 将 `intent_grounding` 传给 `PlanAgent`，作为 preferred capabilities。
3. 增加 slot filling：例如查询客户必须有客户名，创建日程必须有时间。
4. 增加用户确认节点：高风险动作先确认，再执行。
5. 增加路由审计日志：记录 query、tenant、decision、grounding、最终执行能力和用户反馈。

