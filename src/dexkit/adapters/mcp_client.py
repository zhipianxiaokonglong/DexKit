"""Minimal MCP stdio client used by DexKit's real desktop adapter (T3).

Speaks newline-delimited JSON-RPC 2.0 over a child process stdin/stdout, which
is the MCP stdio transport used by ``uacc-mcp`` / ``python -m uacc.mcp``.
Only the stdlib is required so the module can be tested without the heavy
optional dependency installed.

Responsibilities:
  - spawn the child process with a minimal environment;
  - initialize handshake (``initialize`` + ``notifications/initialized``);
  - ``tools/list`` / ``tools/call`` with timeouts;
  - normalize protocol errors into ``McpError``;
  - cancel by terminating the child and restarting lazily on the next call.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol


class McpError(Exception):
    """Normalized MCP transport/protocol error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class McpImage:
    data: str
    mime_type: str = "image/png"


@dataclass
class McpToolResult:
    texts: list[str] = field(default_factory=list)
    images: list[McpImage] = field(default_factory=list)
    is_error: bool = False

    def json_payload(self) -> dict[str, Any] | None:
        """Parse the first text block as a JSON object when possible."""
        for text in self.texts:
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, dict):
                return parsed
        return None


class McpClientLike(Protocol):
    def ensure_started(self) -> None: ...
    def list_tools(self) -> list[str]: ...
    def call_tool(
        self, name: str, arguments: dict[str, Any], *, timeout_s: float | None = None
    ) -> McpToolResult: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...


_MINIMAL_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SystemRoot",
    "WINDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "HOME",
    "COMSPEC",
)


