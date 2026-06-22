from __future__ import annotations

import asyncio
import importlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Union, override
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from a2a.types import AgentCard
from fastapi import BackgroundTasks, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google.adk.agents.base_agent import BaseAgent
from google.adk.apps.app import App
from google.adk.artifacts.in_memory_artifact_service import (
    InMemoryArtifactService,
)
from google.adk.auth.credential_service.in_memory_credential_service import (
    InMemoryCredentialService,
)
from google.adk.cli.adk_web_server import AdkWebServer
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.evaluation.local_eval_set_results_manager import (
    LocalEvalSetResultsManager,
)
from google.adk.evaluation.local_eval_sets_manager import LocalEvalSetsManager
from google.adk.memory.in_memory_memory_service import InMemoryMemoryService
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from veadk.utils.logger import get_logger

logger = get_logger(__name__)

# Always use absolute imports for simplicity
_supervisor_root = Path(__file__).resolve().parents[1]
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

account_module = importlib.import_module("account")
resolve_account_id = account_module.resolve_account_id
TenantAccessError = account_module.TenantAccessError
resolve_tenant_identity = account_module.resolve_tenant_identity
build_superagent_capabilities = importlib.import_module("capabilities").build_superagent_capabilities
build_default_capability_registry = importlib.import_module("capability_registry").build_default_capability_registry
AppCenterClient = importlib.import_module("client.app_center_client").AppCenterClient
get_resource_by_id = importlib.import_module("client.resource_client").get_resource_by_id
Executor = importlib.import_module("executor.executor").Executor
IntentAgent = importlib.import_module("intent.intent").IntentAgent
SupervisorOrchestrator = importlib.import_module("orchestrator").SupervisorOrchestrator
planner_module = importlib.import_module("planner.planner")
PlanAgent = planner_module.PlanAgent
SubAgentEndpoint = planner_module.SubAgentEndpoint
runtime_mode_module = importlib.import_module("runtime_mode")
RUNTIME_MODE_PLANNER_EXECUTOR = runtime_mode_module.RUNTIME_MODE_PLANNER_EXECUTOR
load_runtime_mode = runtime_mode_module.load_runtime_mode
configure_supervisor_logging = importlib.import_module("logging_config").configure_supervisor_logging
intent_schemas_module = importlib.import_module("intent.schemas")
GroundedIntent = intent_schemas_module.GroundedIntent
GroundingStatus = intent_schemas_module.GroundingStatus
IntentType = intent_schemas_module.IntentType
observability_module = importlib.import_module("observability")
get_current_trace_id = observability_module.get_current_trace_id
install_observability = observability_module.install_observability


def _get_resource_ids() -> list[str]:
    """Get resource IDs from environment or use default."""
    env_value = os.getenv("SUPERVISOR_RESOURCE_IDS")
    if env_value is not None:
        normalized = env_value.strip().lower()
        # 本地调试时允许显式跳过 ResourceService 拉取。
        # 这样只测 ADK Web、health、Intent/Planner 基础链路时，不需要先配置云侧资源凭证。
        if normalized in {"", "none", "off", "false", "local"}:
            return []
        return [rid.strip() for rid in env_value.split(",") if rid.strip()]

    return [
        "ais-yekkg4th4wuy1zn2pml2",
        "ais-yekkg3zz7kuy1zn2ozpd",
        "ais-yem6smir5sr46bl0w6ob",
        "ais-yem6sl46psr46bl0w9rv",
        "ais-yem6sjr0u8r46bl0w1pu",
    ]


def _get_allow_origins() -> list[str] | None:
    """Get CORS allowed origins for browser clients."""
    env_value = (os.getenv("SUPERVISOR_ALLOW_ORIGINS") or os.getenv("SUPERVISOR_CORS_ALLOW_ORIGINS") or "*").strip()
    if not env_value or env_value.lower() in {"0", "false", "none", "off"}:
        return None
    return [origin.strip() for origin in env_value.split(",") if origin.strip()]


def _get_server_host() -> str:
    """Get bind host for local/dev deployment."""
    return (os.getenv("SUPERVISOR_HOST") or "0.0.0.0").strip() or "0.0.0.0"


def _get_server_port() -> int:
    """Get bind port for local/dev deployment."""
    raw = (os.getenv("SUPERVISOR_PORT") or "8000").strip()
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError("SUPERVISOR_PORT must be an integer.") from exc
    if port <= 0 or port > 65535:
        raise ValueError("SUPERVISOR_PORT must be between 1 and 65535.")
    return port


def _fetch_sub_agents(resource_ids: list[str]) -> list[SubAgentEndpoint]:
    """Fetch sub-agent endpoints from resource IDs."""
    agent_card_list = []
    for resource_id in resource_ids:
        agent_info = get_resource_by_id(resource_id)
        if not isinstance(agent_info, dict) or not agent_info.get("ok"):
            error = agent_info.get("error") if isinstance(agent_info, dict) else None
            if isinstance(error, dict):
                error_code = error.get("Code", "")
                error_message = error.get("Message", "")
                raise RuntimeError(
                    f"Failed to fetch sub-agent resource {resource_id}: {error_code} {error_message}".strip()
                )
            raise RuntimeError(f"Failed to fetch sub-agent resource {resource_id}: invalid response {agent_info}")

        data = agent_info.get("data")
        if not isinstance(data, dict):
            raise RuntimeError(f"Failed to fetch sub-agent resource {resource_id}: response data is missing.")

        required_fields = ("Name", "Description", "Url", "AgentCardStr")
        missing_fields = [field for field in required_fields if not data.get(field)]
        if missing_fields:
            raise RuntimeError(
                f"Sub-agent resource {resource_id} is missing required fields: {', '.join(missing_fields)}"
            )

        try:
            agent_card = AgentCard.model_validate_json(data["AgentCardStr"])
        except Exception as exc:
            raise RuntimeError(f"Sub-agent resource {resource_id} has invalid AgentCardStr.") from exc

        logger.info(
            "event=sub_agent.resource_fetched resource_id={} name={} source={} url={}",
            resource_id,
            data.get("Name"),
            data.get("Source", ""),
            data.get("Url"),
        )
        agent_card_list.append(
            SubAgentEndpoint(
                agent_name=data["Name"],
                description=data["Description"],
                base_url=data["Url"],
                agent_card_id=resource_id,
                agent_card=agent_card,
                auth_config=data.get("AuthConfig"),
                source=data.get("Source", ""),
            )
        )
    return agent_card_list


