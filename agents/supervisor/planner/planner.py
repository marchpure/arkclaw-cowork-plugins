import asyncio
import copy
import importlib
import json
import os
import re
import sys
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from a2a.types import AgentCard
from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from pydantic import BaseModel, Field
from veadk import Agent, Runner
from veadk.memory.short_term_memory import (
    ShortTermMemory as VeadkShortTermMemory,
)
from veadk.utils.logger import get_logger

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

agent_session_module = importlib.import_module("agent_session")
close_session_service = agent_session_module.close_session_service
ensure_agent_session = agent_session_module.ensure_agent_session
capabilities_module = importlib.import_module("capabilities")
SupervisorCapabilities = capabilities_module.SupervisorCapabilities
build_superagent_capabilities = capabilities_module.build_superagent_capabilities
build_superagent_system_constraints = capabilities_module.build_superagent_system_constraints
resolve_account_id = importlib.import_module("account").resolve_account_id
app_center_module = importlib.import_module("client.app_center_client")
AppCenterClient = app_center_module.AppCenterClient
CreateTaskRequest = app_center_module.CreateTaskRequest
UpdateTaskRequest = app_center_module.UpdateTaskRequest
harness_module = importlib.import_module("harness")
AssuranceMetrics = harness_module.AssuranceMetrics
PlanningValidationReport = harness_module.PlanningValidationReport
ReflectionReport = harness_module.ReflectionReport
build_reflection_prompt = harness_module.build_reflection_prompt
build_rewrite_prompt = harness_module.build_rewrite_prompt
build_self_consistency_prompt = harness_module.build_self_consistency_prompt
build_task_anchor = harness_module.build_task_anchor
build_validation_prompt = harness_module.build_validation_prompt
load_assurance_settings = harness_module.load_assurance_settings
select_consensus_plan = harness_module.select_consensus_plan
ShortTermMemory = importlib.import_module("memory.short_term_memory").ShortTermMemory
routing_catalog_module = importlib.import_module("routing_catalog")
build_agent_routing_profiles = routing_catalog_module.build_agent_routing_profiles
build_builtin_tool_profiles = routing_catalog_module.build_builtin_tool_profiles
build_progressive_memory_retrieval_policy = routing_catalog_module.build_progressive_memory_retrieval_policy
format_agent_profiles = routing_catalog_module.format_agent_profiles
format_tool_profiles = routing_catalog_module.format_tool_profiles
capability_registry_module = importlib.import_module("capability_registry")
CapabilityRegistry = capability_registry_module.CapabilityRegistry
CapabilityType = capability_registry_module.CapabilityType
build_default_capability_registry = capability_registry_module.build_default_capability_registry

logger = get_logger(__name__)


def _clone_short_term_memory(memory):
    """Create a fresh session service with the same settings."""
    if not isinstance(memory, VeadkShortTermMemory):
        return memory

    memory_cls = ShortTermMemory if getattr(memory, "backend", "") == "api" else memory.__class__
    return memory_cls(
        backend=memory.backend,
        backend_configs=dict(memory.backend_configs),
        db_kwargs=dict(memory.db_kwargs),
        db_url=memory.db_url,
        local_database_path=memory.local_database_path,
        after_load_memory_callback=memory.after_load_memory_callback,
    )


class _BackgroundEventLoop:
    """Runs async planner dependencies on one stable event loop."""

    def __init__(self, name: str):
        self._name = name
        self._ready = threading.Event()
        self._closed = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._loop is None:
            raise RuntimeError(f"{name} event loop failed to start.")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def run(self, coro):
        if self._closed:
            coro.close()
            raise RuntimeError(f"{self._name} event loop is closed.")
        loop = self._loop
        if loop is None:
            coro.close()
            raise RuntimeError(f"{self._name} event loop is not ready.")
        try:
            future = asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception:
            coro.close()
            raise
        return future.result()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=5)


