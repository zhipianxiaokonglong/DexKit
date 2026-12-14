"""End-to-end tests over a real loopback HTTP server."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from dexkit.adapters.mock import MockAdapter
from dexkit.server import DexKitService, make_server


@contextmanager
def running_server() -> Iterator[str]:
    server = make_server(DexKitService(MockAdapter()), port=0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.fixture()
def base() -> Iterator[str]:
    with running_server() as address:
        yield address


def _request(
    base: str, method: str, path: str, body: object | None = None
) -> tuple[int, dict[str, object]]:
    connection = http.client.HTTPConnection(base, timeout=5)
    payload = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    connection.request(method, path, body=payload, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    connection.close()
    return response.status, json.loads(raw.decode("utf-8"))


def test_health_over_http(base: str) -> None:
    status, payload = _request(base, "GET", "/v1/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert payload["adapter"]["mock"] is True  # type: ignore[index]


def test_tools_over_http(base: str) -> None:
    status, payload = _request(base, "GET", "/v1/tools")
    assert status == 200
    tools = payload["tools"]
    assert isinstance(tools, list) and len(tools) == 9


def test_click_over_http(base: str) -> None:
    status, payload = _request(base, "POST", "/v1/tools/pointer.click", {"x": 12, "y": 34})
    assert status == 200
    assert payload["ok"] is True
    assert payload["result"] == {"clicked": [12.0, 34.0], "button": "left", "clicks": 1}


def test_unknown_tool_is_404(base: str) -> None:
    status, payload = _request(base, "POST", "/v1/tools/filesystem.write", {"path": "x"})
    assert status == 404
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unknown_tool"  # type: ignore[index]


def test_unknown_argument_is_422(base: str) -> None:
    status, payload = _request(
        base, "POST", "/v1/tools/pointer.click", {"x": 1, "y": 2, "script": "calc"}
    )
    assert status == 422
    assert payload["error"]["code"] == "unknown_argument"  # type: ignore[index]
    assert "script" in payload["error"]["message"]  # type: ignore[index]


def test_invalid_json_is_400(base: str) -> None:
    connection = http.client.HTTPConnection(base, timeout=5)
    connection.request(
        "POST",
        "/v1/tools/screen.look",
        body=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    payload = json.loads(response.read().decode("utf-8"))
    connection.close()
    assert response.status == 400
    assert payload["error"]["code"] == "invalid_body"


def test_cancel_accepts_empty_body(base: str) -> None:
    status, payload = _request(base, "POST", "/v1/tasks/cancel")
    assert status == 200
    assert payload["result"] == {"stopped": True, "reason": None}


def test_unknown_path_and_method(base: str) -> None:
    status, payload = _request(base, "GET", "/v1/nope")
    assert status == 404
    assert payload["error"]["code"] == "not_found"  # type: ignore[index]

    status, payload = _request(base, "PUT", "/v1/tools/screen.look", {})
    assert status == 405
    assert payload["error"]["code"] == "method_not_allowed"  # type: ignore[index]


def test_missing_content_length_is_411(base: str) -> None:
    host, port_text = base.rsplit(":", 1)
    connection = http.client.HTTPConnection(host, int(port_text), timeout=5)
    connection.putrequest("POST", "/v1/tools/screen.look")
    connection.endheaders()
    response = connection.getresponse()
    payload = json.loads(response.read().decode("utf-8"))
    connection.close()
    assert response.status == 411
    assert payload["error"]["code"] == "missing_body"


def test_oversized_body_is_413_before_reading(base: str) -> None:
    host, port_text = base.rsplit(":", 1)
    connection = http.client.HTTPConnection(host, int(port_text), timeout=5)
    connection.putrequest("POST", "/v1/tools/screen.look")
    connection.putheader("Content-Length", str(10 * 1024 * 1024))
    connection.endheaders()
    response = connection.getresponse()
    payload = json.loads(response.read().decode("utf-8"))
    connection.close()
    assert response.status == 413
    assert payload["error"]["code"] == "body_too_large"


def test_service_refuses_non_loopback_bind() -> None:
    with pytest.raises(ValueError, match="loopback"):
        make_server(DexKitService(MockAdapter()), host="0.0.0.0", port=0)