def _build_error_message(exc: Exception) -> str:
    msg = str(exc).strip()
    return msg or exc.__class__.__name__


def _error_info(exc: Exception) -> "ErrorInfo":
    return ErrorInfo(Code=getattr(exc, "code", 400), Message=_build_error_message(exc))


_TASK_STATUS_VALUES = {
    "submitted",
    "planning",
    "planned",
    "running",
    "completed",
    "failed",
    "canceled",
    "cancelled",
}
_TASK_TERMINAL_STATUSES = {"completed", "failed", "canceled", "cancelled"}


def _normalize_notify_on(values: list[str] | None) -> list[str]:
    raw = values or ["completed", "failed", "canceled"]
    normalized: set[str] = set()
    for value in raw:
        item = str(value or "").strip().lower()
        if not item:
            continue
        if item == "all":
            normalized.update(_TASK_STATUS_VALUES)
            continue
        if item == "terminal":
            normalized.update(_TASK_TERMINAL_STATUSES)
            continue
        if item not in _TASK_STATUS_VALUES:
            raise ValueError(f"unsupported notify status: {item}")
        normalized.add(item)
    return sorted(normalized or _TASK_TERMINAL_STATUSES)


def _validate_callback_url(callback_url: str) -> str:
    value = callback_url.strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("callbackUrl must be an absolute http(s) URL.")

    allow_hosts = [
        item.strip().lower()
        for item in (os.getenv("SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS") or "").split(",")
        if item.strip()
    ]
    hostname = (parsed.hostname or "").lower()
    if allow_hosts and hostname not in allow_hosts:
        raise ValueError("callbackUrl host is not allowed by SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS.")
    return value


class CamelCaseRequestModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class TaskNotificationConfig(CamelCaseRequestModel):
    callback_url: str = ""
    callback_headers: Dict[str, str] = Field(default_factory=dict)
    notify_on: list[str] = Field(default_factory=lambda: ["completed", "failed", "canceled"])
    reminder_seconds: float = 0
    reminder_message: str = ""


class CreateTaskRequest(CamelCaseRequestModel):
    account_id: str = ""
    user_id: str
    session_id: str
    task_id: str = ""
    task_name: str = ""
    task_desc: str = ""
    prompt: str
    notification: Optional[TaskNotificationConfig] = None


class ErrorInfo(BaseModel):
    Code: int
    Message: str


class CreateTaskResult(BaseModel):
    task_id: str
    session_id: str


class CreateTaskResponse(BaseModel):
    Result: Optional[CreateTaskResult] = None
    Error: Optional[ErrorInfo] = None


class RunTaskRequest(CamelCaseRequestModel):
    account_id: str = ""
    user_id: str
    session_id: str = ""
    task_id: str


class RunTaskResult(BaseModel):
    task_id: str


class RunTaskResponse(BaseModel):
    Result: Optional[RunTaskResult] = None
    Error: Optional[ErrorInfo] = None


class TaskStatusResult(BaseModel):
    task_id: str
    account_id: str
    user_id: str
    session_id: Optional[str] = None
    local_status: Optional[str] = None
    task_server_status: Optional[str] = None
    webhook_status: Optional[str] = None
    updated_at: Optional[float] = None
    task: Optional[Dict[str, Any]] = None
    task_server_error: Optional[str] = None
    local_error: Optional[str] = None


class TaskStatusResponse(BaseModel):
    Result: Optional[TaskStatusResult] = None
    Error: Optional[ErrorInfo] = None


class RegisterTaskNotificationRequest(CamelCaseRequestModel):
    account_id: str = ""
    user_id: str
    session_id: str = ""
    callback_url: str
    callback_headers: Dict[str, str] = Field(default_factory=dict)
    notify_on: list[str] = Field(default_factory=lambda: ["completed", "failed", "canceled"])
    reminder_seconds: float = 0
    reminder_message: str = ""


class RegisterTaskNotificationResult(BaseModel):
    task_id: str
    account_id: str
    user_id: str
    session_id: str = ""
    callback_url: str
    notify_on: list[str]
    reminder_seconds: float = 0


class RegisterTaskNotificationResponse(BaseModel):
    Result: Optional[RegisterTaskNotificationResult] = None
    Error: Optional[ErrorInfo] = None


class SubmitRequest(CamelCaseRequestModel):
    account_id: str = ""
    user_id: str
    session_id: str = ""
    task_id: str = ""
    task_name: str = ""
    prompt: str
    preferred_mode: str = "auto"
    notification: Optional[TaskNotificationConfig] = None