@dataclass(frozen=True)
class SubAgentEndpoint:
    agent_name: str
    base_url: str
    description: str
    agent_card_id: str
    agent_card: AgentCard | None = None
    auth_config: dict | None = None
    source: str = ""


class PlanningTask(BaseModel):
    sub_task_id: str = Field(description="步骤 ID，由系统自动生成，由从 '1' 开始递增。")
    sub_task_name: str = Field(description="精准简洁概括该子任务主要作用的中文名称。")
    sub_agent: str = Field(default="", description="兼容旧计划的 A2A 子 agent 名称；A2A 任务必须填写。")
    capability_type: str = Field(
        default=CapabilityType.A2A.value,
        description="能力类型。兼容旧计划时默认为 a2a；可选 a2a、mcp、skills_sandbox、ai_search、enterprise_knowledge、file_qa、multimodal、personal_task、summary。",  # noqa: E501
    )
    capability_name: str = Field(
        default="",
        description="能力名称。兼容旧计划时与 sub_agent 相同；非 A2A 能力使用 registry 中的能力名。MCP 工具使用 '<server_id>.<tool_name>'。",  # noqa: E501
    )
    task_prompt: str = Field(description="交给目标能力的完整执行指令。")
    deps: list[str] = Field(default_factory=list, description="依赖的 step_id 列表。")
    metadata: dict = Field(
        default_factory=dict,
        description=(
            "Adapter 入参。MCP 必填 metadata.arguments；"
            "skills_sandbox 必填 metadata.skill_id 与 metadata.inputs；"
            "其它能力可留空。"
        ),
    )


class PlanningResult(BaseModel):
    task_list: list[PlanningTask] = Field(description="规划的任务分解执行步骤")


def before_model_callback(callback_context: CallbackContext, llm_request: LlmRequest) -> Optional[LlmResponse]:
    logger.info("event=llm.call_prepared agent_name={}", callback_context.agent_name)
    logger.debug("event=llm.call_prepared.request agent_name={} request={}", callback_context.agent_name, llm_request)
    return None


