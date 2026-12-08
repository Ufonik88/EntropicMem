"""Guards for the optional Sentry reporter and its MCP hook.

The reporter speaks Sentry's Envelope protocol with stdlib only, so these
tests stand up a local HTTP server and read the envelope it receives. No test
talks to sentry.io and no test needs a real DSN.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple
from urllib.parse import parse_qs, urlsplit

import pytest

from em import mcp_server, observability


class _Recorder(BaseHTTPRequestHandler):
    received: List[Tuple[str, bytes]] = []
    event = threading.Event()

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        type(self).received.append((self.path, body))
        type(self).event.set()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass


@pytest.fixture()
def sentry_server() -> Any:
    _Recorder.received = []
    _Recorder.event = threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _envelope_event(body: bytes) -> Dict[str, Any]:
    lines = body.split(b"\n", 2)
    assert len(lines) == 3
    return json.loads(lines[2])


def test_parse_dsn_standard_and_prefixed() -> None:
    standard = observability._parse_dsn("https://public@example.test/42")
    assert standard is not None
    assert standard["url"] == (
        "https://example.test/api/42/envelope/?sentry_key=public&sentry_version=7"
    )

    prefixed = observability._parse_dsn("http://key@example.test:9000/prefix/7")
    assert prefixed is not None
    assert prefixed["url"] == (
        "http://example.test:9000/prefix/api/7/envelope/?sentry_key=key&sentry_version=7"
    )


@pytest.mark.parametrize(
    "dsn",
    [
        "",
        "not-a-dsn",
        "ftp://public@example.test/42",
        "https://example.test/42",  # no public key
        "https://public@example.test/not-a-project",
    ],
)
def test_parse_dsn_rejects_bad_values(dsn: str) -> None:
    assert observability._parse_dsn(dsn) is None


def test_dsn_absent_keeps_reporting_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    posted: List[Tuple[str, bytes]] = []
    monkeypatch.setattr(observability, "_post", lambda url, body: posted.append((url, body)))

    observability.capture_exception(RuntimeError("off"))

    assert observability._config() is None
    assert posted == []


def test_capture_posts_envelope(
    sentry_server: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = sentry_server
    monkeypatch.setenv("SENTRY_DSN", "http://public@127.0.0.1:%d/42" % port)
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("SENTRY_RELEASE", raising=False)

    try:
        raise RuntimeError("memory engine exploded")
    except RuntimeError as exc:
        observability.capture_exception(exc, method="tools/call")

    assert _Recorder.event.wait(5), "no envelope reached the local server"
    path, body = _Recorder.received[0]
    assert urlsplit(path).path == "/api/42/envelope/"
    assert parse_qs(urlsplit(path).query)["sentry_key"] == ["public"]
    event = _envelope_event(body)
    assert event["platform"] == "python"
    assert event["environment"] == "production"
    assert event["release"].startswith("entropicmem@")
    assert event["transaction"] == "tools/call"
    assert event["exception"]["values"][0]["type"] == "RuntimeError"
    assert event["exception"]["values"][0]["value"] == "memory engine exploded"
    assert event["exception"]["values"][0]["stacktrace"]["frames"]


def test_bad_dsn_does_not_raise_or_post(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTRY_DSN", "https://example.test/no-project")
    posted: List[Tuple[str, bytes]] = []
    monkeypatch.setattr(observability, "_post", lambda url, body: posted.append((url, body)))

    observability.capture_exception(RuntimeError("bad dsn"))

    assert posted == []


def test_unreachable_sentry_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    # Port 9 (discard) is refused on this host; the reporter must swallow it.
    monkeypatch.setenv("SENTRY_DSN", "http://public@127.0.0.1:9/42")

    observability.capture_exception(RuntimeError("destination is down"))
    time.sleep(0.2)


def test_mcp_dispatch_reports_without_leaking_arguments(
    sentry_server: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = sentry_server
    monkeypatch.setenv("SENTRY_DSN", "http://public@127.0.0.1:%d/42" % port)

    def explode(self: Any, params: Any) -> Any:
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr(mcp_server.McpServer, "_tools_call", explode)
    server = mcp_server.McpServer(provider=None)  # type: ignore[arg-type]

    response = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "entropicmem_remember", "arguments": {"text": "TOP-SECRET-VAULT"}},
        }
    )

    assert response is not None
    assert response["error"]["code"] == mcp_server.INTERNAL_ERROR
    assert _Recorder.event.wait(5), "the dispatch hook posted no envelope"
    _, body = _Recorder.received[0]
    assert b"TOP-SECRET-VAULT" not in body
    event = _envelope_event(body)
    assert event["transaction"] == "tools/call"
    assert event["exception"]["values"][0]["value"] == "dispatch failed"


def test_startup_failure_delivers_before_exit(
    sentry_server: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    port = sentry_server
    monkeypatch.setenv("SENTRY_DSN", "http://public@127.0.0.1:%d/42" % port)

    def broken_build(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("store unreadable")

    monkeypatch.setattr(mcp_server, "build_provider", broken_build)

    assert mcp_server.main(["--home", str(tmp_path)]) == 1
    # blocking=True must deliver before main() returns; no sleep in this test.
    assert _Recorder.event.is_set(), "startup envelope did not arrive before exit"
    _, body = _Recorder.received[0]
    event = _envelope_event(body)
    assert event["transaction"] == "startup"
    assert event["exception"]["values"][0]["value"] == "store unreadable"
