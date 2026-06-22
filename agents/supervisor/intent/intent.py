import importlib
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmResponse
from google.adk.tools import FunctionTool, ToolContext
from veadk import Agent, Runner
from veadk.utils.logger import get_logger

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

planner_module = importlib.import_module("planner.planner")
PlanAgent = planner_module.PlanAgent
SubAgentEndpoint = planner_module.SubAgentEndpoint
before_model_callback = planner_module.before_model_callback
query_router_module = importlib.import_module("query_router")
QUERY_INTENT_STATE_KEY = query_router_module.QUERY_INTENT_STATE_KEY
QUERY_ROUTED_PROMPT_STATE_KEY = query_router_module.QUERY_ROUTED_PROMPT_STATE_KEY
QueryIntent = query_router_module.QueryIntent
QueryIntentRouter = query_router_module.QueryIntentRouter
build_routed_prompt = query_router_module.build_routed_prompt
routing_catalog_module = importlib.import_module("routing_catalog")
build_agent_routing_profiles = routing_catalog_module.build_agent_routing_profiles
build_builtin_tool_profiles = routing_catalog_module.build_builtin_tool_profiles
build_progressive_memory_retrieval_policy = routing_catalog_module.build_progressive_memory_retrieval_policy
format_agent_profiles = routing_catalog_module.format_agent_profiles
format_tool_profiles = routing_catalog_module.format_tool_profiles
select_recommended_agents = routing_catalog_module.select_recommended_agents
select_recommended_tools = routing_catalog_module.select_recommended_tools
capabilities_module = importlib.import_module("capabilities")
SupervisorCapabilities = capabilities_module.SupervisorCapabilities
build_superagent_capabilities = capabilities_module.build_superagent_capabilities
build_superagent_system_constraints = capabilities_module.build_superagent_system_constraints
capability_registry_module = importlib.import_module("capability_registry")
CapabilityRegistry = capability_registry_module.CapabilityRegistry
build_default_capability_registry = capability_registry_module.build_default_capability_registry
TenantIntentRouter = importlib.import_module("intent.router").TenantIntentRouter
TenantIntentContextLoader = importlib.import_module("intent.tenant_context").TenantIntentContextLoader
GroundingStatus = importlib.import_module("intent.schemas").GroundingStatus
resolve_account_id = importlib.import_module("account").resolve_account_id

logger = get_logger(__name__)

_PLAN_TASK_ID_STATE_KEY = "intent_plan_task_id"
PLAN_MODE_MARKER = "<<启用Plan模式>>"


def _extract_text_from_parts(parts: object) -> str:
    if not parts:
        return ""

    text_items: list[str] = []
    for part in parts:
        text = getattr(part, "text", None)
        if text is None and isinstance(part, dict):
            text = part.get("text")
        if isinstance(text, str) and text.strip():
            text_items.append(text.strip())
    return "\n".join(text_items)


def _extract_user_prompt(callback_context: object) -> str:
    user_content = getattr(callback_context, "user_content", None)
    return _extract_text_from_parts(getattr(user_content, "parts", None))


def _extract_effective_prompt(callback_context: object) -> str:
    state = getattr(callback_context, "state", None)
    if isinstance(state, dict):
        routed_prompt = state.get(QUERY_ROUTED_PROMPT_STATE_KEY)
        if isinstance(routed_prompt, str) and routed_prompt.strip():
            return routed_prompt.strip()
    return _extract_user_prompt(callback_context)


def _extract_llm_response_text(llm_response: LlmResponse) -> str:
    content = getattr(llm_response, "content", None)
    text = _extract_text_from_parts(getattr(content, "parts", None))
    if text:
        return text

    output_transcription = getattr(llm_response, "output_transcription", None)
    transcription_text = getattr(output_transcription, "text", None)
    if isinstance(transcription_text, str):
        return transcription_text
    return ""


def _extract_account_id(callback_context: object) -> str:
    # ADK state 既可能来自前端 camelCase，也可能来自服务端/文档 snake_case。
    # 两者都兼容，避免同一会话因为字段名不同而落回错误的默认租户。
    account_id = callback_context.state.get("accountId") or callback_context.state.get("account_id")
    return resolve_account_id(account_id)


