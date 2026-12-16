"""Semantic mapping / error / cancel tests for the real desktop adapter (T3)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from dexkit.adapters.mcp_client import McpError, McpImage, McpToolResult
from dexkit.adapters.uacc import UaccAdapter
from dexkit.contract import ToolError


class FakeMcpClient:
    def __init__(self, responses: dict[str, McpToolResult | Exception] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.cancelled = 0
        self.closed = 0

    def ensure_started(self) -> None:
        return None

    def list_tools(self) -> list[str]:
        return [
            "get_screen_info",
            "click",
            "drag",
            "scroll",
            "type_text",
            "hotkey",
            "focus_window",
            "launch_app",
            "open_url",
            "screenshot",
        ]

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout_s: float | None = None,
    ) -> McpToolResult:
        self.calls.append((name, arguments))
        response = self.responses.get(name)
        if isinstance(response, Exception):
            raise response
        if response is not None:
            return response
        if name == "get_screen_info":
            payload = {
                "success": True,
                "screen_width": 1920,
                "screen_height": 1080,
                "active_window": {"title": "记事本", "process_name": "notepad.exe"},
                "interactive_elements": 2,
                "text_map": "1 [text_input] 搜索\n2 [button] 确定",
            }
            return McpToolResult(texts=[json.dumps(payload, ensure_ascii=False)])
        if name == "screenshot":
            return McpToolResult(
                texts=[json.dumps({"success": True, "width": 100, "height": 50})],
                images=[McpImage(data="QUJD", mime_type="image/png")],
            )
        return McpToolResult(
            texts=[json.dumps({"success": True, "title": arguments.get("title", "")})]
        )

    def cancel(self) -> None:
        self.cancelled += 1

    def close(self) -> None:
        self.closed += 1


def test_health_reports_real_desktop_state_without_vendor_name() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    health = adapter.health()
    assert health["ok"] is True
    assert health["adapter"] == "desktop"
    assert health["mock"] is False
    assert health["desktop_control"] is True
    assert "uacc" not in json.dumps(health).lower()


def test_health_reports_degraded_on_mcp_error() -> None:
    class Broken(FakeMcpClient):
        def list_tools(self) -> list[str]:
            raise McpError("unavailable", "no helper")

    health = UaccAdapter(Broken()).health()
    assert health["ok"] is False
    assert health["error"] == "adapter_unavailable"
    assert "uacc" not in json.dumps(health).lower()


def test_screen_look_maps_text_map_and_optional_screenshot() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)

    result = adapter.observe({"query": "搜索", "include_screenshot": False})
    assert client.calls[-1] == (
        "get_screen_info",
        {"include_labels": True, "include_ocr": False},
    )
    assert result["active_window"] == {"title": "记事本", "app": "notepad.exe"}
    assert "搜索" in result["text_map"]
    assert result["elements"] == []
    assert result["truncated"] is False
    assert "screenshot" not in result

    result2 = adapter.observe({"include_screenshot": True})
    shot_call = client.calls[-1]
    assert shot_call == ("screenshot", {"image_format": "PNG"})
    assert result2["screenshot"]["data_url"] == "data:image/png;base64,QUJD"
    assert result2["screenshot"]["width"] == 100


def test_screen_focus_click_drag_scroll_mapping() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)

    focused = adapter.act("screen.focus", {"window": "记事本"})
    assert client.calls[-1] == ("focus_window", {"title": "记事本"})
    assert focused["focused"] == "记事本"

    clicked = adapter.act("pointer.click", {"x": 10.4, "y": 20.6, "button": "right", "clicks": 2})
    assert client.calls[-1] == ("click", {"x": 10, "y": 21, "button": "right", "count": 2})
    assert clicked == {"clicked": [10, 21], "button": "right", "clicks": 2}

    dragged = adapter.act(
        "pointer.drag",
        {"from": {"x": 1, "y": 2}, "to": {"x": 30, "y": 40}, "duration_ms": 700},
    )
    assert client.calls[-1] == (
        "drag",
        {
            "start_x": 1,
            "start_y": 2,
            "end_x": 30,
            "end_y": 40,
            "button": "left",
            "duration_ms": 700,
        },
    )
    assert dragged["dragged"]["from"] == {"x": 1, "y": 2}

    scrolled = adapter.act("pointer.scroll", {"x": 5, "y": 6, "delta_y": -240, "delta_x": 0})
    assert client.calls[-1] == ("scroll", {"x": 5, "y": 6, "direction": "up", "amount": 2})
    assert scrolled["scrolled"]["direction"] == "up"

    adapter.act("pointer.scroll", {"x": 5, "y": 6, "delta_y": 0, "delta_x": 30})
    assert client.calls[-1] == ("scroll", {"x": 5, "y": 6, "direction": "right", "amount": 1})


def test_keyboard_and_app_launch_mapping() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)

    typed = adapter.act("keyboard.type", {"text": "你好abc"})
    assert client.calls[-1] == ("type_text", {"text": "你好abc"})
    assert typed == {"typed_chars": 5}

    pressed = adapter.act("keyboard.hotkey", {"keys": ["Ctrl", "S"]})
    assert client.calls[-1] == ("hotkey", {"keys": ["ctrl", "s"]})
    assert pressed == {"pressed": ["ctrl", "s"]}

    launched = adapter.act("app.launch", {"target": "notepad", "args": ["a.txt"]})
    assert client.calls[-1] == ("launch_app", {"app": "notepad", "arguments": "a.txt"})
    assert launched == {"launched": "notepad", "args": ["a.txt"]}

    opened = adapter.act("app.launch", {"target": "https://example.com"})
    assert client.calls[-1] == ("open_url", {"url": "https://example.com"})
    assert opened["launched"] == "https://example.com"


def test_task_stop_and_cancel_kill_helper_and_report_stopped() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    result = adapter.act("task.stop", {"reason": "user"})
    assert result == {"stopped": True, "reason": "user"}
    assert client.cancelled == 1
    assert adapter.cancel("hotkey") == {"stopped": True, "reason": "hotkey"}
    assert client.cancelled == 2


def test_errors_are_normalized_without_vendor_or_raw_details() -> None:
    client = FakeMcpClient(
        {
            "click": McpError("timeout", "MCP request timed out"),
            "type_text": McpToolResult(
                texts=[json.dumps({"success": False, "error": "secret path C:\\Users\\x"})]
            ),
            "scroll": McpToolResult(texts=["ignored"], is_error=True),
            "focus_window": McpError("unavailable", "helper down"),
        }
    )
    adapter = UaccAdapter(client)

    with pytest.raises(ToolError) as info:
        adapter.act("pointer.click", {"x": 1, "y": 2})
    assert info.value.code == "adapter_timeout"
    assert info.value.status_code == 504
    assert "uacc" not in info.value.message.lower()
    assert "timed out" in info.value.message.lower()

    with pytest.raises(ToolError) as info:
        adapter.act("keyboard.type", {"text": "x"})
    assert info.value.code == "action_failed"
    assert "secret" not in info.value.message

    with pytest.raises(ToolError) as info:
        adapter.act("pointer.scroll", {"x": 1, "y": 2, "delta_y": 1})
    assert info.value.code == "action_failed"

    with pytest.raises(ToolError) as info:
        adapter.act("screen.focus", {"window": "x"})
    assert info.value.code == "adapter_unavailable"
    assert info.value.status_code == 503


def test_user_override_is_mapped_to_cancelled() -> None:
    client = FakeMcpClient(
        {
            "click": McpToolResult(
                texts=[json.dumps({"success": False, "killed": True, "error": "override"})]
            )
        }
    )
    adapter = UaccAdapter(client)
    with pytest.raises(ToolError) as info:
        adapter.act("pointer.click", {"x": 1, "y": 2})
    assert info.value.code == "cancelled"
    assert info.value.status_code == 409


def test_unknown_tool_never_reaches_helper() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    with pytest.raises(ToolError) as info:
        adapter.act("browser_execute_js", {"script": "alert(1)"})
    assert info.value.code == "unknown_tool"
    assert info.value.status_code == 404
    assert client.calls == []


def test_adapter_exposes_only_semantic_names_in_tool_map() -> None:
    from dexkit.adapters.uacc import TOOL_MAP
    from dexkit.contract import TOOLS

    assert set(TOOL_MAP) == {tool.name for tool in TOOLS}
    assert len(TOOL_MAP) == 9


def test_killed_helper_override_is_acknowledged_and_retried_once() -> None:
    class KilledOnce(FakeMcpClient):
        def __init__(self) -> None:
            super().__init__()
            self.killed = True
            self.acknowledged = 0

        def call_tool(
            self, name: str, arguments: dict[str, Any], *, timeout_s: float | None = None
        ) -> McpToolResult:
            self.calls.append((name, arguments))
            if name == "acknowledge_user_override":
                self.acknowledged += 1
                self.killed = False
                return McpToolResult(texts=[json.dumps({"success": True})])
            if name == "type_text" and self.killed:
                return McpToolResult(texts=[json.dumps({"success": False, "killed": True})])
            return McpToolResult(texts=[json.dumps({"success": True, "typed_chars": 3})])

    client = KilledOnce()
    adapter = UaccAdapter(client)
    result = adapter.act("keyboard.type", {"text": "abc"})
    assert result["typed_chars"] == 3
    assert client.acknowledged == 1
    assert [call[0] for call in client.calls] == [
        "type_text",
        "acknowledge_user_override",
        "type_text",
    ]


def test_helper_override_still_killed_twice_surfaces_cancelled() -> None:
    killed = McpToolResult(texts=[json.dumps({"success": False, "killed": True})])
    client = FakeMcpClient({"type_text": killed})
    adapter = UaccAdapter(client)
    with pytest.raises(ToolError) as info:
        adapter.act("keyboard.type", {"text": "abc"})
    assert info.value.code == "cancelled"
    assert info.value.status_code == 409
    assert [call[0] for call in client.calls] == [
        "type_text",
        "acknowledge_user_override",
        "type_text",
    ]


def test_hotkey_maps_enter_to_return_for_wire_and_keeps_contract_name() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    result = adapter.act("keyboard.hotkey", {"keys": ["Ctrl", "Enter"]})
    assert result["pressed"] == ["ctrl", "enter"]
    assert client.calls[-1] == ("hotkey", {"keys": ["ctrl", "return"]})


def test_sparse_chromium_scan_uses_windows_uia_fallback(monkeypatch) -> None:
    import dexkit.adapters.uacc as uacc_module

    class BrowserClient(FakeMcpClient):
        def call_tool(self, name, arguments, *, timeout_s=None):  # type: ignore[override]
            if name == "get_screen_info":
                title = "Dounai DexKit - 搜索 - Google Chrome"
                payload = {
                    "success": True,
                    "screen_width": 2560,
                    "screen_height": 1440,
                    "active_window": {"title": title},
                    "total_elements": 2,
                    "interactive_elements": 1,
                    "text_map": f'Screen: 2560x1440 | Window: "{title}"\n'
                    "─── Visible Text ───\n  [e1] title at (10, 10)",
                }
                return McpToolResult(texts=[json.dumps(payload, ensure_ascii=False)])
            return super().call_tool(name, arguments, timeout_s=timeout_s)

    snapshot = {
        "active_window": {"title": "Dounai DexKit - 搜索 - Google Chrome", "app": ""},
        "text_map": 'Screen: 2560x1440 | Window: "Dounai DexKit - 搜索 - Google Chrome"\n'
        "─── Interactive Elements ───\n"
        '  [u1] button        "搜索" at (100, 200) clickable\n'
        "─── Visible Text ───\n"
        '  [u2] "第一条结果标题" at (300, 400)',
        "elements": [{"ref": "u1", "role": "button", "label": "搜索", "x": 100, "y": 200}],
        "interactive_count": 1,
        "truncated": False,
    }
    monkeypatch.setattr(uacc_module, "windows_uia_snapshot", lambda: snapshot)
    result = UaccAdapter(BrowserClient()).observe({})
    assert "第一条结果标题" in result["text_map"]
    assert result["elements"][0]["label"] == "搜索"
    assert result["interactive_elements"] == 1


def test_rich_chromium_scan_does_not_need_fallback(monkeypatch) -> None:
    import dexkit.adapters.uacc as uacc_module

    class RichClient(FakeMcpClient):
        def call_tool(self, name, arguments, *, timeout_s=None):  # type: ignore[override]
            if name == "get_screen_info":
                lines = [
                    'Screen: 1x1 | Window: "Search - Google Chrome"',
                    *[
                        f'  [e{i}] button "结果{i}" at (10, {20 + i}) clickable'
                        for i in range(1, 8)
                    ],
                ]
                payload = {
                    "success": True,
                    "active_window": {"title": "Search - Google Chrome"},
                    "total_elements": 42,
                    "interactive_elements": 9,
                    "text_map": "\n".join(lines),
                }
                return McpToolResult(texts=[json.dumps(payload, ensure_ascii=False)])
            return super().call_tool(name, arguments, timeout_s=timeout_s)

    def fail_snapshot() -> dict[str, Any]:
        raise AssertionError("fallback should not be used for rich scans")

    monkeypatch.setattr(uacc_module, "windows_uia_snapshot", fail_snapshot)
    result = UaccAdapter(RichClient()).observe({})
    assert "button" in result["text_map"]
    assert result["elements"] == []


def test_screen_focus_maps_desktop_alias_to_program_manager() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    adapter.act("screen.focus", {"window": "桌面"})
    assert client.calls[-1] == ("focus_window", {"title": "Program Manager"})
    adapter.act("screen.focus", {"window": "Notepad"})
    assert client.calls[-1] == ("focus_window", {"title": "Notepad"})


def test_helper_start_race_is_retried_once_before_action() -> None:
    class FlakyStartClient(FakeMcpClient):
        def __init__(self) -> None:
            super().__init__()
            self.start_calls = 0

        def ensure_started(self) -> None:
            self.start_calls += 1
            if self.start_calls == 1:
                raise McpError("unavailable", "helper was being torn down")

    client = FlakyStartClient()
    adapter = UaccAdapter(client)
    result = adapter.act("keyboard.type", {"text": "abc"})
    assert result["typed_chars"] == 3
    assert client.start_calls == 2
    assert client.calls[-1] == ("type_text", {"text": "abc"})


def test_app_launch_normalizes_friendly_app_names() -> None:
    client = FakeMcpClient()
    adapter = UaccAdapter(client)
    result = adapter.act("app.launch", {"target": "Google Chrome"})
    assert result["launched"] == "Google Chrome"
    assert client.calls[-1] == ("launch_app", {"app": "chrome"})

    adapter.act("app.launch", {"target": "记事本"})
    assert client.calls[-1] == ("launch_app", {"app": "notepad"})

    adapter.act("app.launch", {"target": "example.exe", "args": ["--flag"]})
    assert client.calls[-1] == ("launch_app", {"app": "example.exe", "arguments": "--flag"})


def test_default_command_bootstraps_missing_helper_cache_invalidator() -> None:
    """Pinned uacc 1.1.0 MCP server calls invalidate_tree_cache without importing it."""
    import sys

    from dexkit.adapters.uacc import _HELPER_BOOTSTRAP, default_command

    command = default_command()
    assert command[0] == sys.executable
    assert command[1] == "-c"
    assert command[2] == _HELPER_BOOTSTRAP
    assert "import uacc_mcp.server as _s" in _HELPER_BOOTSTRAP
    assert "from uacc.core.accessibility import invalidate_tree_cache as _i" in _HELPER_BOOTSTRAP
    assert "_s.invalidate_tree_cache = _i" in _HELPER_BOOTSTRAP
    assert command[-4:] == ["--transport", "stdio", "--safe-mode", "true"]
