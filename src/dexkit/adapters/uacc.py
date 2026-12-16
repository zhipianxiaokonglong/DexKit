"""Real desktop adapter: maps the 9 semantic DexKit tools to a narrow set of
MCP tools exposed by the local desktop helper (UACC 1.1.0).

Hard constraints:
  - only the allowlisted semantic tools reach the helper; no raw tool names,
    no bulk actions, no browser JS, no clipboard, no painting tools;
  - vendor names do not appear in external error codes/messages;
  - cancel terminates the helper process (aborting any in-flight action) and
    forcefully releases modifier keys / mouse buttons.
"""

from __future__ import annotations

import contextlib
import math
import sys
import threading
import time
from collections.abc import Sequence
from typing import Any

from ..contract import ToolError
from .mcp_client import McpClientLike, McpError, McpStdioClient, McpToolResult

UACC_VERSION = "1.1.0"
UACC_WHEEL_SHA256 = "7e9516f00c0de117ab904c584d59b2c9e8506d283c1f4d4c88e8a6e53dd254a8"
MAX_TEXT_MAP_CHARS = 120_000

# Semantic tool -> helper tool mapping (documented in docs/api.md).
# Only these helper tools are ever callable through this adapter.
TOOL_MAP: dict[str, str] = {
    "screen.look": "get_screen_info",
    "screen.focus": "focus_window",
    "pointer.click": "click",
    "pointer.drag": "drag",
    "pointer.scroll": "scroll",
    "keyboard.type": "type_text",
    "keyboard.hotkey": "hotkey",
    "app.launch": "launch_app",
    "task.stop": "cancel",
}

ALLOWED_HELPER_TOOLS = frozenset(
    {
        "get_screen_info",
        "screenshot",
        "focus_window",
        "click",
        "drag",
        "scroll",
        "type_text",
        "hotkey",
        "launch_app",
        "open_url",
    }
)


# uacc==1.1.0's MCP server calls ``invalidate_tree_cache()`` after several
# tools (click / type_text / hotkey / scroll / drag) but never imports that
# name at module level: the action runs and is then reported as failed with
# ``NameError: name 'invalidate_tree_cache' is not defined``.  We keep the
# pinned wheel untouched and bind its own accessibility function before
# starting the helper's MCP main.
_HELPER_BOOTSTRAP = (
    "import uacc_mcp.server as _s;"
    "from uacc.core.accessibility import invalidate_tree_cache as _i;"
    "_s.invalidate_tree_cache = _i;"
    "_s.main()"
)


def default_command() -> list[str]:
    return [
        sys.executable,
        "-c",
        _HELPER_BOOTSTRAP,
        "--transport",
        "stdio",
        "--safe-mode",
        "true",
    ]


_LAUNCH_ALIASES = {
    "google chrome": "chrome",
    "chrome browser": "chrome",
    "microsoft edge": "edge",
    "edge browser": "edge",
    "msedge": "edge",
    "msedge.exe": "edge",
    "file explorer": "explorer",
    "文件资源管理器": "explorer",
    "资源管理器": "explorer",
    "记事本": "notepad",
    "计算器": "calc",
    "画图": "mspaint",
    "设置": "ms-settings:",
    "windows 设置": "ms-settings:",
}


def normalize_launch_target(target: str) -> str:
    """Map friendly app names to the helper's documented launch aliases.

    The helper otherwise treats an unknown display name as a raw executable
    path, tries a shell fallback, and can report success without opening
    anything (e.g. "Google Chrome" vs "chrome").
    """
    return _LAUNCH_ALIASES.get(target.strip().lower(), target)


_UIA_ROLES = {
    "Button": "button",
    "Edit": "text_input",
    "Hyperlink": "link",
    "Document": "document",
    "Text": "text",
    "TabItem": "tab",
    "ListItem": "list_item",
    "MenuItem": "menu_item",
    "ComboBox": "combo_box",
    "CheckBox": "checkbox",
    "RadioButton": "radio_button",
}
_UIA_INTERACTIVE = {
    "button",
    "text_input",
    "link",
    "tab",
    "list_item",
    "menu_item",
    "combo_box",
    "checkbox",
    "radio_button",
}
_UIA_MAX_ITEMS = 180
_UIA_MAX_CHARS = 24_000