def minimal_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {key: os.environ[key] for key in _MINIMAL_ENV_KEYS if key in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


class McpStdioClient:
    """Newline-delimited JSON-RPC 2.0 client for an MCP stdio server."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float = 20.0,
        handshake_timeout_s: float = 15.0,
        max_stderr_lines: int = 80,
    ) -> None:
        self.command = list(command)
        self.cwd = cwd
        self.env = minimal_environment(env)
        self.timeout_s = float(timeout_s)
        self.handshake_timeout_s = float(handshake_timeout_s)
        self._max_stderr_lines = max_stderr_lines

        self._lock = threading.RLock()
        self._process: subprocess.Popen[str] | None = None
        self._inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr: queue.Queue[str] = queue.Queue(maxsize=max_stderr_lines)
        self._next_id = 0
        self._tools: list[str] = []
        self._generation = 0
        self._started = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def _spawn(self) -> None:
        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(  # noqa: S603 - command is controlled by the adapter
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=self.env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise McpError("unavailable", f"could not start desktop helper: {exc}") from exc
        self._process = proc
        self._generation += 1
        generation = self._generation
        self._inbox = queue.Queue()
        self._tools = []
        threading.Thread(
            target=self._read_stdout,
            args=(proc, generation),
            daemon=True,
            name="dexkit-mcp-stdout",
        ).start()
        threading.Thread(
            target=self._read_stderr,
            args=(proc,),
            daemon=True,
            name="dexkit-mcp-stderr",
        ).start()

    def _read_stdout(self, proc: subprocess.Popen[str], generation: int) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    # Non-JSON stdout must not corrupt the protocol; ignore.
                    continue
                if isinstance(message, dict) and generation == self._generation:
                    self._inbox.put(message)
        except (OSError, ValueError):
            pass
        finally:
            if generation == self._generation:
                self._inbox.put(None)

    def _read_stderr(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        try:
            for line in proc.stderr:
                try:
                    if self._stderr.full():
                        self._stderr.get_nowait()
                    self._stderr.put_nowait(line.rstrip()[:400])
                except queue.Empty:
                    pass
        except (OSError, ValueError):
            pass

    def _is_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _reset_process(self) -> None:
        proc = self._process
        self._process = None
        self._started = False
        self._tools = []
        self._generation += 1
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except (OSError, ValueError):
                    pass

    def ensure_started(self) -> None:
        with self._lock:
            if self._started and self._is_alive():
                return
            self._reset_process()
            self._spawn()
            self._initialize_locked()

    def _initialize_locked(self) -> None:
        result = self._request_locked(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "dexkit", "version": "0.1.0"},
            },
            timeout_s=self.handshake_timeout_s,
        )
        if not isinstance(result, dict):
            raise McpError("protocol", "invalid initialize response")
        self._notify_locked("notifications/initialized", {})
        self._started = True

    # ------------------------------------------------------------------
    # framing
    # ------------------------------------------------------------------

    def _send_locked(self, message: dict[str, Any]) -> None:
        proc = self._process
        if proc is None or proc.stdin is None:
            raise McpError("unavailable", "desktop helper is not running")
        try:
            proc.stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")))
            proc.stdin.write("\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self._started = False
            raise McpError("process_exited", "desktop helper closed its input") from exc

    def _notify_locked(self, method: str, params: dict[str, Any]) -> None:
        self._send_locked({"jsonrpc": "2.0", "method": method, "params": params})

    def _request_locked(
        self, method: str, params: dict[str, Any], *, timeout_s: float | None = None
    ) -> Any:
        self._next_id += 1
        request_id = self._next_id
        self._send_locked({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        timeout = self.timeout_s if timeout_s is None else timeout_s
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError("timeout", f"MCP request timed out: {method}")
            try:
                message = self._inbox.get(timeout=remaining)
            except queue.Empty as exc:
                raise McpError("timeout", f"MCP request timed out: {method}") from exc
            if message is None:
                self._started = False
                raise McpError("process_exited", "desktop helper exited unexpectedly")
            if message.get("id") != request_id:
                # Notifications / unrelated server requests are ignored for the
                # simple request-response adapter surface.
                continue
            if "error" in message and isinstance(message["error"], dict):
                error = message["error"]
                code = error.get("code")
                message_text = str(error.get("message") or "desktop helper error")[:300]
                raise McpError(f"rpc_error:{code}", message_text)
            return message.get("result")

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def list_tools(self) -> list[str]:
        with self._lock:
            self.ensure_started()
            result = self._request_locked("tools/list", {})
            tools: list[str] = []
            if isinstance(result, dict) and isinstance(result.get("tools"), list):
                for item in result["tools"]:
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        tools.append(item["name"])
            self._tools = tools
            return list(tools)

    def call_tool(
        self, name: str, arguments: dict[str, Any], *, timeout_s: float | None = None
    ) -> McpToolResult:
        with self._lock:
            self.ensure_started()
            result = self._request_locked(
                "tools/call", {"name": name, "arguments": arguments}, timeout_s=timeout_s
            )
            if not isinstance(result, dict):
                raise McpError("protocol", "invalid tools/call response")
            texts: list[str] = []
            images: list[McpImage] = []
            content = result.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    block_type = block.get("type")
                    if block_type == "text" and isinstance(block.get("text"), str):
                        texts.append(block["text"])
                    elif block_type == "image" and isinstance(block.get("data"), str):
                        images.append(
                            McpImage(
                                data=block["data"],
                                mime_type=str(block.get("mimeType") or "image/png"),
                            )
                        )
            return McpToolResult(
                texts=texts,
                images=images,
                is_error=bool(result.get("isError")),
            )

    def cancel(self) -> None:
        """Abort any in-flight call by terminating the child process.

        Must be callable from another thread while ``call_tool`` is blocked
        waiting on the helper, so it deliberately does not take ``_lock``.
        The next call lazily restarts a fresh helper process.
        """
        self._generation += 1
        self._started = False
        self._tools = []
        proc = self._process
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError, ValueError):
                proc.kill()
        with contextlib.suppress(Exception):
            self._inbox.put_nowait(None)

    def close(self) -> None:
        with self._lock:
            self._reset_process()
            with contextlib.suppress(Exception):
                self._inbox.put_nowait(None)

    def stderr_tail(self, limit: int = 10) -> list[str]:
        lines: list[str] = []
        while True:
            try:
                lines.append(self._stderr.get_nowait())
            except queue.Empty:
                break
        return lines[-limit:]
