"""PR-1 Origin Protection tests: EdgeOriginMiddleware, verify_edge_secret_headers,
Settings fail-closed validator, path normalization anti-bypass, SSE non-buffering,
error envelope contract, and per-instance log rate-limiting.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import main
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from src.core import client_ip as client_ip_module
from src.core.client_ip import EDGE_SECRET_HEADER, EdgeSecretVerdict, verify_edge_secret_headers
from src.core.config import Settings, settings
from src.middleware.edge_origin import EdgeOriginMiddleware, is_exempt_origin_request

CURRENT_SECRET = "syd-edge-secret-current-32-chars-min-0001"
PREVIOUS_SECRET = "syd-edge-secret-previous-32-chars-min-002"
ALLOWED_ORIGIN = "https://sydbioedilizia.vercel.app"


async def _ok_app(scope, receive, send):
    await send({
        "type": "http.response.start",
        "status": 200,
        "headers": [(b"content-type", b"application/json")],
    })
    await send({
        "type": "http.response.body",
        "body": b'{"ok":true}',
        "more_body": False,
    })


async def _run_asgi(
    middleware: EdgeOriginMiddleware,
    *,
    method: str = "GET",
    path: str = "/api/projects",
    raw_path: bytes | None = None,
    headers: list[tuple[bytes, bytes]] | None = None,
    scope_type: str = "http",
) -> tuple[int, dict[bytes, bytes], bytes]:
    scope: dict[str, Any] = {
        "type": scope_type,
        "method": method,
        "path": path,
        "headers": headers or [],
    }
    if raw_path is not None:
        scope["raw_path"] = raw_path

    status = 0
    resp_headers: dict[bytes, bytes] = {}
    body_parts: list[bytes] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            for k, v in message.get("headers", []):
                resp_headers[bytes(k).lower()] = bytes(v)
        elif message["type"] == "http.response.body":
            body_parts.append(message.get("body", b""))

    await middleware(scope, receive, send)
    return status, resp_headers, b"".join(body_parts)


@pytest.fixture
def enforced_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "ENFORCE_EDGE_SECRET", True)
    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET", SecretStr(CURRENT_SECRET))
    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET_PREVIOUS", None)
    return CURRENT_SECRET


# ── verify_edge_secret_headers (unit) ─────────────────────────────────────────


def test_verify_accepts_current_and_previous_and_case_insensitive():
    expected = lambda: (CURRENT_SECRET, PREVIOUS_SECRET)  # noqa: E731
    assert verify_edge_secret_headers([(b"X-SYD-Edge-Secret", CURRENT_SECRET.encode())], expected_secrets=expected) is EdgeSecretVerdict.VALID
    assert verify_edge_secret_headers([(b"x-syd-edge-secret", CURRENT_SECRET.encode())], expected_secrets=expected) is EdgeSecretVerdict.VALID
    assert verify_edge_secret_headers([(b"X-SYD-EDGE-SECRET", PREVIOUS_SECRET.encode())], expected_secrets=expected) is EdgeSecretVerdict.VALID


def test_verify_handles_trailing_newline_in_configured_secret(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET", SecretStr(CURRENT_SECRET + "\n"))
    monkeypatch.setattr(client_ip_module.settings, "EDGE_PROXY_SECRET_PREVIOUS", None)
    assert verify_edge_secret_headers([(b"x-syd-edge-secret", CURRENT_SECRET.encode())]) is EdgeSecretVerdict.VALID


def test_verify_rejects_missing_duplicate_invalid_control_and_misconfigured():
    expected = lambda: (CURRENT_SECRET,)  # noqa: E731
    assert verify_edge_secret_headers([], expected_secrets=expected) is EdgeSecretVerdict.MISSING
    assert verify_edge_secret_headers([], expected_secrets=lambda: ()) is EdgeSecretVerdict.MISCONFIGURED

    # Duplicates: even if both match, or one valid + one bogus in either order.
    assert verify_edge_secret_headers(
        [(b"x-syd-edge-secret", CURRENT_SECRET.encode()), (b"X-SYD-Edge-Secret", CURRENT_SECRET.encode())],
        expected_secrets=expected,
    ) is EdgeSecretVerdict.DUPLICATE
    assert verify_edge_secret_headers(
        [(b"x-syd-edge-secret", CURRENT_SECRET.encode()), (b"x-syd-edge-secret", b"wrong")],
        expected_secrets=expected,
    ) is EdgeSecretVerdict.DUPLICATE
    assert verify_edge_secret_headers(
        [(b"x-syd-edge-secret", b"wrong"), (b"x-syd-edge-secret", CURRENT_SECRET.encode())],
        expected_secrets=expected,
    ) is EdgeSecretVerdict.DUPLICATE

    # Invalid values: wrong, prefix, overlong, control chars, non-UTF-8.
    for bad in (
        b"",
        b"wrong-secret",
        CURRENT_SECRET[:-1].encode(),
        (CURRENT_SECRET + "x").encode(),
        b"x" * 257,
        (CURRENT_SECRET + "\n").encode(),
        (CURRENT_SECRET + "\r").encode(),
        (CURRENT_SECRET + "\x00").encode(),
        b"\xff\xfe\xfd",
    ):
        assert verify_edge_secret_headers([(b"x-syd-edge-secret", bad)], expected_secrets=expected) is EdgeSecretVerdict.INVALID


# ── Settings fail-closed startup validator ────────────────────────────────────


@pytest.mark.parametrize("secret", [None, SecretStr(""), SecretStr("   \n\t ")])
def test_settings_refuses_startup_when_enforced_without_secret(secret):
    with pytest.raises(ValidationError, match="EDGE_PROXY_SECRET"):
        Settings(ENFORCE_EDGE_SECRET=True, EDGE_PROXY_SECRET=secret, _env_file=None)  # type: ignore[call-arg]


def test_settings_allows_startup_when_enforced_with_secret():
    cfg = Settings(ENFORCE_EDGE_SECRET=True, EDGE_PROXY_SECRET=SecretStr(CURRENT_SECRET), _env_file=None)  # type: ignore[call-arg]
    assert cfg.ENFORCE_EDGE_SECRET is True


def test_settings_allows_startup_when_enforcement_disabled_without_secret():
    cfg = Settings(ENFORCE_EDGE_SECRET=False, EDGE_PROXY_SECRET=None, _env_file=None)  # type: ignore[call-arg]
    assert cfg.ENFORCE_EDGE_SECRET is False


# ── Middleware toggle, exemptions, adversarial paths, fail-closed runtime ─────


async def test_enforcement_disabled_allows_requests_without_header(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ENFORCE_EDGE_SECRET", False)
    mw = EdgeOriginMiddleware(_ok_app)
    status, _, _ = await _run_asgi(mw, method="POST", path="/chat/stream")
    assert status == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/health"),
        ("HEAD", "/health"),
        ("GET", "/health/startup"),
        ("HEAD", "/health/startup"),
        ("POST", "/internal/lifecycle/run"),
        ("POST", "/internal/email/sweep"),
        ("POST", "/internal/email/dispatch/abc12345"),
        ("POST", "/internal/email/dispatch/outbox_ID-1234567890"),
        ("POST", "/webhooks/email/brevo"),
    ],
)
async def test_exempt_routes_pass_with_allowed_method(enforced_secret, method: str, path: str):
    mw = EdgeOriginMiddleware(_ok_app)
    status, _, _ = await _run_asgi(mw, method=method, path=path, raw_path=path.encode("ascii"))
    assert status == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # Wrong HTTP method on exempt routes
        ("POST", "/health"),
        ("DELETE", "/health"),
        ("POST", "/health/startup"),
        ("PUT", "/health/startup"),
        ("GET", "/internal/lifecycle/run"),
        ("DELETE", "/internal/lifecycle/run"),
        ("GET", "/internal/email/sweep"),
        ("GET", "/internal/email/dispatch/abc12345"),
        ("DELETE", "/internal/email/dispatch/abc12345"),
        ("GET", "/webhooks/email/brevo"),
        # Protected endpoints (must carry edge secret)
        ("GET", "/api/health"),
        ("GET", "/ready"),
        ("GET", "/api/ready"),
        ("GET", "/favicon.ico"),
        ("GET", "/api/content/portfolio"),
        ("GET", "/api/content/company-info"),
        ("GET", "/api/content/testimonials"),
        ("POST", "/chat/stream"),
        ("GET", "/api/projects"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
        # Bare OPTIONS (real CORS preflights are intercepted upstream by CORSMiddleware)
        ("OPTIONS", "/chat/stream"),
    ],
)
async def test_non_exempt_routes_and_wrong_methods_are_rejected(enforced_secret, method: str, path: str):
    mw = EdgeOriginMiddleware(_ok_app)
    status, _, body = await _run_asgi(mw, method=method, path=path, raw_path=path.encode("ascii"))
    assert status == 403
    parsed = json.loads(body)
    assert parsed["error_code"] == "EDGE_ORIGIN_REQUIRED"
    assert parsed["detail"] is None


@pytest.mark.parametrize(
    ("method", "path", "raw_path"),
    [
        ("GET", "//health", b"//health"),
        ("GET", "/health/", b"/health/"),
        ("GET", "/health/..", b"/health/.."),
        ("GET", "/health/./startup", b"/health/./startup"),
        ("GET", "/health", b"/%68ealth"),
        ("GET", "/health/", b"/health%2f"),
        ("GET", "/health/startup", b"/health%2Fstartup"),
        ("GET", "/health\\startup", b"/health\\startup"),
        ("POST", "/internal/email/dispatch/short", b"/internal/email/dispatch/short"),
        ("POST", "/internal/email/dispatch/" + "a" * 65, ("/internal/email/dispatch/" + "a" * 65).encode()),
        ("POST", "/internal/email/dispatch/abc12345/", b"/internal/email/dispatch/abc12345/"),
        ("POST", "/internal/email/dispatch/abc12345/extra", b"/internal/email/dispatch/abc12345/extra"),
        (
            "POST",
            "/internal/email/dispatch/abc12345/../../api/projects",
            b"/internal/email/dispatch/abc12345%2f..%2f..%2fapi%2fprojects",
        ),
        ("POST", "/internal/email/dispatch/abc12345", b"/internal/email/dispatch/abc12345%2F"),
        ("POST", "/internal/lifecycle/run", b"/internal/lifecycle/%72un"),
    ],
)
async def test_adversarial_path_normalization_cannot_bypass_exemptions(
    enforced_secret, method: str, path: str, raw_path: bytes
):
    assert is_exempt_origin_request(method, path, raw_path) is False
    mw = EdgeOriginMiddleware(_ok_app)
    status, _, body = await _run_asgi(mw, method=method, path=path, raw_path=raw_path)
    assert status == 403
    assert json.loads(body)["error_code"] == "EDGE_ORIGIN_REQUIRED"


async def test_runtime_misconfigured_fails_closed_with_503_except_probes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setattr(settings, "ENFORCE_EDGE_SECRET", True)
    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET", None)
    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET_PREVIOUS", None)
    mw = EdgeOriginMiddleware(_ok_app)

    # Probe remains reachable so Cloud Run diagnostics work.
    health_status, _, _ = await _run_asgi(mw, method="GET", path="/health", raw_path=b"/health")
    assert health_status == 200

    with caplog.at_level(logging.ERROR, logger="src.middleware.edge_origin"):
        status, _, body = await _run_asgi(
            mw,
            method="GET",
            path="/api/content/portfolio",
            headers=[(b"x-syd-edge-secret", b"anything")],
        )

    assert status == 503
    parsed = json.loads(body)
    assert parsed["error_code"] == "EDGE_ORIGIN_MISCONFIGURED"
    assert "EDGE_PROXY_SECRET" not in body.decode()
    records = [r for r in caplog.records if r.message == "edge_origin_rejected"]
    assert len(records) == 1
    assert getattr(records[0], "reason", None) == "misconfigured"


async def test_non_http_scopes_pass_through(enforced_secret):
    called = False

    async def inner(scope, receive, send):
        nonlocal called
        called = True

    mw = EdgeOriginMiddleware(inner)
    for scope_type in ("lifespan", "websocket"):
        called = False
        await _run_asgi(mw, scope_type=scope_type)
        assert called is True


async def test_valid_secret_never_buffers_sse_streaming(enforced_secret):
    chunk_1_received = asyncio.Event()
    allow_chunk_2 = asyncio.Event()
    received_chunks: list[bytes] = []

    async def sse_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        await send({"type": "http.response.body", "body": b"data: first\n\n", "more_body": True})
        await allow_chunk_2.wait()
        await send({"type": "http.response.body", "body": b"data: second\n\n", "more_body": False})

    async def send(message):
        if message["type"] == "http.response.body":
            received_chunks.append(message["body"])
            if len(received_chunks) == 1:
                chunk_1_received.set()

    mw = EdgeOriginMiddleware(sse_app)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/chat/stream",
        "raw_path": b"/chat/stream",
        "headers": [(b"x-syd-edge-secret", enforced_secret.encode())],
    }

    task = asyncio.create_task(mw(scope, lambda: asyncio.sleep(0), send))  # type: ignore[arg-type]
    # Must arrive BEFORE allow_chunk_2 is set; any buffering middleware would deadlock here.
    await asyncio.wait_for(chunk_1_received.wait(), timeout=1.0)
    assert received_chunks == [b"data: first\n\n"]
    allow_chunk_2.set()
    await asyncio.wait_for(task, timeout=1.0)
    assert received_chunks == [b"data: first\n\n", b"data: second\n\n"]


async def test_rejection_logs_are_rate_limited_and_never_leak_secret(
    enforced_secret, caplog: pytest.LogCaptureFixture
):
    now = [100.0]
    mw = EdgeOriginMiddleware(_ok_app, clock=lambda: now[0], max_logs_per_window=20, log_window_seconds=60.0)
    attacker_guess = "super-sensitive-attacker-token-999"

    with caplog.at_level(logging.WARNING, logger="src.middleware.edge_origin"):
        for _ in range(50):
            status, _, body = await _run_asgi(
                mw,
                method="GET",
                path="/api/projects",
                headers=[(b"x-syd-edge-secret", attacker_guess.encode())],
            )
            assert status == 403
            assert attacker_guess.encode() not in body
            assert enforced_secret.encode() not in body

        in_window = [r for r in caplog.records if r.message == "edge_origin_rejected"]
        assert len(in_window) == 20
        for rec in in_window:
            assert getattr(rec, "reason", None) == "invalid"
            assert attacker_guess not in rec.getMessage()
            assert enforced_secret not in rec.getMessage()
            assert attacker_guess not in str(rec.__dict__)
            assert enforced_secret not in str(rec.__dict__)

        # Advance past the 60s window: next rejection for the same verdict reports 30 suppressed events.
        now[0] += 61.0
        await _run_asgi(
            mw,
            method="GET",
            path="/api/projects",
            headers=[(b"x-syd-edge-secret", attacker_guess.encode())],
        )
        after_window = [r for r in caplog.records if r.message == "edge_origin_rejected"]
        assert len(after_window) == 21
        assert getattr(after_window[-1], "reason", None) == "invalid"
        assert getattr(after_window[-1], "suppressed", None) == 30


async def test_missing_flood_does_not_suppress_invalid_or_duplicate_alerts(
    enforced_secret, caplog: pytest.LogCaptureFixture
):
    now = [100.0]
    mw = EdgeOriginMiddleware(_ok_app, clock=lambda: now[0], max_logs_per_window=5, log_window_seconds=60.0)

    with caplog.at_level(logging.WARNING, logger="src.middleware.edge_origin"):
        # Exhaust the `missing` bucket completely.
        for _ in range(25):
            status, _, _ = await _run_asgi(mw, method="GET", path="/api/content/portfolio")
            assert status == 403

        # `invalid` (secret drift) and `duplicate` must still emit on their own buckets.
        await _run_asgi(
            mw,
            method="GET",
            path="/api/projects",
            headers=[(b"x-syd-edge-secret", b"wrong-secret")],
        )
        await _run_asgi(
            mw,
            method="GET",
            path="/api/projects",
            headers=[
                (b"x-syd-edge-secret", enforced_secret.encode()),
                (b"x-syd-edge-secret", b"dup"),
            ],
        )

    records = [r for r in caplog.records if r.message == "edge_origin_rejected"]
    reasons = [getattr(r, "reason", None) for r in records]
    assert reasons.count("missing") == 5
    assert reasons.count("invalid") == 1
    assert reasons.count("duplicate") == 1


async def test_rejection_log_redacts_dynamic_path_segments(
    enforced_secret, caplog: pytest.LogCaptureFixture
):
    mw = EdgeOriginMiddleware(_ok_app)

    with caplog.at_level(logging.WARNING, logger="src.middleware.edge_origin"):
        await _run_asgi(mw, method="GET", path="/api/projects/guest_abc123/files")
        await _run_asgi(mw, method="GET", path="/api/quote/sess_xyz987/pdf")
        await _run_asgi(mw, method="GET", path="/api/content/portfolio")

    records = [r for r in caplog.records if r.message == "edge_origin_rejected"]
    paths = [getattr(r, "path", None) for r in records]
    assert paths == [
        "/api/projects/:id/files",
        "/api/quote/:id/pdf",
        "/api/content/portfolio",
    ]
    assert all("guest_abc123" not in str(r.__dict__) for r in records)
    assert all("sess_xyz987" not in str(r.__dict__) for r in records)


async def test_empty_raw_path_does_not_bypass_wire_check(enforced_secret):
    assert is_exempt_origin_request("GET", "/health", b"") is False
    mw = EdgeOriginMiddleware(_ok_app)
    status, _, body = await _run_asgi(mw, method="GET", path="/health", raw_path=b"")
    assert status == 403
    assert json.loads(body)["error_code"] == "EDGE_ORIGIN_REQUIRED"


async def test_head_rejection_sends_empty_body_with_content_length(
    enforced_secret, monkeypatch: pytest.MonkeyPatch
):
    mw = EdgeOriginMiddleware(_ok_app)
    status, headers, body = await _run_asgi(mw, method="HEAD", path="/api/health", raw_path=b"/api/health")
    assert status == 403
    assert body == b""
    assert int(headers[b"content-length"]) > 0

    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET", None)
    status_503, headers_503, body_503 = await _run_asgi(
        mw, method="HEAD", path="/api/health", raw_path=b"/api/health"
    )
    assert status_503 == 503
    assert body_503 == b""
    assert int(headers_503[b"content-length"]) > 0


# ── Full main.app integration (stack order, X-Request-ID, SecurityHeaders, CORS)


async def _app_check_ok(_request) -> None:
    return None


def test_full_app_rejection_carries_envelope_request_id_security_and_cors(
    enforced_secret, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(main, "validate_app_check_token", _app_check_ok)
    monkeypatch.setattr(main.limiter, "enabled", False)
    client = TestClient(main.app, raise_server_exceptions=False)

    # Disallowed origin: 403 envelope + X-Request-ID + security headers, no ACAO.
    evil = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    body = evil.json()
    assert body["error_code"] == "EDGE_ORIGIN_REQUIRED"
    assert body["request_id"] == evil.headers["x-request-id"]
    assert evil.headers["x-content-type-options"] == "nosniff"
    assert evil.headers["x-frame-options"] == "DENY"
    assert "access-control-allow-origin" not in evil.headers

    # Allowed origin: still 403 without secret, but readable cross-origin.
    allowed = client.get("/api/health", headers={"Origin": ALLOWED_ORIGIN})
    assert allowed.status_code == 403
    assert allowed.headers["access-control-allow-origin"] == ALLOWED_ORIGIN

    # Real CORS preflight is answered by CORSMiddleware BEFORE EdgeOriginMiddleware.
    preflight = client.options(
        "/chat/stream",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,authorization",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert preflight.headers["x-request-id"]
    assert preflight.headers["x-content-type-options"] == "nosniff"

    # With valid current or previous secret, /api/health passes.
    monkeypatch.setattr(settings, "EDGE_PROXY_SECRET_PREVIOUS", SecretStr(PREVIOUS_SECRET))
    ok_current = client.get("/api/health", headers={EDGE_SECRET_HEADER: CURRENT_SECRET})
    assert ok_current.status_code == 200
    ok_prev = client.get("/api/health", headers={EDGE_SECRET_HEADER: PREVIOUS_SECRET})
    assert ok_prev.status_code == 200

    # Exempt /health works without any secret.
    assert client.get("/health").status_code == 200
