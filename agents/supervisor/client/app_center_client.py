import json
import os
from dataclasses import dataclass
from typing import Any, Optional

from veadk.auth.veauth.utils import get_credential_from_vefaas_iam
from veadk.utils.volcengine_sign import ve_request

from account import resolve_account_id


def _get_credential():
    ak = os.getenv("VOLCENGINE_ACCESS_KEY")
    sk = os.getenv("VOLCENGINE_SECRET_KEY")
    header = {}
    if not (ak and sk):
        credential = get_credential_from_vefaas_iam()
        ak = credential.access_key_id
        sk = credential.secret_access_key
        header = {"X-Security-Token": credential.session_token}
    return ak, sk, header


def _drop_none(value: object) -> object:
    if isinstance(value, dict):
        return {key: _drop_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_drop_none(item) for item in value]
    return value


@dataclass
class CreateTaskRequest:
    user_id: str
    account_id: str
    session_id: str
    task_id: str
    prompt: str
    model: str
    task_name: str = ""
    task_desc: str = ""
    mode: str = "automatic"

    def to_json(self) -> dict[str, Any]:
        # The API expects UpperCamelCase keys (e.g. TaskId), not snake_case.
        payload = _drop_none(
            {
                "UserId": self.user_id,
                "AccountID": resolve_account_id(self.account_id),
                "SessionId": self.session_id,
                "TaskId": self.task_id,
                "TaskName": self.task_name,
                "TaskDesc": self.task_desc,
                "Prompt": self.prompt,
                "Model": self.model,
                "Mode": self.mode,
            }
        )
        if not isinstance(payload, dict):
            raise TypeError("CreateTaskRequest.to_json() must return dict")
        return payload


@dataclass
class CreateTaskResponse:
    task_id: str
    status: Optional[str] = None
    session_id: Optional[str] = None

    @classmethod
    def from_json(cls, payload: object) -> "CreateTaskResponse":
        if isinstance(payload, str):
            payload = json.loads(payload)
        if not isinstance(payload, dict):
            raise ValueError("invalid create_task response payload")
        # Be tolerant to different casing styles from upstream.
        task_id = payload.get("task_id") or payload.get("TaskId") or ""
        status = payload.get("status") or payload.get("Status")
        session_id = payload.get("session_id") or payload.get("SessionId")
        return cls(
            task_id=str(task_id),
            status=str(status) if status is not None else None,
            session_id=str(session_id) if session_id is not None else None,
        )


@dataclass
class RuntimeArtifactEvent:
    artifact_id: str
    dispatch_id: Optional[str] = None
    artifact: Optional[str] = None
    summary: Optional[str] = None
    is_complete: Optional[bool] = None

    def to_json(self) -> dict[str, Any]:
        payload = _drop_none(
            {
                "DispatchId": self.dispatch_id,
                "ArtifactId": self.artifact_id,
                "Artifact": self.artifact,
                "Summary": self.summary,
                "IsComplete": self.is_complete,
            }
        )
        if not isinstance(payload, dict):
            raise TypeError("RuntimeArtifactEvent.to_json() must return dict")
        return payload


@dataclass
class RuntimeUpdate:
    sub_task_id: str
    dispatch_id: Optional[str] = None
    a2a_task_id: Optional[str] = None
    state: Optional[str] = None
    final: Optional[bool] = None
    notify_mode: Optional[str] = None
    agent_card_id: Optional[str] = None
    artifact_event: Optional[RuntimeArtifactEvent] = None

    def to_json(self) -> dict[str, Any]:
        payload = _drop_none(
            {
                "SubTaskId": self.sub_task_id,
                "DispatchId": self.dispatch_id,
                "A2aTaskId": self.a2a_task_id,
                "State": self.state,
                "Final": self.final,
                "NotifyMode": self.notify_mode,
                "AgentCardId": self.agent_card_id,
                "ArtifactEvent": None if self.artifact_event is None else self.artifact_event.to_json(),
            }
        )
        if not isinstance(payload, dict):
            raise TypeError("RuntimeUpdate.to_json() must return dict")
        return payload


@dataclass
class UpdateTaskRequest:
    user_id: Optional[str] = None
    account_id: Optional[str] = None
    session_id: Optional[str] = None
    task_id: Optional[str] = None
    task_name: Optional[str] = None
    task_desc: Optional[str] = None
    prompt: Optional[str] = None
    plan_type: Optional[str] = None
    plan: Optional[str] = None
    metadata: Optional[dict[str, str]] = None
    runtime_updates: Optional[list[RuntimeUpdate]] = None
    status: Optional[str] = None

    def to_json(self) -> dict[str, Any]:
        payload = _drop_none(
            {
                "UserId": self.user_id,
                "AccountID": resolve_account_id(self.account_id),
                "SessionId": self.session_id,
                "TaskId": self.task_id,
                "TaskName": self.task_name,
                "TaskDesc": self.task_desc,
                "Prompt": self.prompt,
                "PlanType": self.plan_type,
                "Plan": self.plan,
                "Metadata": self.metadata,
                "RuntimeUpdates": None
                if self.runtime_updates is None
                else [update.to_json() for update in self.runtime_updates],
                "Status": self.status,
            }
        )
        if not isinstance(payload, dict):
            raise TypeError("UpdateTaskRequest.to_json() must return dict")
        return payload


class AppCenterClient:
    def __init__(self):
        self.region = os.getenv("Region", "cn-beijing")
        self.service = "arkclaw_stg"
        self.version = "2026-03-01"
        self.host = "open.volcengineapi.com"

    def create_task(self, req: CreateTaskRequest) -> CreateTaskResponse:
        ak, sk, header = _get_credential()
        res = ve_request(
            request_body=req.to_json(),
            action="CreateTask",
            ak=ak,
            sk=sk,
            service=self.service,
            version=self.version,
            region=self.region,
            host=self.host,
            header=header,
            scheme="http",
        )
        root = res or {}
        payload = root.get("Result")
        if payload is None:
            raise Exception(f"AppCenterClient create_task error: {res}")
        return CreateTaskResponse.from_json(payload)

    def update_task(self, req: UpdateTaskRequest) -> dict:
        ak, sk, header = _get_credential()
        res = ve_request(
            request_body=req.to_json(),
            action="UpdateTask",
            ak=ak,
            sk=sk,
            service=self.service,
            version=self.version,
            region=self.region,
            host=self.host,
            header=header,
            scheme="http",
        )
        root = res or {}
        result = root.get("Result")
        if result is None:
            raise Exception(f"AppCenterClient update_task error: {res}")
        return result

    def get_task(self, account_id, user_id, task_id: str):
        ak, sk, header = _get_credential()
        res = ve_request(
            request_body={
                "AccountID": resolve_account_id(account_id),
                "UserId": user_id,
                "TaskId": task_id,
            },
            action="GetTask",
            ak=ak,
            sk=sk,
            service=self.service,
            version=self.version,
            region=self.region,
            host=self.host,
            header=header,
            scheme="http",
        )
        root = res or {}
        result = root.get("Result")
        if result is None:
            raise Exception(f"AppCenterClient get_task error: {res}")
        return result
