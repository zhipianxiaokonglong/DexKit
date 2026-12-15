"""Read-only gate tests (T3)."""

from __future__ import annotations

from typing import Any

import pytest

from dexkit.adapters.mock import MockAdapter
from dexkit.contract import ToolError
from dexkit.readonly import ReadOnlyAdapter, is_action_allowed_in_readonly
from dexkit.server import DexKitService


class SpyAdapter:
    name = "spy"

    def __init__(self) -> None:
        self.observed: list[dict[str, Any]] = []
        self.acted: list[tuple[str, dict[str, Any]]] = []
        self.cancelled: list[str | None] = []

    def health(self) -> dict[str, Any]:
        return {"ok": True, "adapter": "spy", "desktop_control": False}

    def observe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.observed.append(arguments)
        return {"active_window": {}, "text_map": "", "elements": [], "truncated": False}

    def act(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.acted.append((name, arguments))
        return {"clicked": [1, 2]}

    def cancel(self, reason: str | None = None) -> dict[str, Any]:
        self.cancelled.append(reason)
        return {"stopped": True, "reason": reason}


def test_readonly_wraps_mock_adapter_and_health_reports_flag() -> None:
    adapter = ReadOnlyAdapter(MockAdapter())
    health = adapter.health()
    assert health["readonly"] is True
    assert health["adapter"] == "mock"


def test_readonly_allows_observe_and_cancel_only() -> None:
    spy = SpyAdapter()
    adapter = ReadOnlyAdapter(spy)

    result = adapter.observe({"query": "微信"})
    assert result["text_map"] == ""
    assert spy.observed == [{"query": "微信"}]
    assert adapter.cancel("stop") == {"stopped": True, "reason": "stop"}
    assert spy.cancelled == ["stop"]
    assert spy.acted == []


@pytest.mark.parametrize(
    "name",
    [
        "screen.focus",
        "pointer.click",
        "pointer.drag",
        "pointer.scroll",
        "keyboard.type",
        "keyboard.hotkey",
        "app.launch",
    ],
)
def test_readonly_rejects_act_without_touching_adapter(name: str) -> None:
    spy = SpyAdapter()
    adapter = ReadOnlyAdapter(spy)
    with pytest.raises(ToolError) as info:
        adapter.act(name, {})
    assert info.value.code == "readonly_mode"
    assert info.value.status_code == 403
    assert spy.acted == []


def test_readonly_task_stop_act_is_not_forwarded_either() -> None:
    spy = SpyAdapter()
    adapter = ReadOnlyAdapter(spy)
    with pytest.raises(ToolError) as info:
        adapter.act("task.stop", {"reason": "x"})
    assert info.value.code == "readonly_mode"
    assert spy.acted == []


def test_service_in_readonly_returns_403_envelope_and_skips_adapter() -> None:
    spy = SpyAdapter()
    service = DexKitService(ReadOnlyAdapter(spy))

    with pytest.raises(ToolError) as info:
        service.call("pointer.click", {"x": 1, "y": 2})
    assert info.value.code == "readonly_mode"
    assert info.value.status_code == 403
    assert spy.acted == []

    # Observation still works through the service.
    envelope = service.call("screen.look", {})
    assert envelope["ok"] is True
    assert spy.observed

    # task.stop routes to cancel(), never to the wrapped act().
    stopped = service.call("task.stop", {"reason": "user"})
    assert stopped["ok"] is True
    assert spy.cancelled == ["user"]


def test_readonly_helper_predicate() -> None:
    assert is_action_allowed_in_readonly("screen.look") is True
    assert is_action_allowed_in_readonly("task.stop") is True
    assert is_action_allowed_in_readonly("pointer.click") is False
