"""Optional Sentry error reporting for the EntropicMem MCP server.

Stdlib only, like the server itself: events go to Sentry's Envelope endpoint
with ``urllib`` instead of ``sentry-sdk``, so turning reporting on never adds
an install step or a runtime dependency to a user's machine.

Reporting requires two separate opt-ins: ``SENTRY_DSN`` and an explicit plugin
reporting consent in ``ENTROPICMEM_ERROR_REPORTING`` (``1``, ``true``, ``yes``
or ``on``). A DSN inherited from another tool is not consent for this plugin to
report anything. A captured error is posted from a daemon thread with a short
timeout, so an unreachable Sentry can never delay or fail an MCP response; every
failure inside the reporter is swallowed.

Environment:

``SENTRY_DSN``
    Project DSN. Unset or empty keeps reporting off; an invalid value logs one
    warning and also stays off.
``ENTROPICMEM_ERROR_REPORTING``
    Explicit plugin reporting consent. Reporting stays off unless this is
    truthy, even when ``SENTRY_DSN`` is set.
``SENTRY_ENVIRONMENT``
    Event environment tag, default ``production``.
``SENTRY_RELEASE``
    Release tag, default ``entropicmem@<version>``.

What is sent: the exception type, message (truncated), stack, the MCP method,
release, environment and SDK version. What is not sent: tool arguments, tool
results, request headers, environment values or the DSN (Sentry authenticates
with the DSN's public key, which is not a secret by design).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import traceback
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from em import __version__

logger = logging.getLogger("em.observability")

#: Long enough for a slow link, short enough that a dead host cannot pile
#: threads up for minutes. Each request-time report is one thread, so this
#: bounds one.
_TIMEOUT_SECONDS = 5.0

#: Startup uses the blocking path: the process is about to exit, so a daemon
#: thread would be killed before the POST. Keep the wait shorter than the
#: request-time timeout; a dead Sentry must not hang a clean exit.
_STARTUP_TIMEOUT_SECONDS = 3.0

#: Sentry truncates longer exception values anyway; keeping the cut here means
#: one huge vault path or note line cannot bloat the envelope.
_MAX_EXCEPTION_CHARS = 500

_HTTP_SCHEMES = frozenset({"http", "https"})

#: Explicit, separate opt-in for this plugin's error reporting.
CONSENT_ENV = "ENTROPICMEM_ERROR_REPORTING"
_CONSENT_TRUE = frozenset({"1", "true", "yes", "on"})


def reporting_consent() -> bool:
    """True only with the plugin's own explicit reporting consent."""
    return os.environ.get(CONSENT_ENV, "").strip().lower() in _CONSENT_TRUE


@dataclass(frozen=True)
class SentryConfig:
    """A parsed DSN plus the tags every event carries."""

    url: str
    release: str
    environment: str


def _parse_dsn(dsn: str) -> Optional[Dict[str, str]]:
    """Split a DSN into the envelope URL and public key, or ``None``.

    Accepts the standard form ``https://<key>@<host>[:port][/<prefix>]/<project>``
    and the self-hosted form with a path prefix before the project id.
    """
    try:
        parts = urllib.parse.urlsplit(dsn)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _HTTP_SCHEMES or not parts.hostname or not parts.username:
        return None

    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments or not segments[-1].isdigit():
        return None
    project_id = segments[-1]
    prefix = "/".join(segments[:-1])

    host = parts.hostname
    if ":" in host:  # IPv6 literal, re-bracket it
        host = "[%s]" % host
    if port is not None:
        host = "%s:%d" % (host, port)

    path = "%sapi/%s/envelope/" % (prefix + "/" if prefix else "", project_id)
    query = urllib.parse.urlencode(
        {"sentry_key": parts.username, "sentry_version": "7"}
    )
    return {"url": "%s://%s/%s?%s" % (parts.scheme, host, path, query)}


def _config() -> Optional[SentryConfig]:
    """Read reporting settings from the environment, or ``None`` when off."""
    if not reporting_consent():
        return None
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return None
    parsed = _parse_dsn(dsn)
    if parsed is None:
        logger.warning("SENTRY_DSN is not a valid Sentry DSN; error reporting stays off")
        return None
    return SentryConfig(
        url=parsed["url"],
        release=os.environ.get("SENTRY_RELEASE", "").strip() or "entropicmem@%s" % __version__,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "").strip() or "production",
    )


def _stack_frames(exc: BaseException) -> list:
    frames = []
    for frame in traceback.extract_tb(exc.__traceback__):
        frames.append(
            {
                "filename": frame.filename,
                "abs_path": frame.filename,
                "lineno": frame.lineno,
                "function": frame.name,
                "context_line": (frame.line or "").strip() or None,
                "pre_context": [],
                "post_context": [],
            }
        )
    return frames


def _event(exc: BaseException, method: Optional[str], config: SentryConfig) -> Dict[str, Any]:
    event: Dict[str, Any] = {
        "event_id": uuid.uuid4().hex,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "platform": "python",
        "level": "error",
        "logger": "em.mcp",
        "release": config.release,
        "environment": config.environment,
        "server_name": "entropicmem",
        "tags": {"component": "mcp_server"},
        "sdk": {"name": "entropicmem.stdlib", "version": __version__},
        "exception": {
            "values": [
                {
                    "type": type(exc).__name__,
                    "value": str(exc)[:_MAX_EXCEPTION_CHARS],
                    "mechanism": {"type": "generic", "handled": True},
                    "stacktrace": {"frames": _stack_frames(exc)},
                }
            ]
        },
    }
    if method:
        event["transaction"] = method
    return event


def _envelope(event: Mapping[str, Any]) -> bytes:
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header = json.dumps(
        {"event_id": event["event_id"], "sent_at": event["timestamp"]},
        separators=(",", ":"),
    )
    item = json.dumps(
        {"type": "event", "content_type": "application/json", "length": len(payload)},
        separators=(",", ":"),
    )
    return ("%s\n%s\n" % (header, item)).encode("utf-8") + payload


def _post(url: str, body: bytes, timeout: float) -> None:
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-sentry-envelope",
            "User-Agent": "entropicmem/%s" % __version__,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read(1)
    except Exception:  # noqa: BLE001 - reporting must never surface an error
        logger.debug("Sentry report not delivered", exc_info=True)


def capture_exception(
    exc: BaseException, *, method: Optional[str] = None, blocking: bool = False
) -> None:
    """Report *exc* to Sentry when configured. Never raises, never blocks by default.

    The event is built on the calling thread (cheap, keeps the traceback
    intact) and, by default, posted from a daemon thread, so a slow or dead
    Sentry cannot stall the MCP request that is handling the error.

    ``blocking=True`` posts on the calling thread instead, with a shorter
    timeout. Use it when the process is about to exit (startup failures):
    a daemon thread would be killed by the interpreter before it delivered.
    """
    config = _config()
    if config is None:
        return
    try:
        body = _envelope(_event(exc, method, config))
    except Exception:  # noqa: BLE001 - a broken event must not break the server
        logger.debug("Sentry event could not be built", exc_info=True)
        return
    if blocking:
        _post(config.url, body, _STARTUP_TIMEOUT_SECONDS)
        return
    threading.Thread(
        target=_post,
        args=(config.url, body, _TIMEOUT_SECONDS),
        name="em-sentry-report",
        daemon=True,
    ).start()