def _has_plan_mode_signal(response_text: str) -> bool:
    lines = [line.strip() for line in response_text.splitlines() if line.strip()]
    return bool(lines) and lines[-1] == PLAN_MODE_MARKER


def _track_future(
    future: Future[Any],
    *,
    task_id: str,
    pending_futures: set[Future[Any]],
) -> None:
    pending_futures.add(future)

    def _on_done(done_future: Future[Any]) -> None:
        pending_futures.discard(done_future)
        try:
            done_future.result()
            logger.info("event=intent.plan_task_finished task_id={}", task_id)
        except Exception:
            logger.exception("event=intent.plan_task_failed task_id={}", task_id)

    future.add_done_callback(_on_done)


def _schedule_plan_task(
    callback_context: CallbackContext,
    *,
    task_id: str,
    planner: Optional[PlanAgent],
    plan_executor: ThreadPoolExecutor,
    pending_futures: set[Future[Any]],
    task_handler: Optional[Callable[[str, str, str, str, str], Any]] = None,
) -> bool:
    user_id = callback_context.user_id
    account_id = _extract_account_id(callback_context)
    session_id = callback_context.session.id
    prompt = _extract_effective_prompt(callback_context)
    if not account_id:
        logger.warning("event=intent.plan_task_skipped reason=empty_account_id task_id={}", task_id)
        return False
    if not prompt:
        logger.warning("event=intent.plan_task_skipped reason=empty_prompt task_id={}", task_id)
        return False

    dispatch_key = f"intent_plan_dispatched:{task_id}"
    if callback_context.state.get(dispatch_key):
        logger.info("event=intent.plan_task_duplicate task_id={}", task_id)
        return True
    callback_context.state[dispatch_key] = True

    handler = task_handler
    if handler is None:
        if planner is None:
            raise ValueError("planner or task_handler must be provided.")
        handler = planner.exec_plan_task
    future = plan_executor.submit(
        handler,
        account_id,
        user_id,
        session_id,
        task_id,
        prompt,
    )
    _track_future(future, task_id=task_id, pending_futures=pending_futures)
    logger.info("event=intent.plan_task_dispatched task_id={}", task_id)
    return True


def after_model_callback(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
    *,
    planner: Optional[PlanAgent] = None,
    plan_executor: Optional[ThreadPoolExecutor] = None,
    pending_futures: Optional[set[Future[Any]]] = None,
    task_handler: Optional[Callable[[str, str, str, str, str], Any]] = None,
) -> Optional[LlmResponse]:
    """
    Add task_id metadata after Plan mode is triggered.

    The original tool-based flow stores the task id in callback state. The
    marker-based flow schedules planning from the final model response.
    """
    if llm_response.partial is True:
        return None

    task_id = callback_context.state.get(_PLAN_TASK_ID_STATE_KEY)
    if not task_id and plan_executor is not None and pending_futures is not None:
        response_text = _extract_llm_response_text(llm_response)
        if _has_plan_mode_signal(response_text):
            task_id = uuid4().hex
            if not _schedule_plan_task(
                callback_context,
                task_id=task_id,
                planner=planner,
                plan_executor=plan_executor,
                pending_futures=pending_futures,
                task_handler=task_handler,
            ):
                return None
            callback_context.state[_PLAN_TASK_ID_STATE_KEY] = task_id

    if not task_id:
        return None

    task_id = str(task_id).strip()
    if not task_id:
        return None

    custom_metadata = dict(llm_response.custom_metadata or {})
    custom_metadata["task_id"] = task_id
    query_intent = callback_context.state.get(QUERY_INTENT_STATE_KEY)
    if isinstance(query_intent, dict):
        custom_metadata["intent"] = query_intent
    llm_response.custom_metadata = custom_metadata
    logger.info("event=intent.plan_task_metadata_added task_id={}", task_id)
    return llm_response


