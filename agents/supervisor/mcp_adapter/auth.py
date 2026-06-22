from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from .errors import MCPAuthError
from .models import MCPCallContext, MCPServerDescriptor
from .secret_provider import SecretProvider


@dataclass(frozen=True)
class _TokenEntry:
    token: str
    expires_at: float


TokenFetcher = Callable[[MCPServerDescriptor], Awaitable[_TokenEntry]]


class MCPAuthProvider:
    """Builds outgoing headers based on per-tenant auth config."""

    def __init__(
        self,
        secrets: SecretProvider,
        *,
        token_fetcher: TokenFetcher | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._secrets = secrets
        self._token_fetcher = token_fetcher
        self._clock = clock
        self._token_cache: dict[tuple[str, str], _TokenEntry] = {}

    async def headers_for(
        self,
        server: MCPServerDescriptor,
        ctx: MCPCallContext,
    ) -> dict[str, str]:
        headers: dict[str, str] = {}
        auth = server.auth
        try:
            if auth.mode == "none":
                pass
            elif auth.mode == "bearer":
                token = self._secrets.resolve(auth.bearer_token_ref)
                headers[auth.header_name or "Authorization"] = f"Bearer {token}"
            elif auth.mode == "api_key_header":
                key = self._secrets.resolve(auth.api_key_ref)
                headers[auth.header_name or "X-Api-Key"] = key
            elif auth.mode == "oauth2_cc":
                token = await self._oauth2_token(server, ctx)
                headers[auth.header_name or "Authorization"] = f"Bearer {token}"
            elif auth.mode == "mtls":
                # mtls is configured at the transport layer; no header injection
                pass
            else:
                raise MCPAuthError(f"unsupported auth mode {auth.mode!r}")
        except MCPAuthError:
            raise
        except KeyError as exc:
            raise MCPAuthError(
                f"missing credential reference: {exc}",
                details={"server_id": server.server_id, "mode": auth.mode},
            ) from exc
        except Exception as exc:  # pragma: no cover - defensive
            raise MCPAuthError(
                "failed to resolve credentials",
                details={"server_id": server.server_id, "mode": auth.mode},
            ) from exc

        if auth.propagate_user_identity:
            headers.setdefault("X-Acct-Id", ctx.account_id)
            headers.setdefault("X-User-Id", ctx.user_id)
            headers.setdefault("X-Trace-Id", ctx.trace_id)

        return headers

    async def _oauth2_token(
        self,
        server: MCPServerDescriptor,
        ctx: MCPCallContext,
    ) -> str:
        if server.auth.oauth2 is None:
            raise MCPAuthError("oauth2 config missing")

        cache_key = (ctx.account_id, server.server_id)
        cached = self._token_cache.get(cache_key)
        if cached is not None and cached.expires_at > self._clock() + 60:
            return cached.token

        if self._token_fetcher is None:
            raise MCPAuthError("oauth2 token fetcher not configured")

        entry = await self._token_fetcher(server)
        self._token_cache[cache_key] = entry
        return entry.token

    def invalidate(self, account_id: str, server_id: str) -> None:
        self._token_cache.pop((account_id, server_id), None)


def make_token_entry(token: str, ttl_seconds: float, clock=time.time) -> _TokenEntry:
    return _TokenEntry(token=token, expires_at=clock() + ttl_seconds)
