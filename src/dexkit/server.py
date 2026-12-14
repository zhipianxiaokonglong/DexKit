"""Local HTTP/JSON service exposing the semantic tool contract."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

from .adapters.base import Adapter
from .contract import (
    CONTRACT_VERSION,
    SERVICE_VERSION,
    ToolError,
    envelope_error,
    envelope_ok,
    tool_list,
    validate_arguments,
)

MAX_BODY_BYTES = 256 * 1024
MAX_SCREENSHOT_DATA_URL_CHARS = 8 * 1024 * 1024


class DexKitService:
    """Framework-free service core, so tests can call it without HTTP."""

    def __init__(self, adapter: Adapter) -> None:
        self.adapter = adapter

    def health(self) -> dict[str, Any]:
        adapter_health = self.adapter.health()
        ok = bool(adapter_health.get("ok", True))
        return {
            "status": "ok" if ok else "degraded",
            "service": "dexkit",
            "service_version": SERVICE_VERSION,
            "contract_version": CONTRACT_VERSION,
            "adapter": adapter_health,
        }

    def tools(self) -> dict[str, Any]:
        return {"contract_version": CONTRACT_VERSION, "tools": tool_list()}

    def call(self, name: str, arguments: Any) -> dict[str, Any]:
        normalized = validate_arguments(name, arguments)
        if name == "screen.look":
            result = self.adapter.observe(normalized)
            screenshot = result.get("screenshot") if isinstance(result, dict) else None
            if isinstance(screenshot, dict):
                data_url = screenshot.get("data_url")
                if isinstance(data_url, str) and len(data_url) > MAX_SCREENSHOT_DATA_URL_CHARS:
                    raise ToolError(
                        "screenshot_too_large",
                        "screenshot exceeds the advertising limit.",
                        status_code=413,
                    )
        elif name == "task.stop":
            result = self.adapter.cancel(normalized.get("reason"))
        else:
            result = self.adapter.act(name, normalized)
        if not isinstance(result, dict):
            raise ToolError(
                "adapter_bad_response",
                "adapter returned a non-object result.",
                status_code=502,
            )
        return envelope_ok(name, result)


class DexKitRequestHandler(BaseHTTPRequestHandler):
    server_version = f"DexKit/{SERVICE_VERSION}"
    protocol_version = "HTTP/1.1"

    @property
    def service(self) -> DexKitService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep the launcher's captured stdout/stderr small. The service has no
        # request-body logging by design.
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = (
            __import__("json")
            .dumps(payload, ensure_ascii=False, separators=(",", ":"))
            .encode("utf-8")
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Any:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ToolError("missing_body", "Content-Length is required.", status_code=411)
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ToolError("invalid_body", "Invalid Content-Length.", status_code=400) from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ToolError("body_too_large", "Request body is too large.", status_code=413)
        body = self.rfile.read(length)
        if not body:
            return {}
        try:
            return __import__("json").loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ToolError(
                "invalid_body", "Request body must be UTF-8 JSON.", status_code=400
            ) from exc

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if path == "/v1/health":
            self._send_json(HTTPStatus.OK, self.service.health())
            return
        if path == "/v1/tools":
            self._send_json(HTTPStatus.OK, self.service.tools())
            return
        self._send_json(
            HTTPStatus.NOT_FOUND,
            envelope_error(None, ToolError("not_found", "Not found.", status_code=404)),
        )

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path.rstrip("/") or "/"
        try:
            if path == "/v1/tasks/cancel":
                payload = self._read_json()
                reason = payload.get("reason") if isinstance(payload, dict) else None
                result = self.service.call("task.stop", {"reason": reason} if reason else {})
                self._send_json(HTTPStatus.OK, result)
                return
            prefix = "/v1/tools/"
            if path.startswith(prefix):
                name = unquote(path[len(prefix) :])
                if not name or "/" in name:
                    raise ToolError("unknown_tool", "Unknown tool path.", status_code=404)
                arguments = self._read_json()
                result = self.service.call(name, arguments)
                self._send_json(HTTPStatus.OK, result)
                return
            raise ToolError("not_found", "Not found.", status_code=404)
        except ToolError as exc:
            self._send_json(exc.status_code, envelope_error(_tool_from_path(path), exc))
        except Exception:
            # Never leak adapter internals across the boundary.
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                envelope_error(
                    _tool_from_path(path),
                    ToolError("adapter_error", "The computer-use adapter failed.", status_code=500),
                ),
            )

    def do_PUT(self) -> None:  # noqa: N802
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            envelope_error(
                None, ToolError("method_not_allowed", "Method not allowed.", status_code=405)
            ),
        )

    def do_DELETE(self) -> None:  # noqa: N802
        self.do_PUT()


def _tool_from_path(path: str) -> str | None:
    prefix = "/v1/tools/"
    return unquote(path[len(prefix) :]) if path.startswith(prefix) else None


def make_server(
    service: DexKitService, host: str = "127.0.0.1", port: int = 8104
) -> ThreadingHTTPServer:
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("DexKit only binds to a loopback address.")
    server = ThreadingHTTPServer((host, port), DexKitRequestHandler)
    server.daemon_threads = True
    server.service = service  # type: ignore[attr-defined]
    return server