class IntentAgent:
    def __init__(
        self,
        sub_agent_list: list[SubAgentEndpoint],
        planner: Optional[PlanAgent] = None,
        capabilities: SupervisorCapabilities | None = None,
        capability_registry: CapabilityRegistry | None = None,
        tenant_context_loader: TenantIntentContextLoader | None = None,
        intent_router: TenantIntentRouter | None = None,
        max_plan_workers: int = 4,
        plan_mode_handler: Optional[Callable[[str, str, str, str, str], Any]] = None,
    ):
        self.sub_agents = sub_agent_list
        self.sub_agent_map = {agent.agent_name: agent for agent in sub_agent_list}
        self.capability_registry = capability_registry or build_default_capability_registry(sub_agent_list)
        self.tenant_context_loader = tenant_context_loader or TenantIntentContextLoader(self.capability_registry)
        self.intent_router = intent_router or TenantIntentRouter(self.tenant_context_loader)
        self.capabilities = capabilities or build_superagent_capabilities()
        self.short_term_memory = self.capabilities.short_term_memory
        self.long_term_memory = self.capabilities.long_term_memory
        self.knowledgebase = self.capabilities.knowledgebase
        self.planner = planner or PlanAgent(
            sub_agent_list,
            capabilities=self.capabilities,
            capability_registry=self.capability_registry,
        )
        self.query_intent_router = QueryIntentRouter()
        self.plan_mode_handler = plan_mode_handler or self.planner.exec_plan_task
        self.plan_executor = ThreadPoolExecutor(
            max_workers=max_plan_workers,
            thread_name_prefix="intent-plan",
        )
        self._pending_futures: set[Future[Any]] = set()
        self.agent = self._build_agent()
        self.runner = Runner(
            agent=self.agent,
            session_service=self.short_term_memory.session_service,
            memory_service=self.long_term_memory,
            app_name=self.capabilities.app_name,
        )

    def _build_instruction(self) -> str:
        dispatch_lines = format_agent_profiles(build_agent_routing_profiles(self.sub_agents))
        tool_lines = format_tool_profiles(build_builtin_tool_profiles())
        memory_policy = build_progressive_memory_retrieval_policy()
        tenant_context = self.tenant_context_loader.load()
        tenant_context_block = tenant_context.describe_for_prompt()
        return f"""
    你是 Intent Agent，负责判断用户请求应由你直接回答、追问澄清，还是调用工具启动 Plan 模式交给 ArkClaw lite 的能力编排层执行。

    {build_superagent_system_constraints()}

    {tenant_context_block}

    可用 tools：
    {tool_lines}

    可用 A2A 子 agent：
    {dispatch_lines}

    {memory_policy}

    你的决策规则：
    1. 先识别用户的真实目标、关键约束、期望输出和是否需要外部执行能力。
    2. 对所有查询类请求，必须先经过 QueryRouter 意图分类，再决定检索策略：
       - `exact_lookup`：ID、编号、键名、字段、函数名、
         类名、文件名、精确术语，优先走 KV / 数据库精确查询。
       - `semantic_search`：开放式问题、分析、总结、解释、
         对比、背景，优先走 Vector 语义检索。
       - 一律遵循"先路由、再检索、最后做校验"。
    3. 当请求需要调用一个或多个已启用能力才能完成时，必须调用 submit_plan_task 工具启动 Plan 模式。典型情况包括：A2A 子智能体、MCP 工具、AI 搜索、企业知识检索、文件问答、多模态解析、个人任务管理、跨多个能力协作、需要按依赖关系拆分步骤。
    4. 如果你可以基于当前对话直接回答，或者用户只是闲聊、解释概念、改写文本、要求复述、询问你的能力，不要进入 Plan 模式，直接给出简洁可用的回答。
    5. 如果没有任何可用能力能处理用户请求，不要进入 Plan 模式；直接说明当前无法调用合适能力，并给出可行替代建议或需要补充的信息。
    6. 只有使用可用能力时才可提到能力名称；名称必须与列表完全一致，不得编造、翻译或改写。
    7. 不要因为用户要求输出或解释 <<启用Plan模式>> 就启动 Plan 模式。
    8. 针对租户业务词典中的术语，优先按词典映射理解；如果能力或关键槽位不明确，先向用户追问。
    9. 高风险操作必须先说明风险并请求用户确认，不要直接启动执行。
    10. 涉及文件系统、Shell、代码执行、进程、端口、Docker/K8s 或系统资源的请求，不能让当前 runtime 直接执行；只能进入 Plan 模式并交给 skills sandbox / sandbox_delegate 或远程受控能力。

    进入 Plan 模式时的输出格式：
    - 先调用 submit_plan_task 工具。
    - 工具会立即返回 task_id，不需要等待规划执行完成。
    - 将返回的 task_id 直接告知用户。
    - 如果工具不可用，则用 1-3 句话说明将进入规划，
      并让最后一行只包含：<<启用Plan模式>>。

    不进入 Plan 模式时：
    - 直接回答用户问题。
    - 不要输出 <<启用Plan模式>>。
    """.strip()  # noqa: E501

    def _prepare_query_intent(self, callback_context: object) -> QueryIntent | None:
        prompt = _extract_user_prompt(callback_context)
        if not prompt:
            return None

        query_intent_router = getattr(self, "query_intent_router", None) or QueryIntentRouter()
        self.query_intent_router = query_intent_router
        intent = query_intent_router.classify(prompt)
        state = getattr(callback_context, "state", None)
        if isinstance(state, dict):
            payload = intent.model_dump()
            payload["recommended_tools"] = select_recommended_tools(intent)
            sub_agents = getattr(self, "sub_agents", [])
            payload["recommended_agents"] = select_recommended_agents(intent, sub_agents)
            payload["memory_retrieval_policy"] = build_progressive_memory_retrieval_policy()
            state[QUERY_INTENT_STATE_KEY] = payload
            state[QUERY_ROUTED_PROMPT_STATE_KEY] = self._build_query_routed_prompt(prompt, payload)
        return intent

    def _build_query_routed_prompt(self, prompt: str, payload: dict[str, object]) -> str:
        routed_prompt = build_routed_prompt(prompt, QueryIntent.model_validate(payload))
        recommended_tools = payload.get("recommended_tools") or []
        recommended_agents = payload.get("recommended_agents") or []
        policy = str(payload.get("memory_retrieval_policy") or "").strip()
        sections = [routed_prompt]
        tool_line = ", ".join(str(item) for item in recommended_tools) if recommended_tools else "none"
        agent_line = ", ".join(str(item) for item in recommended_agents) if recommended_agents else "none"
        sections.extend(["", "[RecommendedTools]", tool_line])
        sections.extend(["", "[RecommendedAgents]", agent_line])
        if policy:
            sections.extend(["", policy])
        return "\n".join(sections).strip()

    def _before_model_callback(self, callback_context: CallbackContext, llm_request):
        response = before_model_callback(callback_context, llm_request)
        self._prepare_query_intent(callback_context)
        return response

    def classify_intent(
        self,
        *,
        prompt: str,
        account_id: str = "",
        user_id: str = "",
    ):
        return self.intent_router.route(
            prompt=prompt,
            account_id=account_id,
            user_id=user_id,
        )

    def _store_grounded_intent(
        self,
        *,
        state: dict,
        prompt: str,
        account_id: str,
        user_id: str,
    ):
        if not hasattr(self, "intent_router"):
            return None
        try:
            grounded_intent = self.classify_intent(
                prompt=prompt,
                account_id=account_id,
                user_id=user_id,
            )
            state["intent_grounding"] = grounded_intent.to_state()
            logger.info(
                "event=intent.grounded account_id={} user_id={} status={} intent={} confidence={:.2f}",
                account_id,
                user_id,
                grounded_intent.status,
                grounded_intent.decision.intent_type,
                grounded_intent.decision.confidence,
            )
            return grounded_intent
        except Exception as exc:
            logger.warning("event=intent.grounding_failed error={}", str(exc))
            return None

    def _build_agent(self):
        submit_plan_task_tool = FunctionTool(self.submit_plan_task)
        setattr(submit_plan_task_tool, "__name__", "submit_plan_task")
        return Agent(
            name="intent_agent",
            description=("理解用户意图，判断是否需要启用 Plan 模式；否则直接回答用户。"),
            instruction=self._build_instruction(),
            tools=[submit_plan_task_tool, *self.capabilities.builtin_tools],
            before_model_callback=self._before_model_callback,
            after_model_callback=self._after_model_callback,
            short_term_memory=self.short_term_memory,
            long_term_memory=self.long_term_memory,
            knowledgebase=self.knowledgebase,
            auto_save_session=self.capabilities.auto_save_session,
            skills=self.capabilities.skills,
            skills_mode=self.capabilities.skills_mode,
            enable_dynamic_load_skills=self.capabilities.enable_dynamic_load_skills,
            enable_skills_checklist=self.capabilities.enable_skills_checklist,
        )

    def _after_model_callback(
        self,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> Optional[LlmResponse]:
        return after_model_callback(
            callback_context,
            llm_response,
            planner=self.planner,
            plan_executor=self.plan_executor,
            pending_futures=self._pending_futures,
            task_handler=self.plan_mode_handler,
        )

    async def submit_plan_task(self, tool_context: ToolContext) -> dict[str, str]:
        """
        Start Plan mode for the latest user request.

        This tool submits the planner task in the background and returns
        immediately with the created task_id. It does not wait for planning to
        finish.
        """
        task_id = uuid4().hex
        account_id = _extract_account_id(tool_context)
        # Ground tenant intent on the raw user prompt before query-routing rewrites it,
        # otherwise RecommendedTools/Agents sections confuse the business-glossary mapping.
        grounding_prompt = _extract_user_prompt(tool_context)
        query_intent = self._prepare_query_intent(tool_context)
        prompt = _extract_effective_prompt(tool_context)
        if not account_id:
            return {"error": "accountId is required to start Plan mode."}
        if not prompt:
            return {"error": "user prompt is required to start Plan mode."}

        grounded_intent = self._store_grounded_intent(
            state=tool_context.state,
            prompt=grounding_prompt or prompt,
            account_id=account_id,
            user_id=tool_context.user_id,
        )
        if grounded_intent is not None and grounded_intent.status != GroundingStatus.ALLOWED:
            # grounding 是 Plan 模式的硬门禁：租户未启用能力、需要确认或需要澄清时，
            # 不允许继续提交后台任务，避免模型误触发执行链路。
            logger.warning(
                "event=intent.plan_task_blocked task_id={} account_id={} user_id={} status={} reason={}",
                task_id,
                account_id,
                tool_context.user_id,
                grounded_intent.status,
                "; ".join(grounded_intent.blocked_reasons) or grounded_intent.guidance,
            )
            return {
                "error": grounded_intent.guidance or "Plan mode is not allowed for this request.",
                "status": grounded_intent.status,
            }

        handler = getattr(self, "plan_mode_handler", None) or self.planner.exec_plan_task
        future = self.plan_executor.submit(
            handler,
            account_id,
            tool_context.user_id,
            tool_context.session.id,
            task_id,
            prompt,
        )
        _track_future(
            future,
            task_id=task_id,
            pending_futures=self._pending_futures,
        )
        tool_context.state[_PLAN_TASK_ID_STATE_KEY] = task_id
        logger.info("event=intent.plan_task_dispatched_by_tool task_id={}", task_id)
        response = {"task_id": task_id}
        if query_intent is not None:
            state = getattr(tool_context, "state", None)
            if isinstance(state, dict):
                routed_intent = state.get(QUERY_INTENT_STATE_KEY)
                if isinstance(routed_intent, dict):
                    response["intent"] = routed_intent
                    return response
            response["intent"] = query_intent.model_dump()
        return response

    def close(self) -> None:
        self.plan_executor.shutdown(wait=False, cancel_futures=True)
        self.planner.close()