class SubmitResult(BaseModel):
    mode: str
    account_id: str
    user_id: str
    session_id: str
    reason: str = ""
    guidance: str = ""
    task_id: Optional[str] = None
    status_url: Optional[str] = None
    adk_endpoint: Optional[str] = None
    adk_request: Optional[Dict[str, Any]] = None
    intent: Optional[Dict[str, Any]] = None
    blocked_reasons: list[str] = []
    notification_registered: bool = False


class SubmitResponse(BaseModel):
    Result: Optional[SubmitResult] = None
    Error: Optional[ErrorInfo] = None


class A2AWebhookPayload(BaseModel):
    kind: str
    id: str
    contextId: Optional[str] = None
    status: Dict[str, Any]
    history: Optional[list] = None
    artifacts: Optional[list] = None


class SuperAgentLoader(AgentLoader):
    def __init__(self, super_agent):
        self.agent = super_agent.agent
        super().__init__(agents_dir="/")

    @override
    def load_agent(self, agent_name: str) -> Union[BaseAgent, App]:
        return self.agent


def _normalize_submit_preferred_mode(raw: str) -> str:
    value = (raw or "auto").strip().lower()
    aliases = {
        "": "auto",
        "auto": "auto",
        "direct": "auto",
        "sync": "sync",
        "synchronous": "sync",
        "run": "sync",
        "sse": "sse",
        "stream": "sse",
        "streaming": "sse",
        "run_sse": "sse",
        "task": "task",
        "async": "task",
        "async_task": "task",
        "background": "task",
    }
    if value not in aliases:
        raise ValueError("preferredMode must be one of: auto, sync, sse, task.")
    return aliases[value]


def _select_submit_mode(grounded_intent: GroundedIntent, preferred_mode: str = "auto") -> str:
    preferred = _normalize_submit_preferred_mode(preferred_mode)
    if grounded_intent.status == GroundingStatus.NEED_CONFIRMATION:
        return "confirm"
    if grounded_intent.status == GroundingStatus.CLARIFY:
        return "clarify"
    if grounded_intent.status == GroundingStatus.UNSUPPORTED:
        return "unsupported"

    intent_type = grounded_intent.decision.intent_type
    if preferred == "task":
        return "task"
    if intent_type == IntentType.DIRECT_ANSWER:
        # 自动模式面向聊天窗口，默认给前端 SSE；调试场景可显式 preferredMode=sync。
        return "sync" if preferred == "sync" else "sse"
    if intent_type == IntentType.CLARIFICATION:
        return "clarify"
    return "task"


def _build_adk_request(
    *,
    account_id: str,
    user_id: str,
    session_id: str,
    prompt: str,
    streaming: bool,
) -> Dict[str, Any]:
    # 同时写入 accountId / account_id，兼容 IntentAgent 与历史文档中的两种 state 命名。
    return {
        "appName": "superagent",
        "userId": user_id,
        "sessionId": session_id,
        "streaming": streaming,
        "stateDelta": {
            "accountId": account_id,
            "account_id": account_id,
        },
        "newMessage": {
            "role": "user",
            "parts": [{"text": prompt}],
        },
    }


def _build_non_task_submit_result(
    *,
    mode: str,
    grounded_intent: GroundedIntent,
    account_id: str,
    user_id: str,
    session_id: str,
    prompt: str,
) -> SubmitResult:
    endpoint = None
    adk_request = None
    if mode in {"sync", "sse"}:
        endpoint = "/run_sse" if mode == "sse" else "/run"
        adk_request = _build_adk_request(
            account_id=account_id,
            user_id=user_id,
            session_id=session_id,
            prompt=prompt,
            streaming=(mode == "sse"),
        )
    return SubmitResult(
        mode=mode,
        account_id=account_id,
        user_id=user_id,
        session_id=session_id,
        reason=grounded_intent.decision.reasoning_summary,
        guidance=grounded_intent.guidance,
        adk_endpoint=endpoint,
        adk_request=adk_request,
        intent=grounded_intent.to_state(),
        blocked_reasons=list(grounded_intent.blocked_reasons),
    )


