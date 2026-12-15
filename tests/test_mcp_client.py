# ruff: noqa: E501
"""MCP stdio client tests against a tiny fake MCP server (T3)."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from dexkit.adapters.mcp_client import McpError, McpStdioClient, minimal_environment

FAKE_SERVER = textwrap.dedent(
    """
    import json, sys, time

    initialized = False
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake", "version": "1"}
            }}), flush=True)
        elif method == "notifications/initialized":
            initialized = True
        elif method == "tools/list":
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "echo", "description": "echo", "inputSchema": {"type": "object"}},
                {"name": "boom", "description": "error", "inputSchema": {"type": "object"}},
                {"name": "slow", "description": "slow", "inputSchema": {"type": "object"}},
                {"name": "die", "description": "exit", "inputSchema": {"type": "object"}},
                {"name": "notify", "description": "n", "inputSchema": {"type": "object"}},
            ]}}), flush=True)
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "echo":
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": json.dumps({"echo": args, "initialized": initialized})}],  # noqa: E501
                    "isError": False,
                }}), flush=True)
            elif name == "boom":
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": "tool failed"}], "isError": True,
                }}), flush=True)
            elif name == "slow":
                time.sleep(5)
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": "slow"}], "isError": False,
                }}), flush=True)
            elif name == "die":
                print(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}), flush=True)  # noqa: E501
                sys.exit(1)
            elif name == "notify":
                print("not a json line", flush=True)
                print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"x": 1}}), flush=True)  # noqa: E501
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "image", "data": "QUJD", "mimeType": "image/png"}],
                    "isError": False,
                }}), flush=True)
            else:
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown tool"}}), flush=True)  # noqa: E501
    """
)


@pytest.fixture()
def fake_server(tmp_path: Path) -> Path:
    script = tmp_path / "fake_mcp.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    return script


def make_client(script: Path, timeout_s: float = 3.0) -> McpStdioClient:
    return McpStdioClient(
        [sys.executable, "-u", str(script)],
        timeout_s=timeout_s,
        handshake_timeout_s=5.0,
    )


def test_handshake_list_and_call_tool(fake_server: Path) -> None:
    client = make_client(fake_server)
    try:
        tools = client.list_tools()
        assert "echo" in tools and "boom" in tools
        result = client.call_tool("echo", {"x": 1})
        assert result.is_error is False
        payload = result.json_payload()
        assert payload == {"echo": {"x": 1}, "initialized": True}
    finally:
        client.close()


def test_tool_error_and_rpc_error_are_normalized(fake_server: Path) -> None:
    client = make_client(fake_server)
    try:
        result = client.call_tool("boom", {})
        assert result.is_error is True
        with pytest.raises(McpError) as info:
            client.call_tool("does-not-exist", {})
        assert info.value.code.startswith("rpc_error")
    finally:
        client.close()


def test_timeout_raises_normalized_error(fake_server: Path) -> None:
    client = make_client(fake_server, timeout_s=0.4)
    try:
        with pytest.raises(McpError) as info:
            client.call_tool("slow", {})
        assert info.value.code == "timeout"
    finally:
        client.close()


def test_process_exit_and_lazy_restart(fake_server: Path) -> None:
    client = make_client(fake_server)
    try:
        with pytest.raises(McpError) as info:
            client.call_tool("die", {})
        assert info.value.code == "process_exited"
        # Next call must transparently start a fresh helper process.
        result = client.call_tool("echo", {"after": "restart"})
        assert result.json_payload() == {"echo": {"after": "restart"}, "initialized": True}
    finally:
        client.close()


def test_notifications_and_non_json_lines_are_ignored(fake_server: Path) -> None:
    client = make_client(fake_server)
    try:
        result = client.call_tool("notify", {})
        assert result.is_error is False
        assert result.json_payload() is None
        assert len(result.images) == 1
        assert result.images[0].mime_type == "image/png"
        assert result.images[0].data == "QUJD"
    finally:
        client.close()


def test_cancel_kills_helper_and_next_call_restarts(fake_server: Path) -> None:
    client = make_client(fake_server)
    try:
        assert client.call_tool("echo", {"a": 1}).json_payload() is not None
        client.cancel()
        # After cancel the client lazily restarts on the next request.
        assert client.call_tool("echo", {"a": 2}).json_payload()["echo"] == {"a": 2}
    finally:
        client.close()


def test_minimal_environment_drops_unrelated_secrets() -> None:
    env = minimal_environment({"UACC_SAFE_MODE": "true"})
    assert "PATH" in env or sys.platform != "win32"
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["UACC_SAFE_MODE"] == "true"
    assert "OPENAI_API_KEY" not in env
    assert "DEEPSEEK_API_KEY" not in env
