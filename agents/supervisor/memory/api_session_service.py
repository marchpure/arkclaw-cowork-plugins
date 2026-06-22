from __future__ import annotations

import os
from typing import Any, Optional
from urllib.parse import quote

import httpx
from google.adk.events import Event
from google.adk.sessions import BaseSessionService, Session
from google.adk.sessions.base_session_service import (
    GetSessionConfig,
    ListSessionsResponse,
)


def _env_int(name: str, default: int | None) -> int | None:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float | None) -> float | None:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _build_timeout(
    timeout: float | httpx.Timeout | None,
) -> float | httpx.Timeout:
    if timeout is not None:
        return timeout

    default_timeout = _env_float("SUPERVISOR_API_SESSION_TIMEOUT", 30.0) or 30.0
    return httpx.Timeout(
        timeout=default_timeout,
        connect=_env_float("SUPERVISOR_API_SESSION_CONNECT_TIMEOUT", default_timeout),
        read=_env_float("SUPERVISOR_API_SESSION_READ_TIMEOUT", default_timeout),
        write=_env_float("SUPERVISOR_API_SESSION_WRITE_TIMEOUT", default_timeout),
        pool=_env_float("SUPERVISOR_API_SESSION_POOL_TIMEOUT", default_timeout),
    )


def _build_limits(
    *,
    limits: httpx.Limits | None,
    max_connections: int | None,
    max_keepalive_connections: int | None,
    keepalive_expiry: float | None,
) -> httpx.Limits:
    if limits is not None:
        return limits

    return httpx.Limits(
        max_connections=(
            max_connections if max_connections is not None else _env_int("SUPERVISOR_API_SESSION_MAX_CONNECTIONS", 100)
        ),
        max_keepalive_connections=(
            max_keepalive_connections
            if max_keepalive_connections is not None
            else _env_int("SUPERVISOR_API_SESSION_MAX_KEEPALIVE_CONNECTIONS", 20)
        ),
        keepalive_expiry=(
            keepalive_expiry
            if keepalive_expiry is not None
            else _env_float("SUPERVISOR_API_SESSION_KEEPALIVE_EXPIRY", 5.0)
        ),
    )


class ApiSessionService(BaseSessionService):
    """ADK session service backed by a remote session-server HTTP API."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        timeout: float | httpx.Timeout | None = None,
        headers: Optional[dict[str, str]] = None,
        transport: httpx.AsyncBaseTransport | None = None,
        limits: httpx.Limits | None = None,
        max_connections: int | None = None,
        max_keepalive_connections: int | None = None,
        keepalive_expiry: float | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("ApiSessionService requires a non-empty base_url.")
        self.base_url = base_url.strip().rstrip("/")
        self.timeout = _build_timeout(timeout)
        self.limits = _build_limits(
            limits=limits,
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
        )
        self.transport = transport
        self.headers = dict(headers or {})
        if api_key:
            self.headers.setdefault("Authorization", f"Bearer {api_key}")
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout,
                headers=self.headers,
                transport=self.transport,
                limits=self.limits,
            )
        return self._client

    async def close(self) -> None:
        if self._client is None:
            return
        await self._client.aclose()
        self._client = None

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        response = await self._get_client().request(
            method,
            path,
            json=json_body,
            params={k: v for k, v in (params or {}).items() if v is not None},
        )

        if response.status_code == 204:
            return response.status_code, {}

        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"Session API returned non-JSON response: {response.status_code} {response.text}"
            ) from exc

        if response.status_code >= 400:
            message = payload.get("detail") or payload.get("message") or payload
            raise RuntimeError(f"Session API request failed: {response.status_code} {message}")

        if not isinstance(payload, dict):
            raise RuntimeError(f"Session API returned invalid payload: {payload!r}")
        return response.status_code, payload

    def _session_path(self, app_name: str, user_id: str, session_id: str) -> str:
        return f"/sessions/{quote(app_name, safe='')}/{quote(user_id, safe='')}/{quote(session_id, safe='')}"

    @staticmethod
    def _parse_session(payload: dict[str, Any]) -> Session:
        session_payload = payload.get("session", payload)
        if not isinstance(session_payload, dict):
            raise RuntimeError(f"Session API returned invalid session payload: {payload!r}")
        return Session.model_validate(session_payload)

    @staticmethod
    def _dump_session(session: Session) -> dict[str, Any]:
        return session.model_dump(mode="json", by_alias=True)

    @staticmethod
    def _dump_event(event: Event) -> dict[str, Any]:
        return event.model_dump(mode="json", by_alias=True)

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: Optional[dict[str, Any]] = None,
        session_id: Optional[str] = None,
    ) -> Session:
        _, payload = await self._request_json(
            "POST",
            "/sessions",
            json_body={
                "appName": app_name,
                "userId": user_id,
                "state": state or {},
                "sessionId": session_id,
            },
        )
        return self._parse_session(payload)

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Optional[GetSessionConfig] = None,
    ) -> Optional[Session]:
        params: dict[str, Any] = {}
        if config is not None:
            params = {
                "numRecentEvents": config.num_recent_events,
                "afterTimestamp": config.after_timestamp,
            }
        try:
            _, payload = await self._request_json(
                "GET",
                self._session_path(app_name, user_id, session_id),
                params=params,
            )
        except RuntimeError as exc:
            if "Session API request failed: 404" in str(exc):
                return None
            raise
        return self._parse_session(payload)

    async def list_sessions(self, *, app_name: str, user_id: Optional[str] = None) -> ListSessionsResponse:
        _, payload = await self._request_json(
            "GET",
            "/sessions",
            params={"appName": app_name, "userId": user_id},
        )
        return ListSessionsResponse.model_validate(payload)

    async def delete_session(self, *, app_name: str, user_id: str, session_id: str) -> None:
        try:
            await self._request_json(
                "DELETE",
                self._session_path(app_name, user_id, session_id),
            )
        except RuntimeError as exc:
            if "Session API request failed: 404" in str(exc):
                return
            raise

    async def append_event(self, session: Session, event: Event) -> Event:
        if event.partial:
            return event

        event = self._trim_temp_delta_state(event)
        _, payload = await self._request_json(
            "POST",
            f"{self._session_path(session.app_name, session.user_id, session.id)}/events",
            json_body={
                "event": self._dump_event(event),
                "session": self._dump_session(session),
            },
        )
        event_payload = payload.get("event", payload)
        if not isinstance(event_payload, dict):
            raise RuntimeError(f"Session API returned invalid event payload: {payload!r}")

        saved_event = Event.model_validate(event_payload)
        await super().append_event(session=session, event=saved_event)
        session.last_update_time = saved_event.timestamp
        return saved_event
