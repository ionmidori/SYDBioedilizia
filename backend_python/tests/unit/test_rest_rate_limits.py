"""Coverage guard and enforcement tests for REST endpoint rate limiting (PR-2).

Verifies that:
1. Every non-probe API route mounted on ``main.app`` carries a ``@limiter.limit`` decorator.
2. Newly covered routes enforce their configured limits with our standard ``429``
   ``APIErrorResponse`` envelope (``RATE_LIMIT_EXCEEDED`` + ``Retry-After``).
3. ``IdempotencyMiddleware`` never caches a ``429`` response, so a client retrying
   with the same ``Idempotency-Key`` after the window resets succeeds.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import main
import pytest
from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from google.cloud.storage import Bucket
from main import app
from src.auth.jwt_handler import get_current_user_id, verify_token
from src.core.rate_limit import limiter
from src.schemas.internal import UserSession
from src.services.erasure.models import ErasureMode, ErasureReport, ErasureStatus

# Infrastructure probes & FastAPI built-in docs endpoints intentionally unthrottled.
_EXEMPT_PROBE_PATHS: frozenset[str] = frozenset({
    "/health",
    "/api/health",
    "/health/startup",
    "/ready",
    "/api/ready",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """``main.app`` with App Check bypassed and slowapi rate limiting enabled."""
    async def _app_check_ok(_request) -> None:
        return None

    monkeypatch.setattr(main, "validate_app_check_token", _app_check_ok)
    monkeypatch.setattr(main.settings, "ENFORCE_EDGE_SECRET", False)
    monkeypatch.setattr(main.limiter, "enabled", True)
    limiter.reset()
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()
    limiter.reset()


def _as_registered(uid: str = "rate-limit-user") -> None:
    session = UserSession(
        uid=uid,
        email="user@example.com",
        is_authenticated=True,
        is_anonymous=False,
        claims={"name": "Mario Rossi", "auth_time": int(time.time()) - 30},
    )

    async def _verify(request: Request) -> UserSession:
        request.state.uid = uid
        return session

    async def _uid(request: Request) -> str:
        request.state.uid = uid
        return uid

    app.dependency_overrides[verify_token] = _verify
    app.dependency_overrides[get_current_user_id] = _uid


def test_every_non_probe_route_has_a_rate_limit() -> None:
    """Structural guard: adding a new REST route without ``@limiter.limit`` fails CI."""
    missing: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path in _EXEMPT_PROBE_PATHS:
            continue
        endpoint_key = f"{route.endpoint.__module__}.{route.endpoint.__name__}"
        has_limit = bool(
            limiter._route_limits.get(endpoint_key)
            or limiter._dynamic_route_limits.get(endpoint_key)
        )
        if not has_limit:
            methods = ",".join(sorted(route.methods or ()))
            missing.append(f"{methods} {route.path} ({endpoint_key})")

    assert missing == [], f"Routes missing @limiter.limit: {missing}"


def test_submit_testimonial_rate_limit_and_idempotency_never_caches_429(client: TestClient) -> None:
    """POST /api/content/testimonials is capped at 5/hour and 429 is never cached by IdempotencyMiddleware."""
    _as_registered("testimonial-user")
    fake_db = MagicMock()

    with patch("src.api.routes.content_routes.get_firestore_client", return_value=fake_db):
        for idx in range(5):
            resp = client.post(
                "/api/content/testimonials",
                json={"text": f"Ottima ristrutturazione numero {idx}!", "rating": 5},
                headers={"Idempotency-Key": f"test-key-{idx}"},
            )
            assert resp.status_code == 201, resp.text

        # 6th distinct submission hits the 5/hour cap; Idempotency-Key must NOT pin this 429.
        throttled = client.post(
            "/api/content/testimonials",
            json={"text": "Sesta recensione oltre il limite orario!", "rating": 5},
            headers={"Idempotency-Key": "retry-after-429-key"},
        )
        assert throttled.status_code == 429, throttled.text
        assert throttled.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
        assert int(throttled.headers["retry-after"]) >= 1

        # Once the window resets, retrying with the SAME Idempotency-Key succeeds.
        limiter.reset()
        retried = client.post(
            "/api/content/testimonials",
            json={"text": "Sesta recensione oltre il limite orario!", "rating": 5},
            headers={"Idempotency-Key": "retry-after-429-key"},
        )
        assert retried.status_code == 201, retried.text


def test_erase_my_account_rate_limit(client: TestClient) -> None:
    """DELETE /api/users/me is capped at 5/hour."""
    _as_registered("erasure-user")
    service = MagicMock()
    service.erase = AsyncMock(
        return_value=ErasureReport(
            uid="erasure-user", mode=ErasureMode.ACCOUNT_DELETION, status=ErasureStatus.COMPLETED
        )
    )

    with patch("src.api.routes.users_router.get_user_erasure_service", return_value=service):
        statuses = [client.delete("/api/users/me").status_code for _ in range(6)]

    assert statuses[:5] == [204] * 5
    assert statuses[5] == 429


def test_revoke_my_sessions_rate_limit(client: TestClient) -> None:
    """POST /api/users/me/sessions/revoke is capped at 10/hour."""
    _as_registered("revoke-user")
    gateway = MagicMock()
    gateway.revoke_refresh_tokens = AsyncMock(return_value=True)

    with patch("src.api.routes.users_router.FirebaseAuthGateway", return_value=gateway):
        statuses = [client.post("/api/users/me/sessions/revoke").status_code for _ in range(11)]

    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429


def test_update_file_metadata_rate_limit_without_request_param_collision(client: TestClient) -> None:
    """POST /api/update-file-metadata accepts JSON body and enforces 30/minute."""
    _as_registered("metadata-user")
    fake_doc = MagicMock(exists=True)
    fake_doc.to_dict.return_value = {"userId": "metadata-user"}
    fake_db = MagicMock()
    fake_db.collection.return_value.document.return_value.get.return_value = fake_doc

    fake_bucket = MagicMock(spec=Bucket)
    fake_blob = MagicMock()
    fake_blob.exists.return_value = True
    fake_blob.metadata = {}
    fake_bucket.blob.return_value = fake_blob

    payload = {
        "project_id": "proj-1",
        "file_path": "renders/proj-1/a.png",
        "room": "cucina",
    }
    with (
        patch("src.tools.project_storage.firestore.client", return_value=fake_db),
        patch("src.api.routes.update_metadata.get_storage_client", return_value=fake_bucket),
    ):
        statuses = [client.post("/api/update-file-metadata", json=payload).status_code for _ in range(31)]

    assert statuses[:30] == [200] * 30
    assert statuses[30] == 429


def test_internal_lifecycle_run_is_rate_limited_before_secret_verification(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /internal/lifecycle/run throttles repeated unauthenticated probes at 10/minute per PEER IP
    even when EDGE_PROXY_SECRET is unset and the caller rotates spoofed first XFF hops."""
    monkeypatch.setattr(main.settings, "LIFECYCLE_SECRET", "expected-secret-value")
    monkeypatch.setattr(main.settings, "EDGE_PROXY_SECRET", None)
    monkeypatch.setattr(main.settings, "EDGE_PROXY_SECRET_PREVIOUS", None)

    statuses = [
        client.post(
            "/internal/lifecycle/run",
            headers={
                "X-Lifecycle-Secret": "wrong-guess",
                "X-Forwarded-For": f"10.0.0.{idx}, 203.0.113.50",
            },
        ).status_code
        for idx in range(11)
    ]

    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


def test_rate_limit_handler_logs_route_template_not_raw_id(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """rate_limit_exception_handler logs the matched route template, never raw path IDs."""
    _as_registered("template-log-user")
    secret_passkey_id = "secret_credential_id_999"

    with (
        caplog.at_level(logging.WARNING, logger="main"),
        patch("src.api.routes.passkey._remove_passkey_sync", return_value=True),
    ):
        # DELETE /api/passkey/credentials/{passkey_id} is capped at 10/minute.
        for _ in range(11):
            resp = client.delete(f"/api/passkey/credentials/{secret_passkey_id}")

    assert resp.status_code == 429
    records = [r for r in caplog.records if getattr(r, "event", None) == "rate_limit_exceeded"]
    assert records
    assert getattr(records[-1], "path", None) == "/api/passkey/credentials/{passkey_id}"
    assert secret_passkey_id not in str(records[-1].__dict__)