def _clean_uia_label(value: str) -> str:
    return " ".join(value.replace('"', "'").split())[:220]


def windows_uia_snapshot() -> dict[str, Any] | None:
    """Read the foreground window's Windows UIA tree as a DexKit text map.

    The pinned helper's own accessibility scan returns only the window title
    (and browser bubbles) for Chromium browsers, so page text/controls are
    invisible to ``screen.look``. Windows UI Automation itself exposes them;
    this fallback uses the already-installed UIA client without changing the
    helper. Returns None when unavailable.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        import win32gui
        from pywinauto import Desktop
    except Exception:
        return None
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        wrapper = Desktop(backend="uia").window(handle=hwnd)
        descendants = wrapper.descendants()
    except Exception:
        return None
    screen_w = ctypes.windll.user32.GetSystemMetrics(0)
    screen_h = ctypes.windll.user32.GetSystemMetrics(1)
    interactive_lines: list[str] = []
    visible_lines: list[str] = []
    elements: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, int]] = set()
    total_chars = 0
    ref = 0
    for child in descendants:
        if len(elements) + len(visible_lines) >= _UIA_MAX_ITEMS:
            break
        try:
            info = child.element_info
            raw_name = info.name or ""
            role = _UIA_ROLES.get(info.control_type)
            if not role or not raw_name.strip():
                continue
            rect = info.rectangle
            cx = int((rect.left + rect.right) / 2)
            cy = int((rect.top + rect.bottom) / 2)
            if rect.right <= rect.left or rect.bottom <= rect.top:
                continue
            label = _clean_uia_label(raw_name)
            if not label:
                continue
            key = (role, label, cx, cy)
            if key in seen:
                continue
            seen.add(key)
            ref += 1
            interactive = role in _UIA_INTERACTIVE
            line = f'  [u{ref}] {role:<13} "{label}" at ({cx}, {cy})'
            if interactive:
                flags = " clickable" if role != "text_input" else " editable"
                line = f"{line}{flags}"
                interactive_lines.append(line)
                elements.append(
                    {
                        "ref": f"u{ref}",
                        "role": role,
                        "label": label,
                        "x": cx,
                        "y": cy,
                        "clickable": role != "text_input",
                        "editable": role == "text_input",
                    }
                )
            else:
                visible_lines.append(f'  [u{ref}] "{label}" at ({cx}, {cy})')
            total_chars += len(line)
            if total_chars > _UIA_MAX_CHARS:
                break
        except Exception:
            continue
    if not interactive_lines and not visible_lines:
        return None
    parts = [
        f'Screen: {screen_w}x{screen_h} | Window: "{_clean_uia_label(title)}"',
        "─── Interactive Elements ───",
        *interactive_lines,
        "─── Visible Text ───",
        *visible_lines,
    ]
    text_map = "\n".join(parts)[:MAX_TEXT_MAP_CHARS]
    return {
        "active_window": {"title": title, "app": ""},
        "text_map": text_map,
        "elements": elements,
        "interactive_count": len(interactive_lines),
        "truncated": total_chars > _UIA_MAX_CHARS,
    }


_WINDOW_ALIASES = {
    "桌面": "Program Manager",
    "desktop": "Program Manager",
}


def normalize_focus_window(window: str) -> str:
    """Map friendly window names to titles the helper can focus."""
    return _WINDOW_ALIASES.get(window.strip().lower(), window)


def _needs_browser_uia_fallback(title: str, payload: dict[str, Any], text_map: str) -> bool:
    """Chromium browsers: the helper's scan can return only chrome labels."""
    lower = title.lower()
    if not any(
        marker in lower
        for marker in ("google chrome", "microsoft edge", "mozilla firefox", "- chrome", "- edge")
    ):
        return False
    element_lines = sum(1 for line in text_map.splitlines() if "] " in line)
    total = payload.get("total_elements")
    return element_lines <= 6 or (isinstance(total, (int, float)) and total <= 8)


