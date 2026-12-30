"""
Edge Origin Protection Middleware (Raw ASGI — PR-1).

Blocks direct HTTP requests to Cloud Run (`*.run.app`) that bypass Vercel's WAF
and edge routing by requiring a valid `X-SYD-Edge-Secret` header on all
application routes when `settings.ENFORCE_EDGE_SECRET` is True.

Only infrastructure probes and authenticated machine-to-machine endpoints
(Cloud Run startup probe, Cloud Monitoring uptime check, Cloud Scheduler,
Cloud Tasks, Brevo webhook) are exempt, strictly matched by HTTP method,
exact ASCII path (and `raw_path` equality when present to prevent `%2f`/`%2e`
and normalization bypasses).

CRITICAL: Raw ASGI middleware (never BaseHTTPMiddleware) so `/chat/stream` SSE
and file uploads are never buffered.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from src.core.client_ip import EdgeSecretVerdict, verify_edge_secret_headers
from src.core.config import settings
from src.core.logger import clip_start
from src.core.schemas import APIErrorResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

# Minimal infrastructure & machine-to-machine exemptions.
# /api/health, /ready, /api/ready, /favicon.ico, /docs, /openapi.json are
# intentionally NOT exempt: /api/health arrives via Vercel's /api/py/health
# rewrite (carrying X-SYD-Edge-Secret), and /ready executes a Firestore read.
_EXEMPT_GET_HEAD_PATHS: frozenset[str] = frozenset({
    "/health",
    "/health/startup",
})
_EXEMPT_POST_PATHS: frozenset[str] = frozenset({
    "/internal/lifecycle/run",
    "/internal/email/sweep",
    "/webhooks/email/brevo",
})
# Mirrors the Path(...) constraint in src/api/routes/email_routes.py.
_EXEMPT_POST_DISPATCH_RE: re.Pattern[str] = re.compile(
    r"^/internal/email/dispatch/[A-Za-z0-9_\-]{8,64}$"
)

_CONTROL_CHAR_RE: re.Pattern[str] = re.compile(r"[\x00-\x1f\x7f]")
_METHOD_STRIP_RE: re.Pattern[str] = re.compile(r"[^A-Z]")

# Known static route path segments: any other segment (UUIDs, non-UUID guest
# session IDs, outbox IDs, arbitrary probe paths) is redacted to `:id` before
# logging so unrouted middleware logs never leak user/session identifiers.
_STATIC_PATH_SEGMENTS: frozenset[str] = frozenset({
    "api",
    "health",
    "startup",
    "ready",
    "chat",
    "chats",
    "stream",
    "clear",
    "content",
    "portfolio",
    "testimonials",
    "company-info",
    "projects",
    "quote",
    "quotes",
    "user",
    "users",
    "pdf",
    "history",
    "submit",
    "proposal",
    "passkey",
    "register",
    "authenticate",
    "options",
    "verify",
    "check",
    "credentials",
    "me",
    "sessions",
    "revoke",
    "guest-claim",
    "ticket",
    "internal",
    "lifecycle",
    "run",
    "email",
    "sweep",
    "dispatch",
    "webhooks",
    "brevo",
    "transcribe",
    "upload",
    "uploads",
    "update-file-metadata",
    "admin",
    "dashboard",
    "kpis",
    "pricing",
    "rooms",
    "files",
    "leads",
    "outbox",
    "feedback",
    "consent",
    "export",
    "docs",
    "redoc",
    "openapi.json",
    "favicon.ico",
})

_MAX_LOG_PATH_LENGTH = 120
_MAX_LOG_METHOD_LENGTH = 16
_LOG_WINDOW_SECONDS = 60.0
_LOG_MAX_PER_WINDOW = 20


def is_exempt_origin_request(method: str, path: str, raw_path: bytes | None = None) -> bool:
    """Return True only for explicitly allowlisted method + exact unencoded ASCII path."""
    if not path or not path.startswith("/"):
        return False
    if "//" in path or "\\" in path or "\x00" in path:
        return False
    if any(seg in (".", "..") for seg in path.split("/")):
        return False

    try:
        path_bytes = path.encode("ascii")
    except UnicodeEncodeError:
        return False

    # Reject any percent-encoding or wire/decoded mismatch (%2f, %2e, %68ealth, empty raw_path).
    if raw_path is not None:
        wire_path = raw_path.split(b"?", 1)[0]
        if wire_path != path_bytes:
            return False

    if method in ("GET", "HEAD") and path in _EXEMPT_GET_HEAD_PATHS:
        return True
    if method == "POST" and (
        path in _EXEMPT_POST_PATHS or _EXEMPT_POST_DISPATCH_RE.fullmatch(path) is not None
    ):
        return True
    return False


def sanitize_log_path(path: str) -> str:
    """Strip control characters and redact dynamic segments (e.g. session/project IDs) to `:id`."""
    cleaned = _CONTROL_CHAR_RE.sub("", path)
    if not cleaned:
        return ""
    segments = cleaned.split("/")
    redacted = [
        "" if seg == "" else (seg if seg in _STATIC_PATH_SEGMENTS else ":id")
        for seg in segments
    ]
    return clip_start("/".join(redacted), _MAX_LOG_PATH_LENGTH)


def _sanitize_log_method(method: str) -> str:
    cleaned = _METHOD_STRIP_RE.sub("", method.upper())[:_MAX_LOG_METHOD_LENGTH]
    return cleaned or "UNKNOWN"


@dataclass
class _VerdictBucket:
    window_start: float
    emitted: int = 0
    suppressed: int = 0


class _RejectionLogLimiter:
    """Fixed-window per-instance, per-verdict log limiter to prevent Cloud Logging
    bill spikes under direct *.run.app floods without letting a `missing` flood
    suppress `invalid` (secret-drift) or `duplicate` alerts."""

    def __init__(
        self,
        *,
        window_seconds: float = _LOG_WINDOW_SECONDS,
        max_per_window: int = _LOG_MAX_PER_WINDOW,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_seconds = window_seconds
        self._max_per_window = max_per_window
        self._clock = clock
        self._buckets: dict[EdgeSecretVerdict, _VerdictBucket] = {}
        self._misconfigured_window_start: float | None = None
        self._misconfigured_suppressed = 0

    def record(self, verdict: EdgeSecretVerdict, *, method: str, path: str) -> None:
        now = self._clock()
        safe_method = _sanitize_log_method(method)
        safe_path = sanitize_log_path(path)

        if verdict is EdgeSecretVerdict.MISCONFIGURED:
            if (
                self._misconfigured_window_start is None
                or now - self._misconfigured_window_start >= self._window_seconds
            ):
                extra: dict[str, object] = {
                    "event": "edge_origin_rejected",
                    "reason": verdict.value,
                    "method": safe_method,
                    "path": safe_path,
                }
                if self._misconfigured_suppressed > 0:
                    extra["suppressed"] = self._misconfigured_suppressed
                self._misconfigured_window_start = now
                self._misconfigured_suppressed = 0
                logger.error("edge_origin_rejected", extra=extra)
            else:
                self._misconfigured_suppressed += 1
            return

        bucket = self._buckets.get(verdict)
        if bucket is None:
            bucket = _VerdictBucket(window_start=now)
            self._buckets[verdict] = bucket

        prev_suppressed = 0
        if now - bucket.window_start >= self._window_seconds:
            prev_suppressed = bucket.suppressed
            bucket.window_start = now
            bucket.emitted = 0
            bucket.suppressed = 0

        if bucket.emitted < self._max_per_window:
            bucket.emitted += 1
            extra = {
                "event": "edge_origin_rejected",
                "reason": verdict.value,
                "method": safe_method,
                "path": safe_path,
            }
            if prev_suppressed > 0:
                extra["suppressed"] = prev_suppressed
            logger.warning("edge_origin_rejected", extra=extra)
        else:
            bucket.suppressed += 1


async def _send_json_error(
    send: Send,
    *,
    method: str,
    status: int,
    error_code: str,
    message: str,
) -> None:
    body = json.dumps(
        APIErrorResponse(error_code=error_code, message=message).model_dump()
    ).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            [b"content-type", b"application/json"],
            [b"content-length", str(len(body)).encode("ascii")],
        ],
    })
    await send({
        "type": "http.response.body",
        "body": b"" if method == "HEAD" else body,
        "more_body": False,
    })


class EdgeOriginMiddleware:
    """Raw ASGI middleware enforcing `X-SYD-Edge-Secret` on non-exempt routes."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_logs_per_window: int = _LOG_MAX_PER_WINDOW,
        log_window_seconds: float = _LOG_WINDOW_SECONDS,
    ) -> None:
        self.app = app
        self._log_limiter = _RejectionLogLimiter(
            window_seconds=log_window_seconds,
            max_per_window=max_logs_per_window,
            clock=clock,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if not settings.ENFORCE_EDGE_SECRET:
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))
        raw_path_obj = scope.get("raw_path")
        raw_path = raw_path_obj if isinstance(raw_path_obj, bytes) else None

        if is_exempt_origin_request(method, path, raw_path):
            await self.app(scope, receive, send)
            return

        verdict = verify_edge_secret_headers(scope.get("headers", []))
        if verdict is EdgeSecretVerdict.VALID:
            await self.app(scope, receive, send)
            return

        self._log_limiter.record(verdict, method=method, path=path)

        if verdict is EdgeSecretVerdict.MISCONFIGURED:
            await _send_json_error(
                send,
                method=method,
                status=503,
                error_code="EDGE_ORIGIN_MISCONFIGURED",
                message="Service temporarily unavailable.",
            )
            return

        await _send_json_error(
            send,
            method=method,
            status=403,
            error_code="EDGE_ORIGIN_REQUIRED",
            message="Access denied.",
        )
