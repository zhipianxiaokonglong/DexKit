"""Semantic computer-use contract.

This module is the single source of truth for the tools DexKit exposes to
Dounai. It deliberately contains no vendor names: UACC (or any future adapter)
is an implementation detail below the adapter interface.

The contract is small and allowlisted on purpose. A raw desktop-automation
toolbox has dozens of high-risk operations; none of them are reachable from this
API unless they are added here and documented in ``docs/api.md``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

CONTRACT_VERSION = "1.0"
SERVICE_VERSION = "0.1.0"

Risk = Literal["read", "control", "destructive"]

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_MAX_ARGUMENT_BYTES = 64 * 1024
_MAX_SCREENSHOT_BYTES = 6 * 1024 * 1024


class ToolError(Exception):
    """A safe, structured error that may cross the HTTP boundary."""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def as_payload(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    risk: Risk = "control"
    requires_approval: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "risk": self.risk,
            "requires_approval": self.requires_approval,
        }


def _object(properties: dict[str, Any], *, required: tuple[str, ...] = ()) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
    }
    if required:
        schema["required"] = list(required)
    return schema


_POINT = _object(
    {
        "x": {"type": "number", "minimum": -100_000, "maximum": 100_000},
        "y": {"type": "number", "minimum": -100_000, "maximum": 100_000},
    },
    required=("x", "y"),
)

_SCREENSHOT_PROPERTY = {
    "type": "boolean",
    "default": False,
    "description": "Include a bounded PNG screenshot as a data URI.",
}

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="screen.look",
        description=(
            "Read the active window as a text map of interactive elements. "
            "Optionally include a screenshot. This is the only observation tool."
        ),
        input_schema=_object(
            {
                "query": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "Optional filter for element labels.",
                },
                "include_screenshot": _SCREENSHOT_PROPERTY,
            }
        ),
        risk="read",
    ),
    ToolSpec(
        name="screen.focus",
        description="Focus an already-open window by title or application name.",
        input_schema=_object(
            {
                "window": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 200,
                }
            },
            required=("window",),
        ),
        risk="control",
    ),
    ToolSpec(
        name="pointer.click",
        description="Click at absolute screen coordinates.",
        input_schema=_object(
            {
                "x": {"type": "number", "minimum": -100_000, "maximum": 100_000},
                "y": {"type": "number", "minimum": -100_000, "maximum": 100_000},
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "default": "left",
                },
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
            },
            required=("x", "y"),
        ),
        risk="control",
    ),
    ToolSpec(
        name="pointer.drag",
        description="Drag from one screen point to another.",
        input_schema=_object(
            {
                "from": _POINT,
                "to": _POINT,
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "default": "left",
                },
                "duration_ms": {"type": "integer", "minimum": 100, "maximum": 5_000},
            },
            required=("from", "to"),
        ),
        risk="control",
    ),
    ToolSpec(
        name="pointer.scroll",
        description="Scroll the window under a screen point.",
        input_schema=_object(
            {
                "x": {"type": "number", "minimum": -100_000, "maximum": 100_000},
                "y": {"type": "number", "minimum": -100_000, "maximum": 100_000},
                "delta_y": {"type": "integer", "minimum": -10_000, "maximum": 10_000},
                "delta_x": {"type": "integer", "minimum": -10_000, "maximum": 10_000},
            },
            required=("x", "y", "delta_y"),
        ),
        risk="control",
    ),
    ToolSpec(
        name="keyboard.type",
        description="Type literal text into the focused control.",
        input_schema=_object(
            {
                "text": {"type": "string", "minLength": 1, "maxLength": 4_000},
                "interval_ms": {"type": "integer", "minimum": 0, "maximum": 500},
            },
            required=("text",),
        ),
        risk="control",
    ),
    ToolSpec(
        name="keyboard.hotkey",
        description="Press a key combination such as Ctrl+S.",
        input_schema=_object(
            {
                "keys": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "items": {"type": "string", "minLength": 1, "maxLength": 32},
                }
            },
            required=("keys",),
        ),
        risk="control",
    ),
    ToolSpec(
        name="app.launch",
        description="Launch an installed application or open an http(s) URL.",
        input_schema=_object(
            {
                "target": {"type": "string", "minLength": 1, "maxLength": 500},
                "args": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "maxLength": 256},
                },
            },
            required=("target",),
        ),
        risk="control",
        requires_approval=True,
    ),
    ToolSpec(
        name="task.stop",
        description="Stop the current computer-use task and release held input.",
        input_schema=_object(
            {"reason": {"type": "string", "maxLength": 200}},
        ),
        risk="control",
    ),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {tool.name: tool for tool in TOOLS}


def tool_list() -> list[dict[str, Any]]:
    return [tool.public() for tool in TOOLS]


def _reject_unknown(arguments: dict[str, Any], schema: dict[str, Any]) -> None:
    allowed = set(schema.get("properties", {}))
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise ToolError(
            "unknown_argument",
            f"Unknown argument(s): {', '.join(unknown[:8])}",
            status_code=422,
        )


def _as_number(value: Any, name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolError("invalid_argument", f"{name} must be a number.", status_code=422)
    number = float(value)
    if not minimum <= number <= maximum:
        raise ToolError(
            "invalid_argument",
            f"{name} must be between {minimum:g} and {maximum:g}.",
            status_code=422,
        )
    return number


def _as_int(value: Any, name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError("invalid_argument", f"{name} must be an integer.", status_code=422)
    if not minimum <= value <= maximum:
        raise ToolError(
            "invalid_argument",
            f"{name} must be between {minimum} and {maximum}.",
            status_code=422,
        )
    return value


def _as_text(value: Any, name: str, *, minimum: int, maximum: int) -> str:
    if not isinstance(value, str):
        raise ToolError("invalid_argument", f"{name} must be a string.", status_code=422)
    text = value.strip()
    if not minimum <= len(text) <= maximum:
        raise ToolError(
            "invalid_argument",
            f"{name} length must be between {minimum} and {maximum}.",
            status_code=422,
        )
    return text


def _as_point(value: Any, name: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ToolError("invalid_argument", f"{name} must be an object.", status_code=422)
    unknown = sorted(set(value) - {"x", "y"})
    if unknown:
        raise ToolError(
            "unknown_argument", f"Unknown {name} field(s): {', '.join(unknown)}", status_code=422
        )
    return {
        "x": _as_number(value.get("x"), f"{name}.x", minimum=-100_000, maximum=100_000),
        "y": _as_number(value.get("y"), f"{name}.y", minimum=-100_000, maximum=100_000),
    }


def validate_arguments(name: str, arguments: Any) -> dict[str, Any]:
    """Validate and normalize a tool call.

    The schema in :data:`TOOLS` is documentation; this function is the
    executable gate. It rejects unknown keys so a future adapter cannot be
    influenced by fields the caller did not intend to send.
    """
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        raise ToolError("unknown_tool", f"Unknown tool: {name}", status_code=404)
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError("invalid_arguments", "arguments must be an object.", status_code=422)
    _reject_unknown(arguments, tool.input_schema)
    try:
        encoded = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ToolError(
            "invalid_arguments", "arguments must be JSON serializable.", status_code=422
        ) from exc
    if len(encoded.encode("utf-8")) > _MAX_ARGUMENT_BYTES:
        raise ToolError("arguments_too_large", "arguments exceed the size limit.", status_code=413)

    if name == "screen.look":
        query = arguments.get("query")
        if query is not None:
            query = _as_text(query, "query", minimum=0, maximum=200)
        include = arguments.get("include_screenshot", False)
        if not isinstance(include, bool):
            raise ToolError(
                "invalid_argument", "include_screenshot must be a boolean.", status_code=422
            )
        return {
            **({"query": query} if query else {}),
            "include_screenshot": include,
        }

    if name == "screen.focus":
        return {"window": _as_text(arguments.get("window"), "window", minimum=1, maximum=200)}

    if name == "pointer.click":
        button = arguments.get("button", "left")
        if button not in {"left", "right", "middle"}:
            raise ToolError("invalid_argument", "button is invalid.", status_code=422)
        return {
            "x": _as_number(arguments.get("x"), "x", minimum=-100_000, maximum=100_000),
            "y": _as_number(arguments.get("y"), "y", minimum=-100_000, maximum=100_000),
            "button": button,
            "clicks": _as_int(arguments.get("clicks", 1), "clicks", minimum=1, maximum=3),
        }

    if name == "pointer.drag":
        button = arguments.get("button", "left")
        if button not in {"left", "right", "middle"}:
            raise ToolError("invalid_argument", "button is invalid.", status_code=422)
        result: dict[str, Any] = {
            "from": _as_point(arguments.get("from"), "from"),
            "to": _as_point(arguments.get("to"), "to"),
            "button": button,
        }
        if "duration_ms" in arguments:
            result["duration_ms"] = _as_int(
                arguments["duration_ms"], "duration_ms", minimum=100, maximum=5_000
            )
        return result

    if name == "pointer.scroll":
        result = {
            "x": _as_number(arguments.get("x"), "x", minimum=-100_000, maximum=100_000),
            "y": _as_number(arguments.get("y"), "y", minimum=-100_000, maximum=100_000),
            "delta_y": _as_int(
                arguments.get("delta_y"), "delta_y", minimum=-10_000, maximum=10_000
            ),
        }
        if "delta_x" in arguments:
            result["delta_x"] = _as_int(
                arguments["delta_x"], "delta_x", minimum=-10_000, maximum=10_000
            )
        return result

    if name == "keyboard.type":
        result = {"text": _as_text(arguments.get("text"), "text", minimum=1, maximum=4_000)}
        if "interval_ms" in arguments:
            result["interval_ms"] = _as_int(
                arguments["interval_ms"], "interval_ms", minimum=0, maximum=500
            )
        return result

    if name == "keyboard.hotkey":
        keys = arguments.get("keys")
        if not isinstance(keys, list) or not 1 <= len(keys) <= 6:
            raise ToolError("invalid_argument", "keys must contain 1 to 6 items.", status_code=422)
        normalized: list[str] = []
        for index, key in enumerate(keys):
            normalized.append(_as_text(key, f"keys[{index}]", minimum=1, maximum=32))
        return {"keys": normalized}

    if name == "app.launch":
        target = _as_text(arguments.get("target"), "target", minimum=1, maximum=500)
        args = arguments.get("args")
        normalized_args: list[str] = []
        if args is not None:
            if not isinstance(args, list) or len(args) > 16:
                raise ToolError(
                    "invalid_argument", "args must be an array of up to 16 items.", status_code=422
                )
            normalized_args = [
                _as_text(item, f"args[{index}]", minimum=0, maximum=256)
                for index, item in enumerate(args)
            ]
        return {"target": target, "args": normalized_args}

    if name == "task.stop":
        reason = arguments.get("reason")
        if reason is not None:
            reason = _as_text(reason, "reason", minimum=0, maximum=200)
        return {"reason": reason} if reason else {}

    # Unreachable while the allowlist above stays in sync.
    raise ToolError("unsupported_tool", f"Tool is not implemented: {name}", status_code=501)


def envelope_ok(tool: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "tool": tool,
        "contract_version": CONTRACT_VERSION,
        "result": result,
    }


def envelope_error(tool: str | None, error: ToolError) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool,
        "contract_version": CONTRACT_VERSION,
        "error": error.as_payload(),
    }
