from __future__ import annotations

import inspect
from typing import Any


async def maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


async def ensure_agent_session(
    *,
    session_service: Any,
    app_name: str,
    user_id: str,
    session_id: str,
    state: dict[str, Any],
    logger: Any | None = None,
):
    existing_session = await maybe_await(
        session_service.get_session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
        )
    )
    if existing_session is not None:
        if logger is not None:
            logger.info("event=session.exists app_name={} user_id={} session_id={}", app_name, user_id, session_id)
        return existing_session

    created_session = await maybe_await(
        session_service.create_session(
            app_name=app_name,
            user_id=user_id,
            session_id=session_id,
            state=state,
        )
    )
    if logger is not None:
        logger.info(
            "event=session.created app_name={} user_id={} session_id={} state_keys={}",
            app_name,
            user_id,
            session_id,
            sorted((state or {}).keys()),
        )
    return created_session


async def close_session_service(session_service: Any) -> None:
    close = getattr(session_service, "close", None)
    if close is None:
        return
    await maybe_await(close())