class DriverServer:
    """
    Driver: 负责并发控制与运行态信息维护。
    - max_concurrent_tasks: 最大并发任务数（同时处于"活跃"状态的任务数上限）
    - app: fastApi 服务
    """

    def __init__(
        self,
        *,
        max_concurrent_tasks: int = 4,
        host: str = "0.0.0.0",
        port: int = 8000,
    ) -> None:
        if max_concurrent_tasks <= 0:
            raise ValueError("max_concurrent_tasks must be a positive integer.")
        resource_id_list = _get_resource_ids()
        agent_card_list = _fetch_sub_agents(resource_id_list)
        self.capability_registry = build_default_capability_registry(agent_card_list)
        self.capabilities = build_superagent_capabilities()
        from progress_bus import get_global_bus

        self.progress_bus = get_global_bus()
        self.runtime_mode = load_runtime_mode()
        self.plan_agent = PlanAgent(
            agent_card_list,
            capabilities=self.capabilities,
            capability_registry=self.capability_registry,
        )
        AGENTS_DIR_PLACEHOLDER = "."
        self.host = host
        self.port = port
        self.actual_host = (os.getenv("ACTUAL_URL") or "").strip().rstrip("/")
        if not self.actual_host:
            raise ValueError("No ACTUAL_URL environment variable found.")
        self.actual_host_api_key = (os.getenv("ACTUAL_URL_API_KEY") or "").strip()
        if not self.actual_host_api_key:
            raise ValueError("No ACTUAL_URL_API_KEY environment variable found.")
        self.orchestrator = SupervisorOrchestrator(
            agent_card_list,
            capabilities=self.capabilities,
            webhook_url=f"{self.actual_host}/callback/webhook",
            webhook_url_api_key=self.actual_host_api_key,
        )
        self.intent_agent = IntentAgent(
            agent_card_list,
            planner=self.plan_agent,
            capabilities=self.capabilities,
            capability_registry=self.capability_registry,
            plan_mode_handler=self._create_task_for_mode,
        )
        self.server = AdkWebServer(
            agent_loader=SuperAgentLoader(super_agent=self.intent_agent),
            session_service=self.intent_agent.short_term_memory.session_service,
            agents_dir=AGENTS_DIR_PLACEHOLDER,
            memory_service=self.intent_agent.long_term_memory or InMemoryMemoryService(),
            artifact_service=InMemoryArtifactService(),
            credential_service=InMemoryCredentialService(),
            eval_sets_manager=LocalEvalSetsManager(agents_dir=AGENTS_DIR_PLACEHOLDER),
            eval_set_results_manager=LocalEvalSetResultsManager(agents_dir=AGENTS_DIR_PLACEHOLDER),
        )
        self.app = self.server.get_fast_api_app(allow_origins=_get_allow_origins())
        install_observability(self.app, service_name="supervisor-driver")
        # 存储 webhook 回调结果
        self.webhook_results: Dict[str, A2AWebhookPayload] = {}
        # 存储等待 webhook 的事件
        self.webhook_events: Dict[str, asyncio.Event] = {}
        # 本地任务状态缓存：用于记录提交/规划/执行阶段的轻量状态。
        # AppCenter TaskServer 仍是持久化权威来源；这里帮助本地测试和状态兜底。
        self.task_status_cache: Dict[str, Dict[str, Any]] = {}
        # 长程任务通知配置。当前先做进程内注册；生产持久化可迁移到 TaskServer 或产品库。
        self.task_notification_cache: Dict[str, TaskNotificationConfig] = {}
        # TaskServer 客户端
        self.task_server_client: AppCenterClient = AppCenterClient()

        self.build()

    def build(self):
        # Unify FastAPI/Pydantic validation errors (422 with {"detail": ...}) into the
        # standard Error envelope used by these endpoints.
        @self.app.exception_handler(RequestValidationError)
        async def _handle_validation_error(_: Request, exc: RequestValidationError):
            logger.warning("event=request.validation_failed errors={}", exc.errors())
            return JSONResponse(status_code=200, content={"Error": _error_info(exc).model_dump()})

        @self.app.get("/health")
        def health() -> dict[str, str]:
            return {"status": "ok", "trace_id": get_current_trace_id()}

        # Optional dev console — mounts the same routes test_console_server uses,
        # but reuses adapters already wired into self.capabilities so prod state
        # is shared (no duplicate FileMetadataStore / ChunkIndex / etc).
        _console_flag = (os.getenv("SUPERVISOR_ENABLE_TEST_CONSOLE", "") or "").lower()
        _console_enabled = _console_flag in {"1", "true", "yes", "on"}
        logger.info(
            "event=driver.console_mount enabled={} flag={!r} url=http://{}:{}/console",
            _console_enabled,
            _console_flag or "(unset)",
            self.host,
            self.port,
        )
        if not _console_enabled:
            logger.info(
                "event=driver.console_mount.hint "
                "message='/console not mounted; export SUPERVISOR_ENABLE_TEST_CONSOLE=true and restart driver to enable'"  # noqa: E501
            )
        if _console_enabled:
            from console_routes import router as _console_router
            from console_state import build_state_from_capabilities, init_state
            from fastapi.responses import HTMLResponse
            from fastapi.staticfiles import StaticFiles

            init_state(
                build_state_from_capabilities(
                    self.capabilities,
                    self.capability_registry,
                    progress_bus=self.progress_bus,
                )
            )
            self.app.include_router(_console_router, prefix="/console")
            _webui_dir = Path(__file__).resolve().parents[1] / "webui"
            if _webui_dir.exists():
                self.app.mount(
                    "/console/static",
                    StaticFiles(directory=str(_webui_dir)),
                    name="console-static",
                )

                @self.app.get("/console", response_class=HTMLResponse)
                async def _console_index() -> HTMLResponse:
                    body = (_webui_dir / "index.html").read_text(encoding="utf-8")
                    candidates = [_webui_dir / "app.js", _webui_dir / "styles.css", _webui_dir / "index.html"]
                    mtimes = [int(p.stat().st_mtime) for p in candidates if p.exists()]
                    version = str(max(mtimes)) if mtimes else "0"
                    return HTMLResponse(
                        body.replace("__CONSOLE_BASE__", "/console").replace("__ASSET_VERSION__", version)
                    )

        @self.app.get("/stream/task/{task_id}")
        async def stream_task(
            task_id: str,
            request: Request,
            accountId: str = Query(..., min_length=1),
            userId: str = Query(..., min_length=1),
        ):
            from fastapi.responses import StreamingResponse
            from sse_stream import stream_events

            try:
                identity = resolve_tenant_identity(
                    request,
                    account_id=accountId,
                    user_id=userId,
                )
                account_id = identity.account_id
            except TenantAccessError as exc:
                return JSONResponse(
                    status_code=403,
                    content={"Error": {"Code": "Forbidden", "Message": str(exc)}},
                )

            async def _generate():
                async for frame in stream_events(
                    bus=self.progress_bus,
                    account_id=account_id,
                    task_id=task_id,
                ):
                    yield frame

            return StreamingResponse(
                _generate(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",  # disable proxy buffering
                    "Connection": "keep-alive",
                },
            )

        @self.app.on_event("shutdown")
        def shutdown() -> None:
            self.intent_agent.close()
            self.orchestrator.close()

        @self.app.post(
            "/submit",
            response_model=SubmitResponse,
            response_model_exclude_none=True,
        )
        def submit(
            background_tasks: BackgroundTasks,
            request: Request,
            payload: SubmitRequest,
        ) -> SubmitResponse:
            try:
                tenant = resolve_tenant_identity(
                    request,
                    account_id=payload.account_id,
                    user_id=payload.user_id,
                )
                account_id = tenant.account_id
                user_id = tenant.user_id
                session_id = payload.session_id.strip() or f"session-{uuid4().hex}"
                grounded_intent = self.intent_agent.classify_intent(
                    prompt=payload.prompt,
                    account_id=account_id,
                    user_id=user_id,
                )
                mode = _select_submit_mode(grounded_intent, payload.preferred_mode)
                if mode != "task":
                    return SubmitResponse(
                        Result=_build_non_task_submit_result(
                            mode=mode,
                            grounded_intent=grounded_intent,
                            account_id=account_id,
                            user_id=user_id,
                            session_id=session_id,
                            prompt=payload.prompt,
                        )
                    )

                task_id = payload.task_id.strip() or f"task-{uuid4().hex}"
                self._set_task_status(
                    account_id,
                    user_id,
                    session_id,
                    task_id,
                    "submitted",
                )
                notification_registered = self._register_task_notification(
                    account_id,
                    user_id,
                    session_id,
                    task_id,
                    payload.notification,
                    background_tasks=background_tasks,
                )
                background_tasks.add_task(
                    self._create_task_background,
                    account_id,
                    user_id,
                    session_id,
                    task_id,
                    payload.prompt,
                )
                logger.info(
                    "event=submit.task_created task_id={} account_id={} user_id={} intent={} confidence={:.2f}",
                    task_id,
                    account_id,
                    user_id,
                    grounded_intent.decision.intent_type,
                    grounded_intent.decision.confidence,
                )
                return SubmitResponse(
                    Result=SubmitResult(
                        mode="task",
                        account_id=account_id,
                        user_id=user_id,
                        session_id=session_id,
                        task_id=task_id,
                        status_url=f"/tasks/{task_id}/status?accountId={account_id}&userId={user_id}",
                        reason=grounded_intent.decision.reasoning_summary,
                        guidance=grounded_intent.guidance,
                        intent=grounded_intent.to_state(),
                        notification_registered=notification_registered,
                    )
                )
            except Exception as e:
                logger.exception("event=submit.failed user_id={}", payload.user_id)
                return SubmitResponse(Error=_error_info(e))

        @self.app.post(
            "/create_task",
            response_model=CreateTaskResponse,
            response_model_exclude_none=True,
        )
        def create_task(
            background_tasks: BackgroundTasks,
            request: Request,
            payload: CreateTaskRequest,
        ) -> CreateTaskResponse:
            try:
                tenant = resolve_tenant_identity(
                    request,
                    account_id=payload.account_id,
                    user_id=payload.user_id,
                )
                account_id = tenant.account_id
                user_id = tenant.user_id
                task_id = payload.task_id.strip() or f"task-{uuid4().hex}"
                payload.task_name.strip() or task_id
                self._set_task_status(
                    account_id,
                    user_id,
                    payload.session_id,
                    task_id,
                    "submitted",
                )
                self._register_task_notification(
                    account_id,
                    user_id,
                    payload.session_id,
                    task_id,
                    payload.notification,
                    background_tasks=background_tasks,
                )
                background_tasks.add_task(
                    self._create_task_background,
                    account_id,
                    user_id,
                    payload.session_id,
                    task_id,
                    payload.prompt,
                )
                return CreateTaskResponse(Result=CreateTaskResult(task_id=task_id, session_id=payload.session_id))
            except Exception as e:
                logger.exception("event=create_task.failed task_id={} user_id={}", payload.task_id, payload.user_id)
                return CreateTaskResponse(Error=_error_info(e))

        @self.app.post(
            "/run_task",
            response_model=RunTaskResponse,
            response_model_exclude_none=True,
        )
        def run_task(background_tasks: BackgroundTasks, request: Request, payload: RunTaskRequest) -> RunTaskResponse:
            try:
                tenant = resolve_tenant_identity(
                    request,
                    account_id=payload.account_id,
                    user_id=payload.user_id,
                )
                account_id = tenant.account_id
                user_id = tenant.user_id
                self._set_task_status(
                    account_id,
                    user_id,
                    payload.session_id,
                    payload.task_id,
                    "running",
                )
                if self.runtime_mode == RUNTIME_MODE_PLANNER_EXECUTOR:
                    resource_id_list = _get_resource_ids()
                    agent_card_list = _fetch_sub_agents(resource_id_list)
                    logger.info(
                        "event=run_task.resources_loaded task_id={} account_id={} user_id={} resource_count={}",
                        payload.task_id,
                        account_id,
                        user_id,
                        len(agent_card_list),
                    )

                    webhook_url = f"{self.actual_host}/callback/webhook?session_id={payload.session_id}"
                    logger.info(
                        "event=run_task.webhook_configured task_id={} account_id={} user_id={} session_id={} webhook_url={}",  # noqa: E501
                        payload.task_id,
                        account_id,
                        user_id,
                        payload.session_id,
                        webhook_url,
                    )

                    resp = self.task_server_client.get_task(account_id, user_id, payload.task_id)
                    logger.info(
                        "event=task_server.task_loaded task_id={} account_id={} user_id={} has_plan={}",
                        payload.task_id,
                        account_id,
                        user_id,
                        bool(resp.get("Plan")),
                    )
                    logger.debug(
                        "event=task_server.task_loaded.payload task_id={} payload={}",
                        payload.task_id,
                        resp,
                    )

                    executor_instance = Executor(
                        agent_card_list,
                        webhook_url=webhook_url,
                        webhook_url_api_key=self.actual_host_api_key,
                        capabilities=self.capabilities,
                        capability_registry=build_default_capability_registry(agent_card_list),
                        progress_bus=self.progress_bus,
                    )
                    planning_result = resp.get("Plan")
                    root_task_prompt = str(resp.get("Prompt") or "")
                    if planning_result == "":
                        raise Exception(f"the task {payload.task_id} plan is empty")
                    logger.info(
                        "event=run_task.plan_loaded task_id={} account_id={} user_id={} plan_chars={}",
                        payload.task_id,
                        account_id,
                        payload.user_id,
                        len(str(planning_result)),
                    )
                    logger.debug(
                        "event=run_task.plan_loaded.payload task_id={} plan={}",
                        payload.task_id,
                        planning_result,
                    )
                    original_prompt = resp.get("Prompt") or resp.get("prompt") or ""
                    app = executor_instance.build_graph(
                        account_id=account_id,
                        user_id=user_id,
                        session_id=payload.session_id,
                        original_prompt=original_prompt,
                        planning_input=planning_result,
                        root_task_prompt=root_task_prompt or original_prompt,
                    )
                    logger.info(
                        "event=run_task.graph_built task_id={} account_id={} user_id={}",
                        payload.task_id,
                        account_id,
                        user_id,
                    )
                    app.get_graph().print_ascii()

                    background_tasks.add_task(
                        self._execute_task_background,
                        executor_instance,
                        account_id,
                        user_id,
                        payload.session_id,
                        payload.task_id,
                    )
                else:
                    background_tasks.add_task(
                        self._run_orchestrator_background,
                        account_id,
                        user_id,
                        payload.session_id,
                        payload.task_id,
                    )

                return RunTaskResponse(Result=RunTaskResult(task_id=payload.task_id))
            except Exception as e:
                self._set_task_status(
                    resolve_account_id(payload.account_id),
                    payload.user_id,
                    payload.session_id,
                    payload.task_id,
                    "failed",
                    error=_build_error_message(e),
                )
                logger.exception("event=run_task.failed task_id={} user_id={}", payload.task_id, payload.user_id)
                return RunTaskResponse(Error=_error_info(e))

        @self.app.get(
            "/tasks/{task_id}/status",
            response_model=TaskStatusResponse,
            response_model_exclude_none=True,
        )
        def get_task_status(
            request: Request,
            task_id: str,
            user_id: str = Query(..., alias="userId"),
            account_id: str = Query("", alias="accountId"),
            include_task: bool = Query(False, alias="includeTask"),
        ) -> TaskStatusResponse:
            try:
                tenant = resolve_tenant_identity(
                    request,
                    account_id=account_id,
                    user_id=user_id,
                )
                resolved_account_id = tenant.account_id
                resolved_user_id = tenant.user_id
                cached = self._get_task_status(resolved_account_id, resolved_user_id, task_id)
                task_payload: dict[str, Any] | None = None
                task_server_error: str | None = None
                try:
                    task_payload = self.task_server_client.get_task(
                        resolved_account_id,
                        resolved_user_id,
                        task_id,
                    )
                except Exception as exc:
                    # 本地 smoke test 未配置 AppCenter 时，仍返回本地缓存状态。
                    task_server_error = _build_error_message(exc)

                webhook_payload = self.webhook_results.get(task_id)
                webhook_status = None
                if webhook_payload is not None:
                    webhook_status = str(webhook_payload.status.get("state") or "")

                return TaskStatusResponse(
                    Result=TaskStatusResult(
                        task_id=task_id,
                        account_id=resolved_account_id,
                        user_id=user_id,
                        session_id=(str(cached.get("session_id")) if cached.get("session_id") is not None else None),
                        local_status=(str(cached.get("status")) if cached.get("status") is not None else None),
                        task_server_status=(
                            str(task_payload.get("Status") or task_payload.get("status"))
                            if task_payload is not None
                            and (task_payload.get("Status") is not None or task_payload.get("status") is not None)
                            else None
                        ),
                        webhook_status=webhook_status or None,
                        updated_at=(float(cached["updated_at"]) if cached.get("updated_at") is not None else None),
                        task=task_payload if include_task else None,
                        task_server_error=task_server_error,
                        local_error=(str(cached.get("error")) if cached.get("error") is not None else None),
                    )
                )
            except Exception as e:
                logger.exception(
                    "event=task_status.failed task_id={} account_id={} user_id={}", task_id, account_id, user_id
                )
                return TaskStatusResponse(Error=_error_info(e))

        @self.app.post(
            "/tasks/{task_id}/notification",
            response_model=RegisterTaskNotificationResponse,
            response_model_exclude_none=True,
        )
        def register_task_notification(
            background_tasks: BackgroundTasks,
            request: Request,
            task_id: str,
            payload: RegisterTaskNotificationRequest,
        ) -> RegisterTaskNotificationResponse:
            try:
                tenant = resolve_tenant_identity(
                    request,
                    account_id=payload.account_id,
                    user_id=payload.user_id,
                )
                config = TaskNotificationConfig(
                    callback_url=payload.callback_url,
                    callback_headers=payload.callback_headers,
                    notify_on=payload.notify_on,
                    reminder_seconds=payload.reminder_seconds,
                    reminder_message=payload.reminder_message,
                )
                registered = self._register_task_notification(
                    tenant.account_id,
                    tenant.user_id,
                    payload.session_id,
                    task_id,
                    config,
                    background_tasks=background_tasks,
                )
                if not registered:
                    raise ValueError("callbackUrl is required.")
                return RegisterTaskNotificationResponse(
                    Result=RegisterTaskNotificationResult(
                        task_id=task_id,
                        account_id=tenant.account_id,
                        user_id=tenant.user_id,
                        session_id=payload.session_id,
                        callback_url=config.callback_url,
                        notify_on=_normalize_notify_on(config.notify_on),
                        reminder_seconds=max(0.0, float(config.reminder_seconds or 0)),
                    )
                )
            except Exception as e:
                logger.exception(
                    "event=task_notification.register_failed task_id={} user_id={}", task_id, payload.user_id
                )
                return RegisterTaskNotificationResponse(Error=_error_info(e))

        @self.app.post("/callback/webhook")
        async def receive_webhook(request: Request):
            # TODO 接收 webhook 后和 task server 同步消息
            """接收 A2A webhook 回调，只处理终态"""
            try:
                payload = await request.json()
                self._verify_webhook_token(request, payload)
                logger.debug("event=webhook.received.payload payload={}", payload)

                # 验证格式
                webhook_data = A2AWebhookPayload(**payload)
                task_id = webhook_data.id

                # 检查是否为终态
                state = webhook_data.status.get("state")
                terminal_states = (
                    "completed",
                    "failed",
                    "canceled",
                    "rejected",
                    "input-required",
                    "auth-required",
                    "unknown",
                )

                if state not in terminal_states:
                    return {
                        "status": "skipped",
                        "reason": f"non-terminal state: {state}",
                    }

                # 打印终态结果
                logger.info(
                    "event=webhook.terminal_received task_id={} state={} context_id={}",
                    task_id,
                    state,
                    webhook_data.contextId,
                )

                # 存储结果
                self.webhook_results[task_id] = webhook_data

                # 唤醒等待的协程
                if task_id in self.webhook_events:
                    self.webhook_events[task_id].set()

                return {"status": "success"}
            except Exception as e:
                logger.exception("event=webhook.process_failed")
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "message": str(e)},
                )

    def run(self):
        import uvicorn

        uvicorn.run(self.app, host=self.host, port=self.port)

    def _task_status_key(self, account_id: str, user_id: str, task_id: str) -> str:
        return f"{resolve_account_id(account_id)}:{user_id}:{task_id}"

    def _set_task_status(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        status: str,
        *,
        error: str | None = None,
    ) -> None:
        key = self._task_status_key(account_id, user_id, task_id)
        payload = {
            "account_id": resolve_account_id(account_id),
            "user_id": user_id,
            "session_id": session_id,
            "task_id": task_id,
            "status": status,
            "updated_at": time.time(),
        }
        if error:
            payload["error"] = error
        self.task_status_cache[key] = payload
        self._notify_task_status(payload)

    def _get_task_status(
        self,
        account_id: str,
        user_id: str,
        task_id: str,
    ) -> Dict[str, Any]:
        return dict(self.task_status_cache.get(self._task_status_key(account_id, user_id, task_id), {}))

    def _register_task_notification(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        config: TaskNotificationConfig | None,
        *,
        background_tasks: BackgroundTasks | None = None,
    ) -> bool:
        if config is None or not config.callback_url.strip():
            return False
        callback_url = _validate_callback_url(config.callback_url)
        normalized = TaskNotificationConfig(
            callback_url=callback_url,
            callback_headers=dict(config.callback_headers or {}),
            notify_on=_normalize_notify_on(config.notify_on),
            reminder_seconds=max(0.0, float(config.reminder_seconds or 0)),
            reminder_message=config.reminder_message,
        )
        key = self._task_status_key(account_id, user_id, task_id)
        self.task_notification_cache[key] = normalized
        logger.info(
            "event=task_notification.registered task_id={} account_id={} user_id={} notify_on={} reminder_seconds={}",
            task_id,
            resolve_account_id(account_id),
            user_id,
            ",".join(normalized.notify_on),
            normalized.reminder_seconds,
        )
        if normalized.reminder_seconds > 0:
            if background_tasks is not None:
                background_tasks.add_task(
                    self._run_async_callback,
                    self._send_task_reminder_after(
                        account_id=resolve_account_id(account_id),
                        user_id=user_id,
                        task_id=task_id,
                        delay_seconds=normalized.reminder_seconds,
                    ),
                )
            else:
                self._schedule_async_callback(
                    self._send_task_reminder_after(
                        account_id=resolve_account_id(account_id),
                        user_id=user_id,
                        task_id=task_id,
                        delay_seconds=normalized.reminder_seconds,
                    )
                )
        cached = self._get_task_status(account_id, user_id, task_id)
        if cached:
            self._notify_task_status(cached)
        return True

    def _notify_task_status(self, status_payload: Dict[str, Any]) -> None:
        status = str(status_payload.get("status") or "").lower()
        key = self._task_status_key(
            str(status_payload.get("account_id") or ""),
            str(status_payload.get("user_id") or ""),
            str(status_payload.get("task_id") or ""),
        )
        config = self.task_notification_cache.get(key)
        if config is None:
            return
        if status not in _normalize_notify_on(config.notify_on):
            return
        self._schedule_async_callback(
            self._post_task_notification(
                config=config,
                event_type="task.status_changed",
                status_payload=status_payload,
            )
        )

    async def _send_task_reminder_after(
        self,
        *,
        account_id: str,
        user_id: str,
        task_id: str,
        delay_seconds: float,
    ) -> None:
        await asyncio.sleep(delay_seconds)
        key = self._task_status_key(account_id, user_id, task_id)
        config = self.task_notification_cache.get(key)
        if config is None:
            return
        status_payload = self._get_task_status(account_id, user_id, task_id)
        status = str(status_payload.get("status") or "").lower()
        if status in _TASK_TERMINAL_STATUSES:
            return
        await self._post_task_notification(
            config=config,
            event_type="task.reminder",
            status_payload=status_payload,
            message=config.reminder_message or "Task is still running.",
        )

    def _schedule_async_callback(self, coro) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            thread = threading.Thread(
                target=self._run_async_callback,
                args=(coro,),
                daemon=True,
            )
            thread.start()

    def _run_async_callback(self, coro) -> None:
        asyncio.run(coro)

    async def _post_task_notification(
        self,
        *,
        config: TaskNotificationConfig,
        event_type: str,
        status_payload: Dict[str, Any],
        message: str = "",
    ) -> None:
        body = {
            "event": event_type,
            "accountId": status_payload.get("account_id"),
            "userId": status_payload.get("user_id"),
            "sessionId": status_payload.get("session_id"),
            "taskId": status_payload.get("task_id"),
            "status": status_payload.get("status"),
            "updatedAt": status_payload.get("updated_at"),
            "message": message,
        }
        if status_payload.get("error"):
            body["error"] = status_payload.get("error")
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(
                    config.callback_url,
                    json=body,
                    headers=dict(config.callback_headers or {}),
                )
                response.raise_for_status()
            logger.info(
                "event=task_notification.delivered task_id={} event_type={} status={}",
                body.get("taskId"),
                event_type,
                body.get("status"),
            )
        except Exception as exc:
            logger.warning(
                "event=task_notification.delivery_failed task_id={} event_type={} error={}",
                body.get("taskId"),
                event_type,
                _build_error_message(exc),
            )

    def _verify_webhook_token(self, request: Request, payload: dict[str, Any]) -> None:
        expected = (self.actual_host_api_key or "").strip()
        require_token = os.getenv("SUPERVISOR_WEBHOOK_REQUIRE_TOKEN", "true").strip().lower() not in {
            "0",
            "false",
            "off",
            "none",
        }
        if not require_token:
            return
        if not expected:
            raise TenantAccessError("webhook token is required but not configured.")

        provided = (
            request.headers.get("x-webhook-token")
            or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            or request.query_params.get("token")
            or str(payload.get("token") or "").strip()
        )
        if provided != expected:
            raise TenantAccessError("invalid webhook token.")

    def _create_task_background(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ) -> None:
        self._set_task_status(account_id, user_id, session_id, task_id, "planning")
        try:
            self._create_task_for_mode(account_id, user_id, session_id, task_id, prompt)
            self._set_task_status(account_id, user_id, session_id, task_id, "planned")
        except Exception as exc:
            error = _build_error_message(exc)
            self._set_task_status(account_id, user_id, session_id, task_id, "failed", error=error)
            logger.exception(
                "event=create_task.background_failed task_id={} account_id={} user_id={}", task_id, account_id, user_id
            )
            raise

    async def _execute_task_background(
        self,
        executor_instance: Executor,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
    ) -> None:
        try:
            await executor_instance.execute(task_id)
            self._set_task_status(account_id, user_id, session_id, task_id, "completed")
        except Exception as exc:
            error = _build_error_message(exc)
            self._set_task_status(account_id, user_id, session_id, task_id, "failed", error=error)
            logger.exception(
                "event=run_task.background_failed task_id={} account_id={} user_id={}", task_id, account_id, user_id
            )
            raise

    def _run_orchestrator_background(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
    ) -> None:
        try:
            self.orchestrator.run_task_loop(account_id, user_id, session_id, task_id)
            self._set_task_status(account_id, user_id, session_id, task_id, "completed")
        except Exception as exc:
            error = _build_error_message(exc)
            self._set_task_status(account_id, user_id, session_id, task_id, "failed", error=error)
            logger.exception(
                "event=orchestrator.background_failed task_id={} account_id={} user_id={}", task_id, account_id, user_id
            )
            raise

    def _create_task_for_mode(
        self,
        account_id: str,
        user_id: str,
        session_id: str,
        task_id: str,
        prompt: str,
    ) -> None:
        account_id = resolve_account_id(account_id)
        if self.runtime_mode == RUNTIME_MODE_PLANNER_EXECUTOR:
            self.plan_agent.exec_plan_task(account_id, user_id, session_id, task_id, prompt)
            return
        self.orchestrator.create_task(account_id, user_id, session_id, task_id, prompt)


if __name__ == "__main__":
    configure_supervisor_logging()

    server = DriverServer(
        # 本地测试可通过 SUPERVISOR_HOST=127.0.0.1 避免绑定所有网卡。
        host=_get_server_host(),
        port=_get_server_port(),
        max_concurrent_tasks=10,
    )

    server.run()
