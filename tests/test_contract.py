"""Contract-level tests: the allowlist, schemas and executable validation."""

from __future__ import annotations

import json

import pytest

from dexkit.contract import (
    CONTRACT_VERSION,
    TOOLS,
    TOOLS_BY_NAME,
    ToolError,
    envelope_error,
    envelope_ok,
    tool_list,
    validate_arguments,
)


def test_tool_names_are_unique_and_well_formed() -> None:
    names = [tool.name for tool in TOOLS]
    assert len(names) == len(set(names))
    for name in names:
        assert name.count(".") == 1
        assert name == name.lower()


def test_tool_list_is_json_serializable_and_has_required_metadata() -> None:
    payload = tool_list()
    assert len(payload) == len(TOOLS)
    encoded = json.dumps(payload, ensure_ascii=False)
    assert "uacc" not in encoded.lower()
    for entry in payload:
        assert set(entry) == {
            "name",
            "description",
            "input_schema",
            "risk",
            "requires_approval",
        }
        schema = entry["input_schema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert entry["risk"] in {"read", "control", "destructive"}


def test_only_app_launch_requires_approval_in_p0() -> None:
    approving = {tool.name for tool in TOOLS if tool.requires_approval}
    assert approving == {"app.launch"}
    assert TOOLS_BY_NAME["screen.look"].risk == "read"


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        ("screen.look", {}, {"include_screenshot": False}),
        ("screen.look", {"query": "  Save  "}, {"query": "Save", "include_screenshot": False}),
        ("screen.focus", {"window": "Notepad"}, {"window": "Notepad"}),
        (
            "pointer.click",
            {"x": 10, "y": 20.5},
            {"x": 10.0, "y": 20.5, "button": "left", "clicks": 1},
        ),
        (
            "pointer.click",
            {"x": 1, "y": 2, "button": "right", "clicks": 2},
            {"x": 1.0, "y": 2.0, "button": "right", "clicks": 2},
        ),
        (
            "pointer.drag",
            {"from": {"x": 0, "y": 0}, "to": {"x": 5, "y": 6}, "duration_ms": 500},
            {
                "from": {"x": 0.0, "y": 0.0},
                "to": {"x": 5.0, "y": 6.0},
                "button": "left",
                "duration_ms": 500,
            },
        ),
        (
            "pointer.scroll",
            {"x": 1, "y": 2, "delta_y": -120},
            {"x": 1.0, "y": 2.0, "delta_y": -120},
        ),
        ("keyboard.type", {"text": "hello"}, {"text": "hello"}),
        ("keyboard.hotkey", {"keys": ["Ctrl", "S"]}, {"keys": ["Ctrl", "S"]}),
        (
            "app.launch",
            {"target": "notepad.exe", "args": []},
            {"target": "notepad.exe", "args": []},
        ),
        ("task.stop", {}, {}),
        ("task.stop", {"reason": "user"}, {"reason": "user"}),
    ],
)
def test_valid_arguments_are_normalized(
    name: str, arguments: dict[str, object], expected: dict[str, object]
) -> None:
    assert validate_arguments(name, arguments) == expected


@pytest.mark.parametrize(
    ("name", "arguments", "code"),
    [
        ("nope", {}, "unknown_tool"),
        ("screen.look", {"unknown": 1}, "unknown_argument"),
        ("screen.focus", {}, "invalid_argument"),
        ("pointer.click", {"x": "1", "y": 2}, "invalid_argument"),
        ("pointer.click", {"x": 1, "y": 2, "button": "thumb"}, "invalid_argument"),
        ("pointer.click", {"x": 1, "y": 2, "clicks": 0}, "invalid_argument"),
        ("pointer.drag", {"from": {"x": 0}, "to": {"x": 1, "y": 1}}, "invalid_argument"),
        ("keyboard.type", {"text": ""}, "invalid_argument"),
        ("keyboard.hotkey", {"keys": []}, "invalid_argument"),
        ("app.launch", {"target": ""}, "invalid_argument"),
        ("task.stop", {"reason": "x" * 201}, "invalid_argument"),
    ],
)
def test_invalid_arguments_are_rejected(name: str, arguments: object, code: str) -> None:
    with pytest.raises(ToolError) as excinfo:
        validate_arguments(name, arguments)
    assert excinfo.value.code == code
    assert 400 <= excinfo.value.status_code < 600


def test_non_object_arguments_are_rejected() -> None:
    for value in ("text", [], 1, True):
        with pytest.raises(ToolError, match="arguments must be an object"):
            validate_arguments("screen.look", value)


def test_unknown_fields_never_reach_the_adapter() -> None:
    with pytest.raises(ToolError) as excinfo:
        validate_arguments("pointer.click", {"x": 1, "y": 2, "script": "calc.exe"})
    assert excinfo.value.code == "unknown_argument"
    assert "script" in excinfo.value.message


def test_envelopes_are_stable() -> None:
    ok = envelope_ok("screen.look", {"elements": []})
    assert ok == {
        "ok": True,
        "tool": "screen.look",
        "contract_version": CONTRACT_VERSION,
        "result": {"elements": []},
    }
    error = envelope_error("screen.look", ToolError("invalid_argument", "bad", status_code=422))
    assert error == {
        "ok": False,
        "tool": "screen.look",
        "contract_version": CONTRACT_VERSION,
        "error": {"code": "invalid_argument", "message": "bad"},
    }