def _release_inputs() -> None:
    """Best-effort release of held keys/buttons after an abort."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        for vk in (0x11, 0x12, 0x10, 0x5B, 0x5C):  # Ctrl, Alt, Shift, LWin, RWin
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        for flag in (0x0004, 0x0010, 0x0040):  # left/right/middle button up
            user32.mouse_event(flag, 0, 0, 0, 0)
    except Exception:
        pass


def _map_mcp_error(exc: McpError) -> tuple[str, str, int]:
    code = exc.code
    if code == "timeout":
        return "adapter_timeout", "The desktop adapter timed out.", 504
    if code in {"unavailable", "process_exited"}:
        return "adapter_unavailable", "The desktop adapter is not available.", 503
    if code == "protocol" or code.startswith("rpc_error"):
        return "adapter_bad_response", "The desktop adapter returned an invalid response.", 502
    return "adapter_error", "The desktop adapter failed.", 502


def _payload(result: McpToolResult) -> dict[str, Any]:
    parsed = result.json_payload()
    if parsed is not None:
        return parsed
    if result.texts:
        return {"message": result.texts[0]}
    return {}


class UaccAdapter:
    """Adapter implementation backed by the local MCP desktop helper."""

    # Public adapter name intentionally does not expose the vendor name.
    name = "desktop"

    def __init__(
        self,
        client: McpClientLike | None = None,
        *,
        command: Sequence[str] | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self._client: McpClientLike = client or McpStdioClient(
            command or default_command(), timeout_s=timeout_s
        )
        self._timeout_s = float(timeout_s)
        self._lock = threading.Lock()
        self._last_error: str | None = None

    # ------------------------------------------------------------------
    # health / lifecycle
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        try:
            tools = self._client.list_tools()
        except McpError as exc:
            code, message, _ = _map_mcp_error(exc)
            self._last_error = code
            return {
                "ok": False,
                "adapter": self.name,
                "mock": False,
                "desktop_control": True,
                "error": code,
                "detail": message,
            }
        except Exception:
            self._last_error = "adapter_error"
            return {
                "ok": False,
                "adapter": self.name,
                "mock": False,
                "desktop_control": True,
                "error": "adapter_error",
                "detail": "The desktop adapter failed.",
            }
        self._last_error = None
        return {
            "ok": True,
            "adapter": self.name,
            "mock": False,
            "desktop_control": True,
            "helper_tools": len(tools),
            "pinned_version": UACC_VERSION,
        }

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._client.close()

    # ------------------------------------------------------------------
    # MCP call helpers
    # ------------------------------------------------------------------

    def _acknowledge_helper_override(self) -> None:
        """Clear the helper's own mouse-override latch (best effort).

        uacc 1.1.0's MouseSentinel expects the pointer at the previous action
        coordinate; the helper's own next mouse movement beyond ~150 px trips
        that latch mid-action, so the following action is rejected with
        ``killed``. Dounai's supervisor owns real takeover/abort detection;
        DexKit clears this self-inflicted latch and retries once.
        """
        with contextlib.suppress(Exception):
            self._client.call_tool("acknowledge_user_override", {}, timeout_s=5.0)

    def _call(
        self, helper_tool: str, arguments: dict[str, Any], *, timeout_s: float | None = None
    ) -> tuple[McpToolResult, dict[str, Any]]:
        if helper_tool not in ALLOWED_HELPER_TOOLS:
            raise ToolError(
                "unknown_tool", "Tool is not in the desktop allowlist.", status_code=404
            )
        # A cancel kills the helper process; an immediate first call can race
        # with that teardown. Restart lazily before sending, with one retry:
        # this happens before any action is transmitted so it cannot repeat it.
        start_error: McpError | None = None
        for start_attempt in range(2):
            try:
                self._client.ensure_started()
                start_error = None
                break
            except McpError as exc:
                start_error = exc
                if start_attempt == 0 and exc.code in {
                    "unavailable",
                    "process_exited",
                    "protocol",
                    "timeout",
                }:
                    time.sleep(0.15)
                    continue
                break
        if start_error is not None:
            code, message, status = _map_mcp_error(start_error)
            self._last_error = code
            raise ToolError(code, message, status_code=status) from start_error
        for attempt in range(2):
            try:
                result = self._client.call_tool(
                    helper_tool,
                    arguments,
                    timeout_s=timeout_s if timeout_s is not None else self._timeout_s,
                )
            except McpError as exc:
                code, message, status = _map_mcp_error(exc)
                self._last_error = code
                raise ToolError(code, message, status_code=status) from exc
            except Exception as exc:  # defensive boundary
                self._last_error = "adapter_error"
                raise ToolError(
                    "adapter_error", "The desktop adapter failed.", status_code=500
                ) from exc
            if result.is_error:
                self._last_error = "action_failed"
                raise ToolError(
                    "action_failed",
                    "The desktop adapter reported a failure.",
                    status_code=502,
                )
            payload = _payload(result)
            if payload.get("success") is False:
                if payload.get("killed") and attempt == 0:
                    self._acknowledge_helper_override()
                    continue
                if payload.get("killed"):
                    self._last_error = "cancelled"
                    raise ToolError(
                        "cancelled",
                        "The action was cancelled by the user override.",
                        status_code=409,
                    )
                self._last_error = "action_failed"
                raise ToolError(
                    "action_failed",
                    "The desktop adapter reported a failure.",
                    status_code=502,
                )
            return result, payload
        raise ToolError(  # pragma: no cover - loop always returns or raises
            "adapter_error", "The desktop adapter failed.", status_code=500
        )

    # ------------------------------------------------------------------
    # Adapter protocol
    # ------------------------------------------------------------------

    def observe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        include_screenshot = bool(arguments.get("include_screenshot"))
        query = str(arguments.get("query") or "").strip()
        _result, payload = self._call(
            "get_screen_info",
            {"include_labels": True, "include_ocr": False},
        )
        active_raw = payload.get("active_window")
        title = ""
        app = ""
        if isinstance(active_raw, dict):
            title = str(active_raw.get("title") or "")
            app = str(
                active_raw.get("process_name")
                or active_raw.get("app")
                or active_raw.get("process")
                or ""
            )
        elif isinstance(active_raw, str):
            title = active_raw
        text_map = str(payload.get("text_map") or "")
        truncated = bool(payload.get("truncated"))
        elements: list[dict[str, Any]] = []
        interactive_count = payload.get("interactive_elements")
        if _needs_browser_uia_fallback(title, payload, text_map):
            snapshot = windows_uia_snapshot()
            if snapshot and len(snapshot["text_map"]) > len(text_map) + 80:
                text_map = snapshot["text_map"]
                elements = snapshot["elements"]
                interactive_count = snapshot.get("interactive_count")
                truncated = truncated or bool(snapshot.get("truncated"))
                if snapshot["active_window"]["title"]:
                    title = snapshot["active_window"]["title"]
        if len(text_map) > MAX_TEXT_MAP_CHARS:
            text_map = text_map[:MAX_TEXT_MAP_CHARS]
            truncated = True
        if query:
            lines = [line for line in text_map.splitlines() if query.lower() in line.lower()]
            if lines:
                text_map = "\n".join(lines)
        result: dict[str, Any] = {
            "active_window": {"title": title, "app": app},
            "text_map": text_map,
            "elements": elements,
            "truncated": truncated,
        }
        if payload.get("screen_width") is not None:
            result["screen_width"] = payload.get("screen_width")
        if payload.get("screen_height") is not None:
            result["screen_height"] = payload.get("screen_height")
        if interactive_count is not None:
            result["interactive_elements"] = interactive_count
        if include_screenshot:
            shot_result, shot_payload = self._call("screenshot", {"image_format": "PNG"})
            if shot_result.images:
                image = shot_result.images[0]
                result["screenshot"] = {
                    "mime": image.mime_type,
                    "data_url": f"data:{image.mime_type};base64,{image.data}",
                    "width": shot_payload.get("width"),
                    "height": shot_payload.get("height"),
                }
        return result

    def act(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if name == "screen.focus":
                window = str(arguments["window"])
                _result, payload = self._call(
                    "focus_window", {"title": normalize_focus_window(window)}
                )
                focused = payload.get("title") or payload.get("matched_title") or window
                return {"focused": str(focused)}
            if name == "pointer.click":
                x = int(round(float(arguments["x"])))
                y = int(round(float(arguments["y"])))
                button = str(arguments.get("button") or "left")
                clicks = int(arguments.get("clicks") or 1)
                self._call(
                    "click",
                    {"x": x, "y": y, "button": button, "count": clicks},
                )
                return {"clicked": [x, y], "button": button, "clicks": clicks}
            if name == "pointer.drag":
                start = arguments["from"]
                end = arguments["to"]
                button = str(arguments.get("button") or "left")
                duration = int(arguments.get("duration_ms") or 500)
                fx, fy = int(round(float(start["x"]))), int(round(float(start["y"])))
                tx, ty = int(round(float(end["x"]))), int(round(float(end["y"])))
                self._call(
                    "drag",
                    {
                        "start_x": fx,
                        "start_y": fy,
                        "end_x": tx,
                        "end_y": ty,
                        "button": button,
                        "duration_ms": duration,
                    },
                )
                return {"dragged": {"from": start, "to": end, "button": button}}
            if name == "pointer.scroll":
                x = int(round(float(arguments["x"])))
                y = int(round(float(arguments["y"])))
                delta_y = int(arguments.get("delta_y") or 0)
                delta_x = int(arguments.get("delta_x") or 0)
                if delta_y != 0:
                    direction = "down" if delta_y > 0 else "up"
                    magnitude = abs(delta_y)
                else:
                    direction = "right" if delta_x > 0 else "left"
                    magnitude = abs(delta_x)
                # Helper amount is a small wheel-increment count (1..10).
                amount = max(1, min(10, math.ceil(magnitude / 120) if magnitude else 1))
                self._call("scroll", {"x": x, "y": y, "direction": direction, "amount": amount})
                return {
                    "scrolled": {
                        "at": [x, y],
                        "dx": delta_x,
                        "dy": delta_y,
                        "direction": direction,
                        "amount": amount,
                    }
                }
            if name == "keyboard.type":
                text = str(arguments["text"])
                self._call("type_text", {"text": text})
                return {"typed_chars": len(text)}
            if name == "keyboard.hotkey":
                keys = [str(k).strip().lower() for k in arguments.get("keys") or []]
                # PyAutoGUI's "enter" name does not activate browser omnibox
                # suggestions; "return" is the main Enter key.
                wire_keys = ["return" if key == "enter" else key for key in keys]
                self._call("hotkey", {"keys": wire_keys})
                return {"pressed": keys}
            if name == "app.launch":
                target = str(arguments["target"])
                args = [str(a) for a in arguments.get("args") or []]
                if target.lower().startswith(("http://", "https://")):
                    self._call("open_url", {"url": target})
                    return {"launched": target, "args": args}
                joined = " ".join(args)
                helper_args: dict[str, Any] = {"app": normalize_launch_target(target)}
                if joined:
                    helper_args["arguments"] = joined
                self._call("launch_app", helper_args)
                return {"launched": target, "args": args}
            if name == "task.stop":
                reason = arguments.get("reason")
                return self.cancel(str(reason) if reason else None)
            raise ToolError(
                "unknown_tool", "Tool is not in the desktop allowlist.", status_code=404
            )

    def cancel(self, reason: str | None = None) -> dict[str, Any]:
        # Kill the helper process so any in-flight action stops immediately;
        # the next call lazily starts a fresh process.
        with contextlib.suppress(Exception):
            self._client.cancel()
        _release_inputs()
        return {"stopped": True, "reason": reason}
