from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from .errors import MCPCircuitOpenError
from .models import CircuitBreakerConfig


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class _BreakerStats:
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    opened_at: float = 0.0
    half_open_in_flight: int = 0


@dataclass
class CircuitBreaker:
    config: CircuitBreakerConfig = field(default_factory=CircuitBreakerConfig)
    clock: Callable[[], float] = field(default=time.monotonic)
    _states: dict[tuple[str, str], _BreakerStats] = field(default_factory=dict)

    def _stats(self, account_id: str, server_id: str) -> _BreakerStats:
        key = (account_id, server_id)
        if key not in self._states:
            self._states[key] = _BreakerStats()
        return self._states[key]

    def state(self, account_id: str, server_id: str) -> CircuitState:
        return self._stats(account_id, server_id).state

    def before_call(self, account_id: str, server_id: str) -> None:
        stats = self._stats(account_id, server_id)
        now = self.clock()
        if stats.state == CircuitState.OPEN:
            if now - stats.opened_at >= self.config.recovery_seconds:
                stats.state = CircuitState.HALF_OPEN
                stats.half_open_in_flight = 0
            else:
                raise MCPCircuitOpenError(
                    f"circuit open for {server_id!r}",
                    details={"account_id": account_id, "server_id": server_id},
                )
        if stats.state == CircuitState.HALF_OPEN:
            if stats.half_open_in_flight >= self.config.half_open_max_calls:
                raise MCPCircuitOpenError(
                    f"half-open quota exhausted for {server_id!r}",
                    details={"account_id": account_id, "server_id": server_id},
                )
            stats.half_open_in_flight += 1

    def on_success(self, account_id: str, server_id: str) -> None:
        stats = self._stats(account_id, server_id)
        stats.consecutive_failures = 0
        stats.half_open_in_flight = max(0, stats.half_open_in_flight - 1)
        stats.state = CircuitState.CLOSED

    def on_failure(self, account_id: str, server_id: str) -> None:
        stats = self._stats(account_id, server_id)
        stats.consecutive_failures += 1
        stats.half_open_in_flight = max(0, stats.half_open_in_flight - 1)
        if stats.state == CircuitState.HALF_OPEN:
            stats.state = CircuitState.OPEN
            stats.opened_at = self.clock()
            return
        if stats.consecutive_failures >= self.config.failure_threshold:
            stats.state = CircuitState.OPEN
            stats.opened_at = self.clock()
