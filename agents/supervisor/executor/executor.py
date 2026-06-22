from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, NotRequired, TypedDict
from uuid import uuid4

import httpx
from a2a.client import A2AClient
from a2a.types import (
    GetTaskRequest,
    MessageSendParams,
    SendMessageRequest,
    TaskQueryParams,
)

try:
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.state import CompiledStateGraph
except ModuleNotFoundError:
    END = "__end__"
    START = "__start__"

    class CompiledStateGraph:
        def __init__(self, nodes: dict[str, Any]):
            self._nodes = nodes

        async def ainvoke(self, state: dict[str, Any]) -> dict[str, Any]:
            current = dict(state)
            current.setdefault("results", {})
            current.setdefault("node_status", {})
            for node in self._nodes.values():
                updates = await node(current)
                current["results"].update(updates.get("results", {}))
                current["node_status"].update(updates.get("node_status", {}))
                if "summary" in updates:
                    current["summary"] = updates["summary"]
            return current

        def get_graph(self):
            class _GraphView:
                @staticmethod
                def print_ascii() -> None:
                    return None

            return _GraphView()

    class StateGraph:
        def __init__(self, *_args, **_kwargs):
            self._nodes: dict[str, Any] = {}

        def add_node(self, name: str, node: Any) -> None:
            self._nodes[name] = node

        def add_edge(self, *_args, **_kwargs) -> None:
            return None

        def compile(self) -> CompiledStateGraph:
            return CompiledStateGraph(self._nodes)


from capability_registry import (
    AdapterRequest,
    CapabilityAdapter,
    CapabilityDescriptor,
    CapabilityRegistry,
    CapabilityType,
    build_default_capability_registry,
)
from observability import get_current_trace_id, get_observability, record_adapter_result
from veadk.utils.logger import get_logger

from account import resolve_account_id
from capabilities import SupervisorCapabilities
from client.app_center_client import (
    AppCenterClient,
    RuntimeArtifactEvent,
    RuntimeUpdate,
    UpdateTaskRequest,
)
from context_engine import (
    build_dependency_context,
    build_subtask_message,
    load_context_budget,
)
from harness import ToolPermissionMatrix
from planner.planner import SubAgentEndpoint
from summary.summary import SUMMARY_AGENT_NAME, SummaryAgent

logger = get_logger(__name__)

_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))


class SubAgentTerminalError(RuntimeError):
    """Raised when a sub-agent task reaches a failed terminal state."""


@dataclass
class PlanningTask:
    step_id: str
    sub_agent: str
    task_prompt: str
    sub_task_name: str = ""
    deps: list[str] = field(default_factory=list)
    capability_type: str = CapabilityType.A2A.value
    capability_name: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecutionRoundResult:
    results: dict[str, str]
    node_status: dict[str, str]
    failed_steps: list[str]
    error_message: str = ""


