"""Service-level tests without opening a socket."""

from __future__ import annotations

import pytest

from dexkit.adapters.mock import MockAdapter
from dexkit.contract import CONTRACT_VERSION, ToolError
from dexkit.server import DexKitService


@pytest.fixture()
def service() -> DexKitService:
    return DexKitService(MockAdapter())


def test_health_reports_mock_without_desktop_control(service: DexKitService) -> None:
    health = service.health()
    assert health["status"] == "ok"
    assert health["service"] == "dexkit"
    assert health["contract_version"] == CONTRACT_VERSION
    assert health["adapter"]["mock"] is True
    assert health["adapter"]["desktop_control"] is False


def test_tools_endpoint_exposes_only_semantic_names(service: DexKitService) -> None:
    names = {tool["name"] for tool in service.tools()["tools"]}
    assert names == {
        "screen.look",
        "screen.focus",
        "pointer.click",
        "pointer.drag",
        "pointer.scroll",
        "keyboard.type",
        "keyboard.hotkey",
        "app.launch",
        "task.stop",
    }
    assert all("." in name for name in names)


def test_observe_returns_text_map_and_optional_screenshot(service: DexKitService) -> None:
    plain = service.call("screen.look", {})
    assert plain["ok"] is True
    result = plain["result"]
    assert result["active_window"]["title"] == "Mock Window"
    assert "button OK" in result["text_map"]
    assert "screenshot" not in result

    with_shot = service.call("screen.look", {"include_screenshot": True})
    screenshot = with_shot["result"]["screenshot"]
    assert screenshot["mime"] == "image/png"
    assert screenshot["data_url"].startswith("data:image/png;base64,")


def test_query_filters_elements_without_touching_the_desktop(service: DexKitService) -> None:
    result = service.call("screen.look", {"query": "save"})["result"]
    assert result["elements"] == []


def test_control_tools_are_deterministic(service: DexKitService) -> None:
    assert service.call("screen.focus", {"window": "Notepad"})["result"] == {"focused": "Notepad"}
    assert service.call("pointer.click", {"x": 3, "y": 4})["result"] == {
        "clicked": [3.0, 4.0],
        "button": "left",
        "clicks": 1,
    }
    assert service.call("keyboard.type", {"text": "abc"})["result"] == {"typed_chars": 3}
    assert service.call("keyboard.hotkey", {"keys": ["Ctrl", "S"]})["result"] == {
        "pressed": ["Ctrl", "S"]
    }
    assert service.call("app.launch", {"target": "notepad.exe"})["result"] == {
        "launched": "notepad.exe",
        "args": [],
    }


def test_cancel_releases_the_task(service: DexKitService) -> None:
    result = service.call("task.stop", {"reason": "user asked"})
    assert result["result"] == {"stopped": True, "reason": "user asked"}
    assert service.adapter.cancelled_reason == "user asked"  # type: ignore[attr-defined]


def test_validation_errors_do_not_reach_the_adapter() -> None:
    adapter = MockAdapter()
    service = DexKitService(adapter)
    with pytest.raises(ToolError) as excinfo:
        service.call("pointer.click", {"x": 1, "y": 2, "cmd": "rm -rf"})
    assert excinfo.value.code == "unknown_argument"
    assert adapter.cancelled_reason is None


def test_adapter_non_object_result_is_wrapped(service: DexKitService) -> None:
    service.adapter.observe = lambda _arguments: []  # type: ignore[method-assign]
    with pytest.raises(ToolError) as excinfo:
        service.call("screen.look", {})
    assert excinfo.value.code == "adapter_bad_response"
    assert excinfo.value.status_code == 502
