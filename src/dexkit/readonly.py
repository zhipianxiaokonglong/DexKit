"""Read-only gate for DexKit (T3).

When enabled, every control tool is refused at the service boundary before it
can reach the adapter. Only observation (``screen.look``) and the safety stop
(``task.stop`` / cancel) remain available.
"""

from __future__ import annotations

from typing import Any

from .adapters.base import Adapter
from .contract import ToolError

READONLY_ALLOWED = frozenset({"screen.look"})
STOP_TOOLS = frozenset({"task.stop"})


class ReadOnlyAdapter:
    """Wraps an adapter and rejects every non-observation action."""

    def __init__(self, inner: Adapter) -> None:
        self._inner = inner
        self.name = getattr(inner, "name", "adapter")

    @property
    def inner(self) -> Adapter:
        return self._inner

    def health(self) -> dict[str, Any]:
        result = dict(self._inner.health())
        result["readonly"] = True
        return result

    def observe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._inner.observe(arguments)

    def act(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        # task.stop is routed to cancel() by the service; any other act is denied.
        if name in READONLY_ALLOWED or name in STOP_TOOLS:
            raise ToolError(
                "readonly_mode",
                "Read-only mode is enabled; control actions are disabled.",
                status_code=403,
            )
        raise ToolError(
            "readonly_mode",
            "Read-only mode is enabled; control actions are disabled.",
            status_code=403,
        )

    def cancel(self, reason: str | None = None) -> dict[str, Any]:
        return self._inner.cancel(reason)


def is_action_allowed_in_readonly(name: str) -> bool:
    return name in READONLY_ALLOWED or name in STOP_TOOLS