def _merge_dicts(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged = dict(left)
    merged.update(right)
    return merged


def _result_preview(value: Any, *, limit: int = 240) -> str:
    text = "" if value is None else str(value)
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


class ExecutorGraphState(TypedDict):
    task_id: str
    results: Annotated[dict[str, str], _merge_dicts]
    node_status: Annotated[dict[str, str], _merge_dicts]
    summary: NotRequired[str]


class Executor:
    def __init__(
        self,
        sub_agent_list: list[SubAgentEndpoint],
        webhook_url: str = "http://localhost:8000/webhook",
        webhook_url_api_key: str = "",
        summary_agent: SummaryAgent | None = None,
        capabilities: SupervisorCapabilities | None = None,
        capability_registry: CapabilityRegistry | None = None,
        adapters: dict[str, CapabilityAdapter] | None = None,
        progress_bus: Any = None,
    ):
        self.capabilities = capabilities
        self.progress_bus = progress_bus
        self.sub_agent_map = {agent.agent_name: agent for agent in sub_agent_list}
        self.capability_registry = capability_registry or build_default_capability_registry(sub_agent_list)
        self.adapters: dict[str, CapabilityAdapter] = dict(adapters or {})
        if capabilities is not None:
            mcp_exec = getattr(capabilities, "mcp_executor_adapter", None)
            if mcp_exec is not None:
                self.adapters.setdefault(CapabilityType.MCP.value, mcp_exec)
            sandbox_exec = getattr(capabilities, "sandbox_executor_adapter", None)
            if sandbox_exec is not None:
                self.adapters.setdefault(CapabilityType.SKILLS_SANDBOX.value, sandbox_exec)
            file_qa_exec = getattr(capabilities, "file_qa_executor_adapter", None)
            if file_qa_exec is not None:
                self.adapters.setdefault(CapabilityType.FILE_QA.value, file_qa_exec)
            multimodal_exec = getattr(capabilities, "multimodal_executor_adapter", None)
            if multimodal_exec is not None:
                self.adapters.setdefault(CapabilityType.MULTIMODAL.value, multimodal_exec)
        self.result_cache: dict[str, dict[str, str]] = {}
        self.status_cache: dict[str, dict[str, str]] = {}
        self.error_cache: dict[str, dict[str, str]] = {}
        self.task_plan: list[PlanningTask] = []
        self.task_map: dict[str, PlanningTask] = {}
        self.graph: CompiledStateGraph | None = None
        self.account_id = ""
        self.user_id = ""
        self.session_id = ""
        self.original_prompt = ""
        self.summary_agent = summary_agent
        self._owns_summary_agent = summary_agent is None
        self._agent_card_cache: dict[str, Any] = {}
        self.root_task_prompt: str = ""
        self.context_budget = load_context_budget()
        self.permission_matrix = ToolPermissionMatrix.from_env()
        self.webhook_url = webhook_url
        self.webhook_url_api_key = webhook_url_api_key
        self.task_server_client: AppCenterClient = AppCenterClient()

    def register_capability(self, capability: CapabilityDescriptor) -> None:
        self.capability_registry.register(capability)

    def register_adapter(
        self,
        capability_type: CapabilityType | str,
        adapter: CapabilityAdapter,
    ) -> None:
        type_value = capability_type.value if isinstance(capability_type, CapabilityType) else str(capability_type)
        self.adapters[type_value] = adapter

    async def claw_invoke_node(
        self,
        user_id: str,
        account_id: str,
        task_id: str,
        step_id: str,
        agent_name: str,
    ) -> dict[str, Any]:
        endpoint = self.sub_agent_map.get(agent_name)
        if endpoint is None:
            raise ValueError(f"Unknown sub agent: {agent_name}")

        planning_task = self.task_map.get(step_id)
        if planning_task is None:
            raise ValueError(f"Unknown planning step: {step_id}")
        self.permission_matrix.enforce(planning_task.task_prompt)

        task_results = self.result_cache.setdefault(task_id, {})
        dependency_context = build_dependency_context(
            deps=planning_task.deps,
            task_results=task_results,
            budget=self.context_budget,
        )
        message_text = build_subtask_message(
            root_goal=self.root_task_prompt or planning_task.task_prompt,
            step_id=planning_task.step_id,
            subtask_name=planning_task.sub_task_name,
            subtask_prompt=planning_task.task_prompt,
            dependency_context=dependency_context,
        )
        logger.info(
            "event=executor.step_dispatched task_id={} step_id={} task_prompt_chars={} context_chars={}",
            task_id,
            step_id,
            len(planning_task.task_prompt),
            len(dependency_context),
        )
        logger.debug(
            "event=executor.step_dispatched.payload task_id={} step_id={} task_prompt={} context={}",
            task_id,
            step_id,
            planning_task.task_prompt,
            dependency_context,
        )
        result = await self._dispatch_to_sub_agent(
            endpoint=endpoint,
            subtask=planning_task.task_prompt,
            context=message_text,
        )
        logger.info(
            "event=executor.step_completed task_id={} step_id={} state={} artifact_id={}",
            task_id,
            step_id,
            result.get("state"),
            result.get("artifact_id"),
        )
        logger.debug("event=executor.step_completed.payload task_id={} step_id={} result={}", task_id, step_id, result)
        task_results[step_id] = result["result"]
        self.status_cache.setdefault(task_id, {})[step_id] = result["state"]
        return result

    def build_graph(
        self,
        account_id: str,
        user_id: str,
        planning_input: dict[str, Any] | str,
        session_id: str = "",
        original_prompt: str = "",
        root_task_prompt: str = "",
    ) -> CompiledStateGraph:
        account_id = resolve_account_id(account_id)
        self.account_id = account_id
        self.user_id = user_id
        self.session_id = session_id
        self.original_prompt = original_prompt
        self.root_task_prompt = (root_task_prompt or original_prompt).strip()
        self.task_plan = self._parse_planning_input(planning_input)
        self.task_map = {task.step_id: task for task in self.task_plan}
        self._validate_task_plan(self.task_plan)

        builder = StateGraph(ExecutorGraphState)
        for task in self.task_plan:
            builder.add_node(
                self._build_node_name(task),
                self._create_langgraph_node(account_id=account_id, user_id=user_id, task=task),
            )

        downstream_steps = {dep for task in self.task_plan for dep in task.deps}
        for task in self.task_plan:
            node_id = self._build_node_name(task)
            if not task.deps:
                builder.add_edge(START, node_id)
            else:
                builder.add_edge(
                    [self._build_node_name(self.task_map[dep]) for dep in task.deps],
                    node_id,
                )

            if task.step_id not in downstream_steps:
                builder.add_edge(node_id, END)

        self.graph = builder.compile()
        return self.graph

    async def _emit_progress(
        self,
        *,
        event_type: str,
        account_id: str,
        task_id: str,
        task: PlanningTask | None = None,
        status: str = "",
        payload: dict[str, Any] | None = None,
    ) -> None:
        bus = self.progress_bus
        if bus is None:
            return
        try:
            from progress_bus import ProgressEvent
        except ImportError:
            return
        event = ProgressEvent(
            event_type=event_type,
            account_id=account_id,
            task_id=task_id,
            step_id=task.step_id if task else "",
            status=status,
            capability_type=task.capability_type if task else "",
            capability_name=task.capability_name if task else "",
            payload=dict(payload or {}),
            trace_id=get_current_trace_id(),
        )
        try:
            await bus.publish(event)
        except Exception:  # pragma: no cover - progress is best-effort
            logger.debug("event=executor.progress_publish_failed task_id={}", task_id)

    async def execute(self, task_id: str) -> ExecutorGraphState:
        if self.graph is None:
            raise ValueError("Graph has not been built yet.")

        await self._emit_progress(
            event_type="task.started",
            account_id=self.account_id,
            task_id=task_id,
            status="running",
            payload={"step_count": len(self.task_plan)},
        )
        try:
            self.result_cache[task_id] = {}
            self.status_cache[task_id] = {}
            self.error_cache[task_id] = {}
            final_state = await self.graph.ainvoke(
                {
                    "task_id": task_id,
                    "results": {},
                    "node_status": {},
                }
            )
            await self._emit_progress(
                event_type="task.completed",
                account_id=self.account_id,
                task_id=task_id,
                status="completed",
                payload={"node_status": dict(self.status_cache.get(task_id, {}))},
            )
            return final_state
        except Exception as exc:
            await self._emit_progress(
                event_type="task.completed",
                account_id=self.account_id,
                task_id=task_id,
                status="failed",
                payload={"error_class": exc.__class__.__name__, "error_message": str(exc)[:512]},
            )
            raise
        finally:
            if self._owns_summary_agent:
                self.close()

    async def execute_round(self, task_id: str) -> ExecutionRoundResult:
        try:
            state = await self.execute(task_id)
            node_status = dict(self.status_cache.get(task_id, state.get("node_status", {})))
            return ExecutionRoundResult(
                results=dict(self.result_cache.get(task_id, state.get("results", {}))),
                node_status=node_status,
                failed_steps=[step_id for step_id, status in node_status.items() if status == "failed"],
            )
        except Exception as exc:
            node_status = dict(self.status_cache.get(task_id, {}))
            return ExecutionRoundResult(
                results=dict(self.result_cache.get(task_id, {})),
                node_status=node_status,
                failed_steps=[step_id for step_id, status in node_status.items() if status == "failed"],
                error_message=str(exc).strip() or exc.__class__.__name__,
            )

    def run_plan_window(
        self,
        *,
        account_id: str,
        user_id: str,
        task_id: str,
        planning_input: dict[str, Any] | str,
        root_task_prompt: str = "",
    ) -> ExecutionRoundResult:
        self.build_graph(
            account_id=account_id,
            user_id=user_id,
            planning_input=planning_input,
            root_task_prompt=root_task_prompt,
        )
        return asyncio.run(self.execute_round(task_id))

    def _create_langgraph_node(self, account_id: str, user_id: str, task: PlanningTask):
        account_id = resolve_account_id(account_id)

        async def _node(state: ExecutorGraphState) -> dict[str, Any]:
            await self._emit_progress(
                event_type="step.transition",
                account_id=account_id,
                task_id=state["task_id"],
                task=task,
                status="running",
            )
            try:
                if self._is_summary_task(task):
                    result = self.summary_invoke_node(
                        user_id=user_id,
                        account_id=account_id,
                        task_id=state["task_id"],
                        step_id=task.step_id,
                    )
                elif self._is_a2a_task(task):
                    result = await self.claw_invoke_node(
                        user_id=user_id,
                        account_id=account_id,
                        task_id=state["task_id"],
                        step_id=task.step_id,
                        agent_name=task.sub_agent,
                    )
                else:
                    result = await self._invoke_registered_capability(
                        user_id=user_id,
                        account_id=account_id,
                        task_id=state["task_id"],
                        task=task,
                    )
                await self._emit_progress(
                    event_type="step.transition",
                    account_id=account_id,
                    task_id=state["task_id"],
                    task=task,
                    status=result.get("state", "completed"),
                    payload={
                        "artifact_id": result.get("artifact_id", ""),
                        "result_preview": _result_preview(result.get("result", "")),
                    },
                )
                logger.debug(
                    "event=executor.step_result_payload task_id={} step_id={} result={}",
                    state["task_id"],
                    task.step_id,
                    result,
                )

                update_task_req = self._build_runtime_update_request(
                    user_id=user_id,
                    account_id=account_id,
                    task_id=state["task_id"],
                    task=task,
                    result=result,
                )
                logger.debug(
                    "event=executor.task_update_request task_id={} step_id={} request={}",
                    state["task_id"],
                    task.step_id,
                    json.dumps(update_task_req.to_json(), ensure_ascii=False),
                )
                update_resp = self.task_server_client.update_task(update_task_req)
                logger.debug(
                    "event=executor.task_update_response task_id={} step_id={} response={}",
                    state["task_id"],
                    task.step_id,
                    update_resp,
                )

                updates: dict[str, Any] = {
                    "node_status": {task.step_id: result["state"]},
                    "results": {task.step_id: result["result"]},
                }
                if self._is_summary_task(task):
                    updates["summary"] = result["result"]
                return updates
            except Exception as exc:
                logger.exception(
                    "event=executor.node_failed task_id={} sub_task_id={}",
                    state["task_id"],
                    task.step_id,
                )
                self.status_cache.setdefault(state["task_id"], {})[task.step_id] = "failed"
                self.error_cache.setdefault(state["task_id"], {})[task.step_id] = (
                    str(exc).strip() or exc.__class__.__name__
                )
                await self._emit_progress(
                    event_type="step.transition",
                    account_id=account_id,
                    task_id=state["task_id"],
                    task=task,
                    status="failed",
                    payload={"error_class": exc.__class__.__name__, "error_message": str(exc)[:512]},
                )
                update_task_req = UpdateTaskRequest(
                    user_id=user_id,
                    account_id=account_id,
                    task_id=state["task_id"],
                    runtime_updates=[RuntimeUpdate(sub_task_id=task.step_id, state="failed")],
                )
                try:
                    update_resp = self.task_server_client.update_task(update_task_req)
                    logger.debug(
                        "event=executor.failed_state_update_response task_id={} step_id={} response={}",
                        state["task_id"],
                        task.step_id,
                        update_resp,
                    )
                except Exception as update_error:
                    logger.exception(
                        "event=executor.failed_state_update_failed task_id={} step_id={} error={}",
                        state["task_id"],
                        task.step_id,
                        str(update_error),
                    )
                raise

        return _node

    def _build_node_name(self, task: PlanningTask) -> str:
        target = task.capability_name or task.sub_agent or task.capability_type
        return f"task_{task.step_id}_invoke_{target}"

    def _is_summary_task(self, task: PlanningTask) -> bool:
        return (
            task.sub_agent == SUMMARY_AGENT_NAME
            or task.capability_type == CapabilityType.SUMMARY.value
            or task.capability_name == SUMMARY_AGENT_NAME
        )

    def _is_a2a_task(self, task: PlanningTask) -> bool:
        return task.capability_type in {"", CapabilityType.A2A.value}

    async def _invoke_registered_capability(
        self,
        *,
        user_id: str,
        account_id: str,
        task_id: str,
        task: PlanningTask,
    ) -> dict[str, Any]:
        capability_name = task.capability_name or task.sub_agent
        capability = self.capability_registry.get(capability_name)
        if capability is None:
            raise ValueError(f"Unknown capability in plan: {capability_name}")
        self.permission_matrix.enforce(task.task_prompt)
        adapter = self.adapters.get(capability.type_value)
        if adapter is None:
            raise ValueError(f"No adapter registered for capability type: {capability.type_value}")

        task_results = self.result_cache.setdefault(task_id, {})
        dependency_context = build_dependency_context(
            deps=task.deps,
            task_results=task_results,
            budget=self.context_budget,
        )
        message_text = build_subtask_message(
            root_goal=self.root_task_prompt or task.task_prompt,
            step_id=task.step_id,
            subtask_name=task.sub_task_name,
            subtask_prompt=task.task_prompt,
            dependency_context=dependency_context,
        )
        metadata = dict(task.metadata or {})
        metadata.setdefault("trace_id", get_current_trace_id())
        start = time.perf_counter()
        try:
            result = await adapter.execute(
                AdapterRequest(
                    capability=capability,
                    task_id=task_id,
                    step_id=task.step_id,
                    account_id=account_id,
                    user_id=user_id,
                    session_id=self.session_id,
                    root_goal=self.root_task_prompt,
                    task_prompt=task.task_prompt,
                    context=message_text,
                    deps=list(task.deps),
                    metadata=metadata,
                )
            )
            record_adapter_result(
                capability_type=capability.type_value,
                capability_name=capability.name,
                result=result,
                duration_ms=(time.perf_counter() - start) * 1000,
            )
        except Exception:
            get_observability().record_adapter_call(
                capability_type=capability.type_value,
                capability_name=capability.name,
                state="failed",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            raise
        normalized = self._normalize_adapter_result(result)
        task_results[task.step_id] = normalized["result"]
        self.status_cache.setdefault(task_id, {})[task.step_id] = normalized["state"]
        return normalized

    def _normalize_adapter_result(self, result: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise ValueError("adapter result must be a dict.")
        state = str(result.get("state") or "completed")
        artifacts = result.get("artifacts", "[]")
        if not isinstance(artifacts, str):
            artifacts = json.dumps(artifacts, ensure_ascii=False)
        return {
            "a2a_task_id": str(result.get("a2a_task_id") or ""),
            "state": state,
            "result": str(result.get("result") or ""),
            "artifact_id": str(result.get("artifact_id") or ""),
            "artifacts": artifacts,
        }

    def summary_invoke_node(
        self,
        *,
        user_id: str,
        account_id: str,
        task_id: str,
        step_id: str,
    ) -> dict[str, str]:
        account_id = resolve_account_id(account_id)
        planning_task = self.task_map.get(step_id)
        if planning_task is None:
            raise ValueError(f"Unknown planning step: {step_id}")

        task_results = self.result_cache.setdefault(task_id, {})
        summary_agent = self._get_summary_agent()
        summary = summary_agent.summarize_task(
            account_id=account_id,
            user_id=user_id,
            session_id=self.session_id,
            task_id=task_id,
            original_prompt=self.original_prompt,
            summary_prompt=planning_task.task_prompt,
            subtask_results=self._build_summary_inputs(
                deps=planning_task.deps,
                results=task_results,
            ),
        )
        task_results[step_id] = summary
        return {
            "a2a_task_id": "",
            "state": "completed",
            "result": summary,
            "artifact_id": f"{step_id}_summary",
            "artifacts": "[]",
        }

    def _get_summary_agent(self) -> SummaryAgent:
        if self.summary_agent is None:
            self.summary_agent = SummaryAgent(capabilities=self.capabilities)
        return self.summary_agent

    def _build_summary_inputs(
        self,
        *,
        deps: list[str],
        results: dict[str, str],
    ) -> list[dict[str, str]]:
        return [
            {
                "sub_task_id": dep,
                "sub_agent": self.task_map[dep].sub_agent,
                "task_prompt": self.task_map[dep].task_prompt,
                "result": results.get(dep, ""),
            }
            for dep in deps
        ]

    def _build_runtime_update_request(
        self,
        *,
        user_id: str,
        account_id: str,
        task_id: str,
        task: PlanningTask,
        result: dict[str, Any],
    ) -> UpdateTaskRequest:
        account_id = resolve_account_id(account_id)
        if self._is_summary_task(task):
            return UpdateTaskRequest(
                user_id=user_id,
                account_id=account_id,
                session_id=self.session_id,
                task_id=task_id,
                metadata={"summary": result["result"]},
                runtime_updates=[
                    RuntimeUpdate(
                        sub_task_id=task.step_id,
                        state=result["state"],
                        final=True,
                        artifact_event=RuntimeArtifactEvent(
                            artifact_id=result["artifact_id"],
                            summary=result["result"],
                            is_complete=True,
                        ),
                    )
                ],
            )

        endpoint = self.sub_agent_map.get(task.sub_agent)
        agent_card_id = endpoint.agent_card_id if endpoint is not None else None
        return UpdateTaskRequest(
            user_id=user_id,
            account_id=account_id,
            task_id=task_id,
            runtime_updates=[
                RuntimeUpdate(
                    sub_task_id=task.step_id,
                    a2a_task_id=result["a2a_task_id"],
                    state=result["state"],
                    final=True,
                    agent_card_id=agent_card_id,
                    artifact_event=RuntimeArtifactEvent(
                        artifact_id=result["artifact_id"],
                        artifact=result["artifacts"],
                        is_complete=True,
                    ),
                )
            ],
        )

    def _parse_planning_input(self, planning_input: dict[str, Any] | str) -> list[PlanningTask]:
        payload: Any = planning_input
        if isinstance(payload, str):
            payload = json.loads(payload)

        if not isinstance(payload, dict):
            raise ValueError("planning_input must be a JSON object or JSON string.")

        task_list = payload.get("task_list")
        if not isinstance(task_list, list):
            raise ValueError("planning_input.task_list must be a list.")

        parsed_tasks: list[PlanningTask] = []
        for raw_task in task_list:
            if not isinstance(raw_task, dict):
                raise ValueError("Each task item must be an object.")

            raw_metadata = raw_task.get("metadata") or {}
            if not isinstance(raw_metadata, dict):
                raw_metadata = {}
            parsed_tasks.append(
                PlanningTask(
                    step_id=str(raw_task["sub_task_id"]),
                    sub_agent=str(raw_task.get("sub_agent") or raw_task.get("capability_name") or ""),
                    sub_task_name=str(raw_task.get("sub_task_name", "")),
                    task_prompt=str(raw_task["task_prompt"]),
                    deps=[str(dep) for dep in raw_task.get("deps", [])],
                    capability_type=str(raw_task.get("capability_type") or CapabilityType.A2A.value),
                    capability_name=str(raw_task.get("capability_name") or raw_task.get("sub_agent") or ""),
                    metadata=dict(raw_metadata),
                )
            )
        return parsed_tasks

    def _validate_task_plan(self, task_plan: list[PlanningTask]) -> None:
        if not task_plan:
            raise ValueError("task_list cannot be empty.")

        step_ids = [task.step_id for task in task_plan]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("step_id must be unique.")

        known_steps = set(step_ids)
        logger.info(
            "event=executor.plan_validating step_count={} known_steps={}", len(known_steps), sorted(known_steps)
        )
        for task in task_plan:
            if not self._is_summary_task(task):
                capability_name = task.capability_name or task.sub_agent
                if self._is_a2a_task(task):
                    if task.sub_agent not in self.sub_agent_map:
                        raise ValueError(f"Unknown sub agent in plan: {task.sub_agent}")
                elif self.capability_registry.get(capability_name) is None:
                    raise ValueError(f"Unknown capability in plan: {capability_name}")
                elif task.capability_type not in self.adapters:
                    raise ValueError(f"No adapter registered for capability type: {task.capability_type}")
            for dep in task.deps:
                if dep not in known_steps:
                    raise ValueError(f"Step {task.step_id} depends on unknown step {dep}.")
                if dep == task.step_id:
                    raise ValueError(f"Step {task.step_id} cannot depend on itself.")

        visit_state: dict[str, str] = {task.step_id: "0" for task in task_plan}

        def _dfs(step_id: str) -> None:
            state = visit_state[step_id]
            if state == "1":
                raise ValueError("task_list contains a dependency cycle.")
            if state == "2":
                return

            visit_state[step_id] = "1"
            for dep in self.task_map[step_id].deps:
                _dfs(dep)
            visit_state[step_id] = "2"

        for step_id in step_ids:
            _dfs(step_id)

    def _a2a_timeout(self) -> float:
        return float(os.getenv("SUPERVISOR_A2A_TIMEOUT", "120"))

    def _a2a_headers(self, auth_config: dict | None) -> dict[str, str]:
        header = {
            "Content-Type": "application/json",
            "X-Target-Agent-Id": "main",
            "Target-Agent-Id": "main",
            "x-agent-name": "main",
            "agent-name": "main",
        }

        api_key = ""
        if isinstance(auth_config, dict):
            api_key = auth_config.get("Apikey") or ""
            api_key_config = auth_config.get("ApikeyConfig")
            if not api_key and isinstance(api_key_config, list) and api_key_config:
                first_api_key_config = api_key_config[0]
                if isinstance(first_api_key_config, dict):
                    api_key = first_api_key_config.get("Apikey") or ""

        if api_key:
            header["Authorization"] = f"Bearer {api_key}"

        logger.info("event=a2a.headers_prepared auth_enabled={}", bool(api_key))
        return header

    def _build_subtask_message(self, subtask: str, context: str) -> str:
        if context.strip():
            return context.strip()
        return subtask.strip()

    def _collect_text_parts(self, parts: list[dict[str, Any]]) -> list[str]:
        results: list[str] = []
        for part in parts:
            text = part.get("text")
            if isinstance(text, str) and text.strip():
                results.append(text.strip())
        return results

    def _extract_text_from_response(self, payload: dict[str, Any]) -> dict:
        try:
            result = payload.get("result")
            if not isinstance(result, dict):
                result = payload

            a2a_task_id = result.get("id", "")
            artifacts = result.get("artifacts", [])
            if not isinstance(artifacts, list):
                artifacts = []

            artifact_id = ""
            if artifacts and isinstance(artifacts[0], dict):
                artifact_id = (
                    artifacts[0].get("artifactId") or artifacts[0].get("artifact_id") or artifacts[0].get("id") or ""
                )

            status = result.get("status")
            if not isinstance(status, dict):
                status = {}
            state = status.get("state", "")

            text_list: list[str] = []
            status_message = status.get("message")
            if isinstance(status_message, dict):
                parts = status_message.get("parts")
                if isinstance(parts, list):
                    text_list.extend(self._collect_text_parts(parts))

            history = result.get("history")
            if isinstance(history, list):
                for message in history:
                    if not isinstance(message, dict):
                        continue
                    parts = message.get("parts")
                    if isinstance(parts, list):
                        text_list.extend(self._collect_text_parts(parts))

            for artifact in artifacts:
                if not isinstance(artifact, dict):
                    continue
                parts = artifact.get("parts")
                if isinstance(parts, list):
                    text_list.extend(self._collect_text_parts(parts))

            return {
                "a2a_task_id": a2a_task_id,
                "state": state,
                "result": "\n\n".join(text_list),
                "artifact_id": artifact_id,
                "artifacts": json.dumps(artifacts, ensure_ascii=False),
            }
        except Exception as e:
            raise Exception(
                f"_extract_text_from_response the payload {json.dumps(payload, ensure_ascii=False, indent=2)} "
                f"Exception {e}"
            )

    async def register_claw_webhook(self, task_id: str, base_url: str, headers: dict):
        try:
            register_url = f"{base_url.replace('/a2a/jsonrpc', '')}/a2a/push/register"
            terminal_states = [
                "completed",
                "failed",
                "canceled",
                "rejected",
                "input-required",
                "auth-required",
                "unknown",
            ]

            logger.info("event=a2a.webhook_register_started a2a_task_id={} url={}", task_id, register_url)

            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    register_url,
                    headers={"Content-Type": "application/json", **headers},
                    json={
                        "taskId": task_id,
                        "url": self.webhook_url,
                        "events": terminal_states,
                        "token": self.webhook_url_api_key,
                    },
                )

                if response.status_code == 200:
                    logger.info("event=a2a.webhook_registered a2a_task_id={}", task_id)
                else:
                    logger.error(
                        "event=a2a.webhook_register_failed a2a_task_id={} http_status={}",
                        task_id,
                        response.status_code,
                    )
        except Exception:
            logger.exception("event=a2a.webhook_register_error a2a_task_id={}", task_id)

    async def _dispatch_to_sub_agent(
        self,
        endpoint: SubAgentEndpoint,
        subtask: str,
        context: str = "",
    ) -> dict:
        message_text = self._build_subtask_message(subtask=subtask, context=context)

        source_type = endpoint.source
        logger.info(
            "event=a2a.sub_agent_call_started agent_name={} source_type={} base_url={}",
            endpoint.agent_name,
            source_type,
            endpoint.base_url,
        )
        source_type = "Claw"
        config = {"blocking": False}
        if source_type == "Claw":
            pass
        elif source_type == "Standard":
            config["pushNotificationConfig"] = {
                "url": self.webhook_url,
                "token": self.webhook_url_api_key,
            }
        else:
            raise ValueError(f"Unknown source_type: {source_type}")

        a2a_headers = self._a2a_headers(endpoint.auth_config)

        async with httpx.AsyncClient(
            timeout=self._a2a_timeout(),
            headers=a2a_headers,
        ) as httpx_client:
            client = A2AClient(httpx_client=httpx_client, agent_card=endpoint.agent_card)

            request = SendMessageRequest(
                id=str(uuid4()),
                params=MessageSendParams(
                    message={
                        "role": "user",
                        "parts": [{"kind": "text", "text": message_text}],
                        "messageId": uuid4().hex,
                    },
                    configuration=config,
                ),
            )

            response = await client.send_message(request)
            response_payload = response.model_dump(mode="json", exclude_none=True)
            logger.debug(
                "event=a2a.sub_agent_initial_response agent_name={} response={}",
                endpoint.agent_name,
                response_payload,
            )

            result = response_payload.get("result", {})
            task_id = result.get("id", "")

            if source_type == "Claw" and task_id:
                await self.register_claw_webhook(
                    task_id=task_id,
                    base_url=endpoint.base_url,
                    headers=a2a_headers,
                )

            max_polls = 60
            poll_count = 0
            last_poll_payload = response_payload

            while poll_count < max_polls:
                await asyncio.sleep(5)
                poll_count += 1
                try:
                    get_task_request = GetTaskRequest(id=str(uuid4()), params=TaskQueryParams(id=task_id))
                    poll_response = await client.get_task(get_task_request)
                    poll_payload = poll_response.model_dump(mode="json", exclude_none=True)
                    last_poll_payload = poll_payload
                    logger.debug(
                        "event=a2a.poll_response agent_name={} a2a_task_id={} poll_count={} response={}",
                        endpoint.agent_name,
                        task_id,
                        poll_count,
                        poll_payload,
                    )

                    poll_status = poll_payload.get(
                        "status",
                        poll_payload.get("result", {}).get("status", {}),
                    )
                    poll_state = poll_status.get("state", "")
                    if poll_state in ("submitted", "working"):
                        continue
                    if poll_state == "completed":
                        logger.info(
                            "event=a2a.sub_agent_completed agent_name={} a2a_task_id={} poll_count={}",
                            endpoint.agent_name,
                            task_id,
                            poll_count,
                        )
                        return self._extract_text_from_response(
                            {
                                "result": poll_payload
                                if poll_payload.get("status")
                                else poll_payload.get("result", poll_payload)
                            }
                        )
                    if poll_state in [
                        "failed",
                        "cancelled",
                        "error",
                        "canceled",
                        "rejected",
                        "input-required",
                        "auth-required",
                        "unknown",
                    ]:
                        logger.error(
                            "event=a2a.sub_agent_terminal_error agent_name={} a2a_task_id={} state={}",
                            endpoint.agent_name,
                            task_id,
                            poll_state,
                        )
                        raise SubAgentTerminalError(f"Task {poll_state}")
                except SubAgentTerminalError:
                    raise
                except Exception as e:
                    logger.warning(
                        "event=a2a.poll_failed agent_name={} a2a_task_id={} poll_count={} error={}",
                        endpoint.agent_name,
                        task_id,
                        poll_count,
                        str(e),
                    )
                    continue

            logger.warning(
                "event=a2a.poll_timeout agent_name={} a2a_task_id={} max_polls={}",
                endpoint.agent_name,
                task_id,
                max_polls,
            )
            return self._extract_text_from_response(last_poll_payload)

    def close(self) -> None:
        summary_agent = getattr(self, "summary_agent", None)
        if summary_agent is not None:
            summary_agent.close()
            self.summary_agent = None
