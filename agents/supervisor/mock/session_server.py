from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote_plus
from uuid import uuid4

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Request
from google.adk.events import Event
from google.adk.sessions import BaseSessionService, Session
from google.adk.sessions.base_session_service import GetSessionConfig
from google.adk.sessions.state import State
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class CamelCaseModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class CreateSessionRequest(CamelCaseModel):
    app_name: str
    user_id: str
    state: dict[str, Any] = Field(default_factory=dict)
    session_id: Optional[str] = None


class AppendEventRequest(CamelCaseModel):
    event: dict[str, Any]
    session: Optional[dict[str, Any]] = None


session_service: BaseSessionService | None = None
app = FastAPI(title="Mock ADK Session Server")


def _env_first(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip():
            return value.strip()
    return default


def build_postgresql_db_url() -> str:
    db_url = (os.getenv("SESSION_SERVER_POSTGRESQL_DB_URL") or "").strip()
    if db_url:
        return db_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    host = _env_first("SESSION_SERVER_POSTGRESQL_HOST", "DATABASE_POSTGRESQL_HOST")
    port = _env_first(
        "SESSION_SERVER_POSTGRESQL_PORT",
        "DATABASE_POSTGRESQL_PORT",
        default="5432",
    )
    user = _env_first("SESSION_SERVER_POSTGRESQL_USER", "DATABASE_POSTGRESQL_USER")
    password = _env_first(
        "SESSION_SERVER_POSTGRESQL_PASSWORD",
        "DATABASE_POSTGRESQL_PASSWORD",
    )
    database = _env_first(
        "SESSION_SERVER_POSTGRESQL_DATABASE",
        "DATABASE_POSTGRESQL_DATABASE",
    )
    missing = [
        name
        for name, value in (
            ("host", host),
            ("port", port),
            ("user", user),
            ("password", password),
            ("database", database),
        )
        if not value
    ]
    if missing:
        raise ValueError(
            "Missing PostgreSQL session server config: "
            f"{', '.join(missing)}. Set SESSION_SERVER_POSTGRESQL_DB_URL or "
            "SESSION_SERVER_POSTGRESQL_* / DATABASE_POSTGRESQL_* variables."
        )

    return f"postgresql://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/{database}"


def _utc_now_without_tz() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _datetime_to_timestamp(value: datetime | None) -> float:
    if value is None:
        return 0.0
    return value.timestamp()


def _encode_json(value: dict[str, Any] | None) -> str:
    return json.dumps(value or {}, ensure_ascii=False)


def _decode_json(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        return json.loads(value)
    return dict(value)


def _extract_state_delta(
    state: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    deltas = {"app": {}, "user": {}, "session": {}}
    for key, value in (state or {}).items():
        if key.startswith(State.APP_PREFIX):
            deltas["app"][key.removeprefix(State.APP_PREFIX)] = value
        elif key.startswith(State.USER_PREFIX):
            deltas["user"][key.removeprefix(State.USER_PREFIX)] = value
        elif not key.startswith(State.TEMP_PREFIX):
            deltas["session"][key] = value
    return deltas


def _merge_state(
    app_state: dict[str, Any] | None,
    user_state: dict[str, Any] | None,
    session_state: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(session_state or {})
    for key, value in (app_state or {}).items():
        merged[f"{State.APP_PREFIX}{key}"] = value
    for key, value in (user_state or {}).items():
        merged[f"{State.USER_PREFIX}{key}"] = value
    return merged


class DirectPostgreSqlSessionService(BaseSessionService):
    """ADK session service implemented with direct PostgreSQL SQL statements."""

    def __init__(self, db_url: str) -> None:
        self.db_url = db_url
        self._pool: asyncpg.Pool | None = None

    async def _get_pool(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(dsn=self.db_url)
        return self._pool

    async def _prepare_tables(self, conn: asyncpg.Connection) -> None:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS adk_internal_metadata (
                key VARCHAR(128) PRIMARY KEY,
                value VARCHAR(1024) NOT NULL
            )
            """
        )
        await conn.execute(
            """
            INSERT INTO adk_internal_metadata (key, value)
            VALUES ('schema_version', '1')
            ON CONFLICT (key) DO NOTHING
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_states (
                app_name VARCHAR(128) PRIMARY KEY,
                state JSONB NOT NULL DEFAULT '{}'::jsonb,
                update_time TIMESTAMP NOT NULL DEFAULT NOW()
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_states (
                app_name VARCHAR(128) NOT NULL,
                user_id VARCHAR(128) NOT NULL,
                state JSONB NOT NULL DEFAULT '{}'::jsonb,
                update_time TIMESTAMP NOT NULL DEFAULT NOW(),
                PRIMARY KEY (app_name, user_id)
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                app_name VARCHAR(128) NOT NULL,
                user_id VARCHAR(128) NOT NULL,
                id VARCHAR(128) NOT NULL,
                state JSONB NOT NULL DEFAULT '{}'::jsonb,
                create_time TIMESTAMP NOT NULL DEFAULT NOW(),
                update_time TIMESTAMP NOT NULL DEFAULT NOW(),
                PRIMARY KEY (app_name, user_id, id)
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id VARCHAR(128) NOT NULL,
                app_name VARCHAR(128) NOT NULL,
                user_id VARCHAR(128) NOT NULL,
                session_id VARCHAR(128) NOT NULL,
                invocation_id VARCHAR(1024) NOT NULL,
                timestamp TIMESTAMP NOT NULL DEFAULT NOW(),
                event_data JSONB,
                PRIMARY KEY (id, app_name, user_id, session_id),
                FOREIGN KEY (app_name, user_id, session_id)
                    REFERENCES sessions(app_name, user_id, id)
                    ON DELETE CASCADE
            )
            """
        )

    async def _fetch_state(
        self,
        conn: asyncpg.Connection,
        *,
        app_name: str,
        user_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        app_row = await conn.fetchrow(
            "SELECT state FROM app_states WHERE app_name = $1",
            app_name,
        )
        user_row = await conn.fetchrow(
            "SELECT state FROM user_states WHERE app_name = $1 AND user_id = $2",
            app_name,
            user_id,
        )
        return (
            _decode_json(app_row["state"] if app_row else None),
            _decode_json(user_row["state"] if user_row else None),
        )

    def _row_to_session(
        self,
        row: asyncpg.Record,
        *,
        app_state: dict[str, Any] | None = None,
        user_state: dict[str, Any] | None = None,
        events: list[Event] | None = None,
    ) -> Session:
        return Session(
            app_name=row["app_name"],
            user_id=row["user_id"],
            id=row["id"],
            state=_merge_state(app_state, user_state, _decode_json(row["state"])),
            events=events or [],
            last_update_time=_datetime_to_timestamp(row["update_time"]),
        )

    @staticmethod
    def _row_to_event(row: asyncpg.Record) -> Event:
        event_data = _decode_json(row["event_data"])
        return Event.model_validate(
            {
                **event_data,
                "id": row["id"],
                "invocationId": row["invocation_id"],
                "timestamp": _datetime_to_timestamp(row["timestamp"]),
            }
        )

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: Optional[dict[str, Any]] = None,
        session_id: Optional[str] = None,
    ) -> Session:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await self._prepare_tables(conn)
            async with conn.transaction():
                existing = None
                if session_id:
                    existing = await conn.fetchrow(
                        """
                        SELECT * FROM sessions
                        WHERE app_name = $1 AND user_id = $2 AND id = $3
                        """,
                        app_name,
                        user_id,
                        session_id,
                    )
                if existing is not None:
                    raise ValueError(f"Session with id {session_id} already exists.")

                state_deltas = _extract_state_delta(state)
                now = _utc_now_without_tz()
                await conn.execute(
                    """
                    INSERT INTO app_states (app_name, state, update_time)
                    VALUES ($1, $2::jsonb, $3)
                    ON CONFLICT (app_name) DO UPDATE
                    SET state = app_states.state || EXCLUDED.state,
                        update_time = EXCLUDED.update_time
                    """,
                    app_name,
                    _encode_json(state_deltas["app"]),
                    now,
                )
                await conn.execute(
                    """
                    INSERT INTO user_states (app_name, user_id, state, update_time)
                    VALUES ($1, $2, $3::jsonb, $4)
                    ON CONFLICT (app_name, user_id) DO UPDATE
                    SET state = user_states.state || EXCLUDED.state,
                        update_time = EXCLUDED.update_time
                    """,
                    app_name,
                    user_id,
                    _encode_json(state_deltas["user"]),
                    now,
                )
                row = await conn.fetchrow(
                    """
                    INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time)
                    VALUES ($1, $2, $3, $4::jsonb, $5, $5)
                    RETURNING *
                    """,
                    app_name,
                    user_id,
                    session_id or uuid4().hex,
                    _encode_json(state_deltas["session"]),
                    now,
                )
                app_state, user_state = await self._fetch_state(
                    conn,
                    app_name=app_name,
                    user_id=user_id,
                )
                return self._row_to_session(row, app_state=app_state, user_state=user_state)

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: Optional[GetSessionConfig] = None,
    ) -> Optional[Session]:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await self._prepare_tables(conn)
            row = await conn.fetchrow(
                """
                SELECT * FROM sessions
                WHERE app_name = $1 AND user_id = $2 AND id = $3
                """,
                app_name,
                user_id,
                session_id,
            )
            if row is None:
                return None

            after_timestamp = config.after_timestamp if config else None
            num_recent_events = config.num_recent_events if config else None
            event_rows = await conn.fetch(
                """
                SELECT * FROM events
                WHERE app_name = $1
                  AND user_id = $2
                  AND session_id = $3
                  AND ($4::timestamp IS NULL OR timestamp >= $4::timestamp)
                ORDER BY timestamp DESC
                LIMIT COALESCE($5::integer, 2147483647)
                """,
                app_name,
                user_id,
                session_id,
                (datetime.fromtimestamp(after_timestamp) if after_timestamp is not None else None),
                num_recent_events,
            )
            events = [self._row_to_event(event_row) for event_row in reversed(event_rows)]
            app_state, user_state = await self._fetch_state(
                conn,
                app_name=app_name,
                user_id=user_id,
            )
            return self._row_to_session(
                row,
                app_state=app_state,
                user_state=user_state,
                events=events,
            )

    async def list_sessions(self, *, app_name: str, user_id: Optional[str] = None):
        from google.adk.sessions.base_session_service import (
            ListSessionsResponse,
        )

        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await self._prepare_tables(conn)
            rows = await conn.fetch(
                """
                SELECT * FROM sessions
                WHERE app_name = $1
                  AND ($2::varchar IS NULL OR user_id = $2)
                ORDER BY update_time DESC
                """,
                app_name,
                user_id,
            )
            app_row = await conn.fetchrow(
                "SELECT state FROM app_states WHERE app_name = $1",
                app_name,
            )
            app_state = _decode_json(app_row["state"] if app_row else None)
            user_rows = await conn.fetch(
                """
                SELECT user_id, state FROM user_states
                WHERE app_name = $1
                  AND ($2::varchar IS NULL OR user_id = $2)
                """,
                app_name,
                user_id,
            )
            user_states = {row["user_id"]: _decode_json(row["state"]) for row in user_rows}
            return ListSessionsResponse(
                sessions=[
                    self._row_to_session(
                        row,
                        app_state=app_state,
                        user_state=user_states.get(row["user_id"], {}),
                    )
                    for row in rows
                ]
            )

    async def delete_session(self, *, app_name: str, user_id: str, session_id: str) -> None:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await self._prepare_tables(conn)
            await conn.execute(
                """
                DELETE FROM sessions
                WHERE app_name = $1 AND user_id = $2 AND id = $3
                """,
                app_name,
                user_id,
                session_id,
            )

    async def append_event(self, session: Session, event: Event) -> Event:
        if event.partial:
            return event

        event = self._trim_temp_delta_state(event)
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            await self._prepare_tables(conn)
            async with conn.transaction():
                session_row = await conn.fetchrow(
                    """
                    SELECT * FROM sessions
                    WHERE app_name = $1 AND user_id = $2 AND id = $3
                    FOR UPDATE
                    """,
                    session.app_name,
                    session.user_id,
                    session.id,
                )
                if session_row is None:
                    raise ValueError(f"Session {session.id} not found.")

                state_deltas = _extract_state_delta(event.actions.state_delta if event.actions else {})
                event_time = datetime.fromtimestamp(event.timestamp)
                if state_deltas["app"]:
                    await conn.execute(
                        """
                        UPDATE app_states
                        SET state = state || $2::jsonb, update_time = $3
                        WHERE app_name = $1
                        """,
                        session.app_name,
                        _encode_json(state_deltas["app"]),
                        event_time,
                    )
                if state_deltas["user"]:
                    await conn.execute(
                        """
                        UPDATE user_states
                        SET state = state || $3::jsonb, update_time = $4
                        WHERE app_name = $1 AND user_id = $2
                        """,
                        session.app_name,
                        session.user_id,
                        _encode_json(state_deltas["user"]),
                        event_time,
                    )
                if state_deltas["session"]:
                    await conn.execute(
                        """
                        UPDATE sessions
                        SET state = state || $4::jsonb, update_time = $5
                        WHERE app_name = $1 AND user_id = $2 AND id = $3
                        """,
                        session.app_name,
                        session.user_id,
                        session.id,
                        _encode_json(state_deltas["session"]),
                        event_time,
                    )
                else:
                    await conn.execute(
                        """
                        UPDATE sessions
                        SET update_time = $4
                        WHERE app_name = $1 AND user_id = $2 AND id = $3
                        """,
                        session.app_name,
                        session.user_id,
                        session.id,
                        event_time,
                    )

                await conn.execute(
                    """
                    INSERT INTO events (
                        id, app_name, user_id, session_id,
                        invocation_id, timestamp, event_data
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
                    """,
                    event.id,
                    session.app_name,
                    session.user_id,
                    session.id,
                    event.invocation_id,
                    event_time,
                    _encode_json(event.model_dump(exclude_none=True, mode="json")),
                )

        await super().append_event(session=session, event=event)
        session.last_update_time = event.timestamp
        return event

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()


def build_postgresql_session_service() -> BaseSessionService:
    return DirectPostgreSqlSessionService(db_url=build_postgresql_db_url())


def get_session_service() -> BaseSessionService:
    global session_service
    if session_service is None:
        session_service = build_postgresql_session_service()
    return session_service


async def require_api_key(request: Request) -> None:
    expected = (os.getenv("SESSION_SERVER_API_KEY") or "").strip()
    if not expected:
        return

    authorization = request.headers.get("Authorization", "")
    x_api_key = request.headers.get("X-API-Key", "")
    if authorization == f"Bearer {expected}" or x_api_key == expected:
        return
    raise HTTPException(status_code=401, detail="invalid session server api key")


def dump_session(session: Session) -> dict[str, Any]:
    return session.model_dump(mode="json", by_alias=True)


def dump_event(event: Event) -> dict[str, Any]:
    return event.model_dump(mode="json", by_alias=True)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/sessions", dependencies=[Depends(require_api_key)])
async def create_session(payload: CreateSessionRequest) -> dict[str, Any]:
    service = get_session_service()
    session = await service.create_session(
        app_name=payload.app_name,
        user_id=payload.user_id,
        state=payload.state,
        session_id=payload.session_id,
    )
    return {"session": dump_session(session)}


@app.get("/sessions", dependencies=[Depends(require_api_key)])
async def list_sessions(
    appName: str,
    userId: Optional[str] = None,
) -> dict[str, Any]:
    service = get_session_service()
    response = await service.list_sessions(app_name=appName, user_id=userId)
    return response.model_dump(mode="json", by_alias=True)


@app.get(
    "/sessions/{app_name}/{user_id}/{session_id}",
    dependencies=[Depends(require_api_key)],
)
async def get_session(
    app_name: str,
    user_id: str,
    session_id: str,
    numRecentEvents: Optional[int] = None,
    afterTimestamp: Optional[float] = None,
) -> dict[str, Any]:
    service = get_session_service()
    session = await service.get_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
        config=GetSessionConfig(
            num_recent_events=numRecentEvents,
            after_timestamp=afterTimestamp,
        ),
    )
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {"session": dump_session(session)}


@app.delete(
    "/sessions/{app_name}/{user_id}/{session_id}",
    dependencies=[Depends(require_api_key)],
)
async def delete_session(app_name: str, user_id: str, session_id: str) -> dict[str, str]:
    service = get_session_service()
    await service.delete_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
    )
    return {"status": "deleted"}


@app.post(
    "/sessions/{app_name}/{user_id}/{session_id}/events",
    dependencies=[Depends(require_api_key)],
)
async def append_event(
    app_name: str,
    user_id: str,
    session_id: str,
    payload: AppendEventRequest,
) -> dict[str, Any]:
    event = Event.model_validate(payload.event)
    service = get_session_service()
    session = await service.get_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")

    saved_event = await service.append_event(session=session, event=event)
    return {"event": dump_event(saved_event)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("SESSION_SERVER_HOST", "0.0.0.0"),
        port=int(os.getenv("SESSION_SERVER_PORT", "18080")),
    )
