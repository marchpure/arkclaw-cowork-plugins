from __future__ import annotations

from typing import Any, Literal

from veadk.memory.short_term_memory import (
    ShortTermMemory as VeadkShortTermMemory,
)
from veadk.memory.short_term_memory import (
    wrap_get_session_with_callbacks,
)

from memory.api_session_service import ApiSessionService


class ShortTermMemory(VeadkShortTermMemory):
    """VeADK ShortTermMemory with an additional API backend."""

    backend: Literal["local", "mysql", "sqlite", "postgresql", "database", "api"] = "local"

    def model_post_init(self, __context: Any) -> None:
        if self.backend != "api":
            super().model_post_init(__context)
            return

        self._session_service = ApiSessionService(**self.backend_configs)
        if self.after_load_memory_callback:
            wrap_get_session_with_callbacks(
                self._session_service,
                self.after_load_memory_callback,
            )
