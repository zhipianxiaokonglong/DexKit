"""Deterministic adapter used by P0 tests and by ``--adapter mock``.

It never touches the real desktop. Every result is synthetic, bounded and
stable so the HTTP contract and the Dounai integration can be exercised without
installing UACC, torch or any OCR model.
"""

from __future__ import annotations

from typing import Any

# 1x1 transparent PNG. Small enough for tests; the real adapter will return a
# bounded screenshot instead.
_TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


class MockAdapter:
    name = "mock"

    def __init__(self) -> None:
        self.cancelled_reason: str | None = None

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "adapter": self.name,
            "mock": True,
            "desktop_control": False,
        }

    def observe(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = str(arguments.get("query") or "").strip()
        elements = [
            {"ref": "e1", "role": "button", "label": "OK", "bounds": [100, 200, 80, 28]},
            {"ref": "e2", "role": "button", "label": "Cancel", "bounds": [200, 200, 80, 28]},
            {"ref": "e3", "role": "edit", "label": "Search", "bounds": [40, 60, 320, 26]},
        ]
        if query:
            elements = [
                item
                for item in elements
                if query.lower() in f"{item['role']} {item['label']}".lower()
            ]
        result: dict[str, Any] = {
            "active_window": {"title": "Mock Window", "app": "mock"},
            "text_map": "\n".join(
                f"[{item['ref']}] {item['role']} {item['label']}" for item in elements
            ),
            "elements": elements,
            "truncated": False,
        }
        if arguments.get("include_screenshot"):
            result["screenshot"] = {
                "mime": "image/png",
                "data_url": _TINY_PNG,
                "width": 1,
                "height": 1,
            }
        return result

    def act(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "screen.focus":
            return {"focused": arguments["window"]}
        if name == "pointer.click":
            return {
                "clicked": [arguments["x"], arguments["y"]],
                "button": arguments["button"],
                "clicks": arguments["clicks"],
            }
        if name == "pointer.drag":
            return {
                "dragged": {
                    "from": arguments["from"],
                    "to": arguments["to"],
                    "button": arguments["button"],
                }
            }
        if name == "pointer.scroll":
            return {
                "scrolled": {
                    "at": [arguments["x"], arguments["y"]],
                    "dx": arguments.get("delta_x", 0),
                    "dy": arguments["delta_y"],
                }
            }
        if name == "keyboard.type":
            return {"typed_chars": len(arguments["text"])}
        if name == "keyboard.hotkey":
            return {"pressed": arguments["keys"]}
        if name == "app.launch":
            return {"launched": arguments["target"], "args": arguments.get("args", [])}
        if name == "task.stop":
            self.cancelled_reason = arguments.get("reason")
            return {"stopped": True, "reason": self.cancelled_reason}
        # The service validates the allowlist before dispatch; this is a
        # defensive boundary for a future adapter mismatch.
        return {"unsupported": name}

    def cancel(self, reason: str | None = None) -> dict[str, Any]:
        self.cancelled_reason = reason
        return {"stopped": True, "reason": reason}
