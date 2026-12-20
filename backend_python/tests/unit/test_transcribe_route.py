"""Unit/route tests for POST /api/transcribe (auth, guest network, quota, magic bytes, rate limit, GDPR)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import main
import pytest
from fastapi.testclient import TestClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import TranscriptionServiceError, TranscriptionTimeoutError
from src.core.trust_tiers import TIER_ACCOUNT
from src.schemas.internal import UserSession
from src.services.transcription_service import TranscriptionResult
from src.tools.quota import (
    GuestNetworkQuotaExceeded,
    QuotaDecision,
    QuotaExceededError,
    QuotaReservation,
)
from src.utils.datetime_utils import utc_now

VALID_WEBM = b"\x1a\x45\xdf\xa3" + b"\x01" * 64
VALID_MP4 = b"\x00\x00\x00\x1cftypM4A \x00\x00\x00\x00" + b"\x02" * 64


async def _app_check_ok(_request) -> None:
    return None


def _fake_reservation() -> QuotaReservation:
    now = utc_now()
    return QuotaReservation(
        decision=QuotaDecision(True, 99, now + timedelta(hours=24)),
        window_start=now,
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """main.app with App Check passing and slowapi rate limiter off by default."""
    monkeypatch.setattr(main, "validate_app_check_token", _app_check_ok)
    monkeypatch.setattr(main.limiter, "enabled", False)
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _override_user(*, uid: str = "registered-user-0123456789", is_anonymous: bool = False) -> None:
    async def _user() -> UserSession:
        return UserSession(
            uid=uid,
            email=None if is_anonymous else "cliente@example.com",
            is_authenticated=not is_anonymous,
            is_anonymous=is_anonymous,
        )

    app.dependency_overrides[verify_token] = _user


def test_transcribe_happy_path_returns_200_and_golden_schema(client: TestClient) -> None:
    _override_user()
    reservation = _fake_reservation()

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)) as mock_reserve,
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch(
            "src.api.routes.transcribe.transcribe_audio",
            new=AsyncMock(return_value=TranscriptionResult(text="Rifare il bagno", duration_ms=420, language="it-IT")),
        ) as mock_transcribe,
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm;codecs=opus")},
        )

    assert response.status_code == 200, response.text
    assert response.json() == {"text": "Rifare il bagno", "duration_ms": 420, "language": "it-IT"}
    assert set(response.json().keys()) == {"text", "duration_ms", "language"}
    assert len(response.headers["x-request-id"]) >= 16
    assert "no-store" in response.headers["cache-control"]
    mock_reserve.assert_awaited_once()
    assert mock_reserve.await_args.args[:2] == ("registered-user-0123456789", "transcribe_audio")
    assert mock_reserve.await_args.kwargs["is_anonymous"] is False
    mock_release.assert_not_awaited()
    mock_transcribe.assert_awaited_once_with(VALID_WEBM, "audio/webm")


def test_transcribe_requires_auth_returns_401_envelope(client: TestClient) -> None:
    response = client.post(
        "/api/transcribe",
        files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
    )

    assert response.status_code == 401
    body = response.json()
    assert body["error_code"] == "AUTH_MISSING"
    assert body["request_id"] == response.headers["x-request-id"]


def test_transcribe_guest_allowed_and_counted_against_guest_network(client: TestClient) -> None:
    _override_user(uid="guest-uid-0123456789abcdef", is_anonymous=True)
    reservation = _fake_reservation()

    with (
        patch("src.api.routes.transcribe.request_guest_network_key", return_value="net_abcdef0123456789"),
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)) as mock_reserve,
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch(
            "src.api.routes.transcribe.transcribe_audio",
            new=AsyncMock(return_value=TranscriptionResult(text="Preventivo cucina", duration_ms=310, language="it-IT")),
        ),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.m4a", VALID_MP4, "audio/mp4")},
        )

    assert response.status_code == 200
    assert response.json()["text"] == "Preventivo cucina"
    mock_reserve.assert_awaited_once_with(
        "guest-uid-0123456789abcdef",
        "transcribe_audio",
        is_anonymous=True,
        network="net_abcdef0123456789",
    )
    mock_release.assert_not_awaited()


def test_transcribe_guest_network_quota_exceeded_returns_429(client: TestClient) -> None:
    _override_user(uid="guest-uid-0123456789abcdef", is_anonymous=True)
    reset_at = utc_now() + timedelta(hours=3)

    with patch(
        "src.api.routes.transcribe.reserve_quota",
        new=AsyncMock(side_effect=GuestNetworkQuotaExceeded("transcribe_audio", reset_at)),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 429
    body = response.json()
    assert body["error_code"] == "QUOTA_EXCEEDED"
    assert "account gratuito" in body["message"]
    assert "retry-after" in response.headers


def test_transcribe_rejects_invalid_mime_and_releases_quota(client: TestClient) -> None:
    _override_user()
    reservation = _fake_reservation()

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch("src.api.routes.transcribe.transcribe_audio", new=AsyncMock()) as mock_transcribe,
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("exploit.webm", b"MZ\x90\x00" + b"\x00" * 40, "audio/webm")},
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "AUDIO_INVALID_FORMAT"
    mock_release.assert_awaited_once_with("registered-user-0123456789", "transcribe_audio", reservation)
    mock_transcribe.assert_not_awaited()


def test_transcribe_rejects_oversized_content_length_fast(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _override_user()
    monkeypatch.setattr(settings, "TRANSCRIBE_MAX_BYTES", 65536)

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock()) as mock_reserve,
        patch("src.api.routes.transcribe.transcribe_audio", new=AsyncMock()) as mock_transcribe,
    ):
        response = client.post(
            "/api/transcribe",
            headers={"content-length": str(65536 * 2 + 1)},
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 413
    assert response.json()["error_code"] == "AUDIO_TOO_LARGE"
    mock_reserve.assert_not_awaited()
    mock_transcribe.assert_not_awaited()


def test_transcribe_rejects_oversized_stream_during_chunked_read_and_releases_quota(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _override_user()
    monkeypatch.setattr(settings, "TRANSCRIBE_MAX_BYTES", 1024)
    reservation = _fake_reservation()
    oversized_webm = b"\x1a\x45\xdf\xa3" + b"\x01" * 1500

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch("src.api.routes.transcribe.transcribe_audio", new=AsyncMock()) as mock_transcribe,
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", oversized_webm, "audio/webm")},
        )

    assert response.status_code == 413
    assert response.json()["error_code"] == "AUDIO_TOO_LARGE"
    mock_release.assert_awaited_once_with("registered-user-0123456789", "transcribe_audio", reservation)
    mock_transcribe.assert_not_awaited()


def test_transcribe_timeout_returns_504_and_releases_quota(client: TestClient) -> None:
    _override_user()
    reservation = _fake_reservation()

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch(
            "src.api.routes.transcribe.transcribe_audio",
            new=AsyncMock(side_effect=TranscriptionTimeoutError()),
        ),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 504
    assert response.json()["error_code"] == "TRANSCRIPTION_TIMEOUT"
    mock_release.assert_awaited_once_with("registered-user-0123456789", "transcribe_audio", reservation)


def test_transcribe_service_error_returns_502_and_releases_quota(client: TestClient) -> None:
    _override_user()
    reservation = _fake_reservation()

    with (
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()) as mock_release,
        patch(
            "src.api.routes.transcribe.transcribe_audio",
            new=AsyncMock(side_effect=TranscriptionServiceError()),
        ),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 502
    assert response.json()["error_code"] == "TRANSCRIPTION_FAILED"
    mock_release.assert_awaited_once_with("registered-user-0123456789", "transcribe_audio", reservation)


def test_transcribe_quota_exceeded_returns_429_with_retry_after(client: TestClient) -> None:
    _override_user()
    reset_at = utc_now() + timedelta(hours=2)

    with patch(
        "src.api.routes.transcribe.reserve_quota",
        new=AsyncMock(side_effect=QuotaExceededError("transcribe_audio", reset_at)),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 429
    body = response.json()
    assert body["error_code"] == "QUOTA_EXCEEDED"
    assert "dettature vocali" in body["message"]
    assert "retry-after" in response.headers


def test_transcribe_rate_limit_and_unattested_extra_charge(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _override_user(uid="iphone-user-0123456789abcd")
    reservation = _fake_reservation()

    async def _unattested_account(request) -> None:
        request.state.app_check_tier = TIER_ACCOUNT

    monkeypatch.setattr(main, "validate_app_check_token", _unattested_account)
    monkeypatch.setattr(main.limiter, "enabled", True)
    main.limiter.reset()

    try:
        with (
            patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
            patch("src.api.routes.transcribe.release_quota", new=AsyncMock()),
            patch(
                "src.api.routes.transcribe.transcribe_audio",
                new=AsyncMock(return_value=TranscriptionResult(text="Ok", duration_ms=100, language="it-IT")),
            ),
        ):
            # Limit is 20/minute; TIER_ACCOUNT pays `APP_CHECK_FALLBACK_CHAT_EXTRA_COST` (2) extra hits
            # via `charge_unattested`, capping unattested callers at 10/minute (11th request -> 429).
            statuses = [
                client.post(
                    "/api/transcribe",
                    files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
                ).status_code
                for _ in range(11)
            ]
    finally:
        main.limiter.reset()

    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429


def test_transcribe_never_logs_transcript_text(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    _override_user()
    reservation = _fake_reservation()
    secret_transcript = "IBAN IT60X0542811101000000123456 citofono Rossi"

    with (
        caplog.at_level(logging.DEBUG),
        patch("src.api.routes.transcribe.reserve_quota", new=AsyncMock(return_value=reservation)),
        patch("src.api.routes.transcribe.release_quota", new=AsyncMock()),
        patch(
            "src.api.routes.transcribe.transcribe_audio",
            new=AsyncMock(return_value=TranscriptionResult(text=secret_transcript, duration_ms=250, language="it-IT")),
        ),
    ):
        response = client.post(
            "/api/transcribe",
            files={"file": ("voice.webm", VALID_WEBM, "audio/webm")},
        )

    assert response.status_code == 200
    assert response.json()["text"] == secret_transcript
    for record in caplog.records:
        assert "IT60X0542811101000000123456" not in record.getMessage()
        assert secret_transcript not in record.getMessage()
        for value in record.__dict__.values():
            assert "IT60X0542811101000000123456" not in str(value)
            assert secret_transcript not in str(value)