class PlanAgent:
    APP_NAME = "superagent"

    def __init__(
        self,
        sub_agent_list: list[SubAgentEndpoint],
        capabilities: SupervisorCapabilities | None = None,
        capability_registry: CapabilityRegistry | None = None,
    ):
        self.sub_agents = sub_agent_list
        self.capability_registry = capability_registry or build_default_capability_registry(sub_agent_list)
        self.capabilities = capabilities or build_superagent_capabilities()
        self.APP_NAME = self.capabilities.app_name
        self.short_term_memory = (
            _clone_short_term_memory(self.capabilities.short_term_memory)
            if capabilities is not None
            else self.capabilities.short_term_memory
        )
        self.long_term_memory = self.capabilities.long_term_memory
        self.knowledgebase = self.capabilities.knowledgebase
        self.assurance_settings = load_assurance_settings()
        self.assurance_metrics_by_task: dict[str, AssuranceMetrics] = {}
        self.agent = self._build_agent()
        self.runner = Runner(
            agent=self.agent,
            session_service=self.short_term_memory.session_service,
            memory_service=self.long_term_memory,
            app_name=self.APP_NAME,
        )
        self.validator_agent = self._build_validator_agent()
        self.validator_runner = Runner(
            agent=self.validator_agent,
            session_service=self.short_term_memory.session_service,
            memory_service=self.long_term_memory,
            app_name=f"{self.APP_NAME}-validator",
        )
        self._runner_loop = _BackgroundEventLoop("planning-agent-runner")
        self.task_server_client: AppCenterClient = AppCenterClient()
        self._account_runner_cache: dict[str, tuple[Runner, Runner]] = {}

    def _build_supervisor_instruction(self) -> str:
        registry_lines = self.capability_registry.describe_for_planner()
        summary_agent_line = " - summary_agent [summary]：特殊本地汇总节点，用于汇总多个子任务结果并生成最终答案。"
        agent_profile_lines = format_agent_profiles(build_agent_routing_profiles(self.sub_agents))
        dispatch_lines = "\n".join(part for part in (registry_lines, summary_agent_line, agent_profile_lines) if part)
        tool_lines = format_tool_profiles(build_builtin_tool_profiles())
        memory_policy = build_progressive_memory_retrieval_policy()
        return f"""
    你是 Planning Agent，负责把用户目标拆成可由 A2A sub_agent 执行的 DAG 计划。

    {build_superagent_system_constraints()}

    可用能力：
    {dispatch_lines}

    可用 tools：
    {tool_lines}

    {memory_policy}

    输出要求：
    1. 只输出符合 PlanningResult 的结构化结果，不要输出 Markdown、解释、寒暄、总结或额外字段。
    2. task_list 必须包含完成用户目标所需的全部可执行步骤；能由一个 sub_agent 完成的任务不要过度拆分。
    3. sub_task_id 使用从 "1" 开始递增的字符串；deps 只能引用已经出现过的 sub_task_id，不能引用未来步骤，不能形成循环。
    4. A2A 任务必须把 sub_agent 设置为可用能力中的 A2A 能力名称；非 A2A 任务应设置 capability_type 和 capability_name，名称必须完全一致，不得编造、翻译或改写；summary_agent 只能作为特殊汇总节点使用。
    5. sub_task_name 使用简洁中文短语，精准概括该步骤目标。
    6. task_prompt 必须是可以直接发送给对应 sub_agent 的完整指令，
       包含目标、必要输入、边界条件、期望输出格式或质量要求。
    7. 对有依赖的步骤，task_prompt 要明确说明
       “基于依赖步骤的结果继续处理”，
       但不要臆造依赖结果内容；执行器会自动注入上游结果。
    8. 保留用户明确给出的时间、地点、对象、账号、范围、格式、
       语言、成功标准等约束；缺失但执行必须需要的信息，
       做最小合理假设并写入 task_prompt。
    9. 不要创建只用于说明、等待或人工确认的步骤。
    10. 如果多个步骤互不依赖，应让 deps 为空以允许并行执行；只有真实数据或执行顺序依赖时才设置 deps。
    11. 当用户最初问题需要综合多个子任务结果才能形成最终答案时，必须在 task_list 末尾添加一个 summary_agent 节点；该节点 deps 必须包含所有需要汇总的上游子任务，task_prompt 要说明如何根据用户最初问题汇总最终答案。
    12. 如果某个上游子 agent 已经能直接产出用户需要的最终答案，或者任务只有一个可执行步骤且无需再汇总，不要添加 summary_agent 节点。
    13. 涉及本地文件、Shell、Python/代码执行、进程、端口、Docker/K8s、系统资源等当前 runtime 越界风险的任务，禁止规划为 SuperAgent 本体执行；必须规划为 skills sandbox / sandbox_delegate 或远程 A2A/MCP 受控能力。
    14. 选 mcp 类能力时，capability_name 必须使用 "<server_id>.<tool_name>" 全限定形式，并把工具参数填入 metadata.arguments；不要把参数塞进 task_prompt。
    15. 选 skills_sandbox 类能力时，必须在 metadata 中填写 skill_id、inputs、idriver_workdir、expected_artifacts；destructive 操作必须显式设置 metadata.destructive=true。
    """.strip()  # noqa: E501

    def _build_agent(self, long_term_memory=None):
        long_term_memory = self.long_term_memory if long_term_memory is None else long_term_memory
        return Agent(
            name="planning_agent",
            description=("接收用户任务，进行任务拆分，并将子任务分发给合适的 A2A sub_agent。"),
            instruction=self._build_supervisor_instruction(),
            model_extra_config={"response_format": PlanningResult},
            tools=list(self.capabilities.builtin_tools),
            before_model_callback=before_model_callback,
            short_term_memory=self.short_term_memory,
            long_term_memory=long_term_memory,
            knowledgebase=self.knowledgebase,
            auto_save_session=self.capabilities.auto_save_session,
            skills=self.capabilities.skills,
            skills_mode=self.capabilities.skills_mode,
            enable_dynamic_load_skills=self.capabilities.enable_dynamic_load_skills,
            enable_skills_checklist=self.capabilities.enable_skills_checklist,
        )

    def _build_validator_instruction(self) -> str:
        return """
    你是独立的 Planning Validator，只负责校验候选计划是否可信。

    输出要求：
    1. 只输出符合 PlanningValidationReport 的 JSON，
       不要输出 Markdown、解释或额外字段。
    2. 必须分别校验 factuality、consistency、logic、boundary 四个维度。
    3. 如果候选计划中存在未验证事实、与任务锚点冲突、逻辑跳步、
       越权操作、要求 SuperAgent 直接访问文件系统/Shell/系统资源，
       approved 必须为 false。
    4. issues 必须列出明确问题；rewrite_guidance 必须给出下一轮改写重点。
    """.strip()

    def _build_validator_agent(self, long_term_memory=None):
        long_term_memory = self.long_term_memory if long_term_memory is None else long_term_memory
        return Agent(
            name="planning_validator",
            description="独立校验 Planning Agent 输出的候选计划。",
            instruction=self._build_validator_instruction(),
            model_extra_config={"response_format": PlanningValidationReport},
            short_term_memory=self.short_term_memory,
            long_term_memory=long_term_memory,
            knowledgebase=self.knowledgebase,
        )

    def _parse_plan_response(self, plan) -> dict:
        if isinstance(plan, PlanningResult):
            return plan.model_dump()
        if isinstance(plan, BaseModel):
            plan = plan.model_dump()
        if isinstance(plan, dict):
            return copy.deepcopy(plan)
        if not isinstance(plan, str):
            raise ValueError(f"Planning response must be JSON object, got {type(plan).__name__}.")

        text = plan.strip()
        if not text:
            raise ValueError("Planning response is empty.")

        errors = []
        for candidate in self._json_object_candidates(text):
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError as exc:
                errors.append(str(exc))
                continue
            if not isinstance(parsed, dict):
                raise ValueError("Planning response JSON must be an object.")
            return parsed

        preview = text.replace("\n", "\\n")[:500]
        raise ValueError(
            f"Planning response does not contain a valid JSON object: {preview}. Parse errors: {'; '.join(errors[:3])}"
        )

    def _canonicalize_plan_json(self, plan) -> str:
        if isinstance(plan, str):
            text = plan.strip()
            try:
                result = json.loads(text)
            except json.JSONDecodeError:
                result = self._parse_plan_response(plan)
                task_list = result.get("task_list")
                if not isinstance(task_list, list):
                    raise ValueError("Planning response JSON must contain a task_list array.")
                return json.dumps(result, ensure_ascii=False)
            if not isinstance(result, dict):
                raise ValueError("Planning response JSON must be an object.")
            task_list = result.get("task_list")
            if not isinstance(task_list, list):
                raise ValueError("Planning response JSON must contain a task_list array.")
            return text

        result = self._parse_plan_response(plan)
        task_list = result.get("task_list")
        if not isinstance(task_list, list):
            raise ValueError("Planning response JSON must contain a task_list array.")
        return json.dumps(result, ensure_ascii=False)

    def _extract_first_json_object(self, text: str) -> str:
        for start, char in enumerate(text):
            if char != "{":
                continue

            depth = 0
            in_string = False
            escaped = False
            for index in range(start, len(text)):
                current = text[index]
                if in_string:
                    if escaped:
                        escaped = False
                    elif current == "\\":
                        escaped = True
                    elif current == '"':
                        in_string = False
                    continue

                if current == '"':
                    in_string = True
                elif current == "{":
                    depth += 1
                elif current == "}":
                    depth -= 1
                    if depth == 0:
                        return text[start : index + 1]

        return ""

    def _json_object_candidates(self, text: str) -> list[str]:
        candidates = [text.strip()]
        candidates.extend(
            match.group(1).strip()
            for match in re.finditer(
                r"```(?:json)?\s*(.*?)```",
                text,
                re.DOTALL | re.IGNORECASE,
            )
        )
        extracted = self._extract_first_json_object(text)
        if extracted:
            candidates.append(extracted)

        deduped: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            deduped.append(candidate)
        return deduped

    def _parse_model_response(
        self,
        response,
        model_cls: type[BaseModel],
        response_name: str,
    ):
        if isinstance(response, model_cls):
            return response
        if isinstance(response, BaseModel):
            return model_cls.model_validate(response.model_dump())
        if isinstance(response, dict):
            return model_cls.model_validate(copy.deepcopy(response))
        if not isinstance(response, str):
            raise ValueError(f"{response_name} response must be JSON object, got {type(response).__name__}.")

        text = response.strip()
        if not text:
            raise ValueError(f"{response_name} response is empty.")

        errors = []
        for candidate in self._json_object_candidates(text):
            try:
                return model_cls.model_validate_json(candidate)
            except ValueError as exc:
                errors.append(str(exc))

        preview = text.replace("\n", "\\n")[:500]
        raise ValueError(
            f"{response_name} response does not contain valid "
            f"{model_cls.__name__} JSON: {preview}. "
            f"Parse errors: {'; '.join(errors[:3])}"
        )

    def _prefix_task_ids(self, plan, task_id: str) -> str:
        result = self._parse_plan_response(plan)
        task_list = result.get("task_list")
        if not isinstance(task_list, list):
            raise ValueError("Planning response JSON must contain a task_list array.")

        for task in task_list:
            if not isinstance(task, dict):
                raise ValueError("Each planning task must be a JSON object.")
            original_sub_id = task["sub_task_id"]
            task["sub_task_id"] = f"{task_id}_{original_sub_id}"
            task["deps"] = [f"{task_id}_{dep}" for dep in task.get("deps", [])]
        return json.dumps(result, ensure_ascii=False)

    def exec_plan_task(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ):
        account_id = resolve_account_id(account_id)
        try:
            req = CreateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                prompt=prompt,
                model=os.getenv("MODEL_AGENT_NAME", "unknow"),
                mode="automatic",
                task_name=task_id,
            )
            resp = self.task_server_client.create_task(req)
            logger.info(
                "event=planner.task_created task_id={} account_id={} user_id={} session_id={}",
                task_id,
                account_id,
                user_id,
                session_id,
            )
            logger.debug("event=planner.task_created.response task_id={} response={}", task_id, resp)
            planner_session_id = f"plan_s_{task_id}"
            self._ensure_planner_session(
                user_id=user_id,
                source_session_id=session_id,
                planner_session_id=planner_session_id,
                task_id=task_id,
            )
            resp = self._run_guarded_planning(
                account_id=account_id,
                user_id=user_id,
                session_id=planner_session_id,
                task_id=task_id,
                prompt=prompt,
            )
            resp = self._prefix_task_ids(resp, task_id)
            logger.info(
                "event=planner.plan_generated task_id={} account_id={} user_id={} response_chars={}",
                task_id,
                account_id,
                user_id,
                len(str(resp)),
            )
            logger.debug("event=planner.plan_generated.response task_id={} response={}", task_id, resp)
            req = UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                plan_type="superagent",
                plan=resp,
            )
            resp = self.task_server_client.update_task(req)
            logger.info(
                "event=planner.task_updated task_id={} account_id={} user_id={} plan_type=superagent",
                task_id,
                account_id,
                user_id,
            )
            logger.debug("event=planner.task_updated.response task_id={} response={}", task_id, resp)
        except Exception:
            logger.exception("event=planner.failed task_id={} account_id={} user_id={}", task_id, account_id, user_id)
            req = UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=session_id,
                task_id=task_id,
                plan_type="superagent",
                status="failed",
            )
            try:
                resp = self.task_server_client.update_task(req)
                logger.info(
                    "event=planner.task_marked_failed task_id={} account_id={} user_id={}",
                    task_id,
                    account_id,
                    user_id,
                )
                logger.debug("event=planner.task_marked_failed.response task_id={} response={}", task_id, resp)
            except Exception:
                logger.exception(
                    "event=planner.mark_failed_error task_id={} account_id={} user_id={}",
                    task_id,
                    account_id,
                    user_id,
                )

    def _ensure_planner_session(
        self,
        *,
        user_id: str,
        source_session_id: str,
        planner_session_id: str,
        task_id: str,
    ) -> None:
        self._run_on_runner_loop(
            ensure_agent_session(
                session_service=self.short_term_memory.session_service,
                app_name=self.APP_NAME,
                user_id=user_id,
                session_id=planner_session_id,
                state={
                    "taskId": task_id,
                    "sourceSessionId": source_session_id,
                },
                logger=logger,
            )
        )

    def generate_plan(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ) -> str:
        return self._run_guarded_planning(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            task_id=task_id,
            prompt=prompt,
        )

    def _run_on_runner_loop(self, coro):
        runner_loop = getattr(self, "_runner_loop", None)
        if runner_loop is None:
            runner_loop = _BackgroundEventLoop("planning-agent-runner")
            self._runner_loop = runner_loop
        return runner_loop.run(coro)

    def _run_runner(
        self,
        *,
        messages: str,
        session_id: str,
        user_id: str,
        runner: Runner | None = None,
    ) -> str:
        return self._run_runner_with(
            runner or self.runner,
            messages=messages,
            session_id=session_id,
            user_id=user_id,
        )

    def _run_runner_with(self, runner: Runner, *, messages: str, session_id: str, user_id: str) -> str:
        return self._run_on_runner_loop(runner.run(messages=messages, session_id=session_id, user_id=user_id))

    def _run_many_runner(
        self,
        *,
        prompts: Iterable[str],
        session_id: str,
        user_id: str,
        runner: Runner | None = None,
    ) -> list[str]:
        prompts = list(prompts)
        runner = runner or self.runner
        assert runner is not None  # set unconditionally in __init__; narrow for pyright

        async def _gather_runs() -> list[str]:
            coroutines = [
                runner.run(
                    messages=prompt,
                    session_id=f"{session_id}:sc:{index}",
                    user_id=user_id,
                )
                for index, prompt in enumerate(prompts, start=1)
            ]
            return await asyncio.gather(*coroutines)

        return self._run_on_runner_loop(_gather_runs())

    def _run_validator(
        self,
        *,
        messages: str,
        session_id: str,
        user_id: str,
        runner: Runner | None = None,
    ) -> PlanningValidationReport:
        runner = runner or getattr(self, "validator_runner", None) or self.runner
        response = self._run_runner_with(
            runner,
            messages=messages,
            session_id=session_id,
            user_id=user_id,
        )
        return self._parse_model_response(response, PlanningValidationReport, "Planning validator")

    def _run_reflection(
        self,
        *,
        messages: str,
        session_id: str,
        user_id: str,
        runner: Runner | None = None,
    ) -> ReflectionReport:
        response = self._run_runner(
            messages=messages,
            session_id=session_id,
            user_id=user_id,
            runner=runner,
        )
        return self._parse_model_response(response, ReflectionReport, "Reflection")

    def _get_runners_for_account(self, account_id: str) -> tuple[Runner, Runner]:
        base_runner = getattr(self, "runner", None)
        base_validator_runner = getattr(self, "validator_runner", base_runner)
        capabilities = getattr(self, "capabilities", None)
        memory_getter = getattr(capabilities, "long_term_memory_for_account", None)
        if memory_getter is None:
            return base_runner, base_validator_runner
        scoped_memory = memory_getter(account_id)
        if scoped_memory is getattr(self, "long_term_memory", None):
            return base_runner, base_validator_runner

        cache_key = account_id or "__unknown__"
        cache = getattr(self, "_account_runner_cache", None)
        if cache is None:
            self._account_runner_cache = {}
            cache = self._account_runner_cache
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        agent = self._build_agent(long_term_memory=scoped_memory)
        runner = Runner(
            agent=agent,
            session_service=self.short_term_memory.session_service,
            memory_service=scoped_memory,
            app_name=self.APP_NAME,
        )
        validator_agent = self._build_validator_agent(long_term_memory=scoped_memory)
        validator_runner = Runner(
            agent=validator_agent,
            session_service=self.short_term_memory.session_service,
            memory_service=scoped_memory,
            app_name=f"{self.APP_NAME}-validator",
        )
        cache[cache_key] = (runner, validator_runner)
        return runner, validator_runner

    def _run_guarded_planning(
        self,
        *,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ) -> str:
        settings = getattr(self, "assurance_settings", load_assurance_settings())
        runner, validator_runner = self._get_runners_for_account(account_id)
        task_anchor = build_task_anchor(
            task_id=task_id,
            session_id=session_id,
            user_id=user_id,
            account_id=account_id,
            original_prompt=prompt,
        )
        prompts = [
            build_self_consistency_prompt(
                task_anchor=task_anchor,
                path_index=index,
                total_paths=settings.self_consistency_paths,
            )
            for index in range(1, settings.self_consistency_paths + 1)
        ]
        raw_candidates = self._run_many_runner(
            prompts=prompts,
            session_id=session_id,
            user_id=user_id,
            runner=runner,
        )
        # Self-consistency: drop unparseable / malformed candidates instead
        # of letting one bad output crash the whole planning round. Mirrors
        # the degrade-silently contract in session_summarizer._parse_envelope
        # — bad candidates lose their vote, but the planner keeps running.
        candidates: list[str] = []
        parse_failures = 0
        for index, raw in enumerate(raw_candidates):
            try:
                candidates.append(self._canonicalize_plan_json(raw))
            except (ValueError, json.JSONDecodeError) as exc:
                parse_failures += 1
                logger.warning(
                    "event=planner.candidate_parse_failed path_index={} total_paths={} err_class={} err={}",
                    index + 1,
                    len(raw_candidates),
                    exc.__class__.__name__,
                    str(exc)[:200],
                )
        if not candidates:
            logger.warning(
                "event=planner.no_valid_consensus paths={} parse_failures={} threshold={:.2f}",
                len(raw_candidates),
                parse_failures,
                settings.fact_vote_threshold,
            )
            # No candidate survived parsing — return an empty plan rather
            # than passing junk to the executor. The executor treats
            # task_list=[] as "nothing to run", which is the safe
            # degradation (caller will surface the empty plan to the user).
            return json.dumps({"task_list": []}, ensure_ascii=False)
        consensus = select_consensus_plan(candidates, threshold=settings.fact_vote_threshold)
        selected_plan = consensus.selected_plan_json
        validation_attempts = 0
        validation_passes = 0
        rewrite_rounds_used = 0
        if not settings.dual_validation_enabled:
            self._record_assurance_metrics(
                task_id=task_id,
                settings=settings,
                consensus=consensus,
                validation_attempts=validation_attempts,
                validation_passes=validation_passes,
                rewrite_rounds_used=rewrite_rounds_used,
            )
            return selected_plan

        report = self._run_validator(
            messages=build_validation_prompt(
                task_anchor=task_anchor,
                candidate_plan_json=selected_plan,
                consensus_facts=consensus.consensus_facts,
            ),
            session_id=f"{session_id}:validator",
            user_id=user_id,
            runner=validator_runner,
        )
        validation_attempts += 1
        validation_passes += int(report.approved)
        for round_index in range(1, settings.reflection_rounds + 1):
            if report.approved:
                break
            rewrite_rounds_used = round_index
            reflection = self._run_reflection(
                messages=build_reflection_prompt(
                    task_anchor=task_anchor,
                    candidate_plan_json=selected_plan,
                    report=report,
                    round_index=round_index,
                    total_rounds=settings.reflection_rounds,
                ),
                session_id=f"{session_id}:reflection:{round_index}",
                user_id=user_id,
                runner=runner,
            )
            selected_plan = self._run_runner(
                messages=build_rewrite_prompt(
                    task_anchor=task_anchor,
                    candidate_plan_json=selected_plan,
                    report=report,
                    reflection=reflection,
                ),
                session_id=f"{session_id}:rewrite:{round_index}",
                user_id=user_id,
                runner=runner,
            )
            selected_plan = self._canonicalize_plan_json(selected_plan)
            report = self._run_validator(
                messages=build_validation_prompt(
                    task_anchor=task_anchor,
                    candidate_plan_json=selected_plan,
                    consensus_facts=consensus.consensus_facts,
                ),
                session_id=f"{session_id}:validator:{round_index}",
                user_id=user_id,
                runner=validator_runner,
            )
            validation_attempts += 1
            validation_passes += int(report.approved)
        self._record_assurance_metrics(
            task_id=task_id,
            settings=settings,
            consensus=consensus,
            validation_attempts=validation_attempts,
            validation_passes=validation_passes,
            rewrite_rounds_used=rewrite_rounds_used,
        )
        return selected_plan

    def _record_assurance_metrics(
        self,
        *,
        task_id: str,
        settings,
        consensus,
        validation_attempts: int,
        validation_passes: int,
        rewrite_rounds_used: int,
    ) -> None:
        total_paths = max(len(consensus.candidates), 1)
        total_candidate_facts = sum(len(candidate.facts) for candidate in consensus.candidates)
        avg_candidate_fact_count = total_candidate_facts / total_paths if total_paths else 0.0
        consensus_fact_ratio = (
            len(consensus.consensus_facts) / avg_candidate_fact_count if avg_candidate_fact_count > 0 else 0.0
        )
        selected_candidate = max(consensus.candidates, key=lambda item: (item.score, -item.index))
        selected_plan_support_count = sum(
            1 for candidate in consensus.candidates if candidate.plan_json == selected_candidate.plan_json
        )
        plan_support_ratio = selected_plan_support_count / total_paths if total_paths > 0 else 0.0
        selected_candidate_score_ratio = selected_candidate.score / max(len(selected_candidate.facts), 1)
        validation_pass_rate = validation_passes / validation_attempts if validation_attempts > 0 else 0.0
        metrics = AssuranceMetrics(
            self_consistency_paths=settings.self_consistency_paths,
            plan_support_ratio=round(plan_support_ratio, 4),
            consensus_fact_ratio=round(consensus_fact_ratio, 4),
            selected_candidate_score_ratio=round(selected_candidate_score_ratio, 4),
            validation_attempts=validation_attempts,
            validation_pass_rate=round(validation_pass_rate, 4),
            rewrite_rounds_used=rewrite_rounds_used,
        )
        self.assurance_metrics_by_task[task_id] = metrics
        logger.info(
            "event=planner.assurance_metrics task_id={} paths={} plan_support_ratio={:.4f} "
            "consensus_fact_ratio={:.4f} selected_candidate_score_ratio={:.4f} "
            "validation_attempts={} validation_pass_rate={:.4f} rewrite_rounds_used={}",
            task_id,
            metrics.self_consistency_paths,
            metrics.plan_support_ratio,
            metrics.consensus_fact_ratio,
            metrics.selected_candidate_score_ratio,
            metrics.validation_attempts,
            metrics.validation_pass_rate,
            metrics.rewrite_rounds_used,
        )

    async def _close_async_resources(self) -> None:
        await close_session_service(self.short_term_memory.session_service)

    def close(self) -> None:
        runner_loop = getattr(self, "_runner_loop", None)
        if runner_loop is not None:
            try:
                self._run_on_runner_loop(self._close_async_resources())
            except Exception as exc:
                logger.warning("event=planner.close_failed error={}", str(exc))
            runner_loop.close()
            self._runner_loop = None
