"""Events of the App Check verification: closed fields, no address, same answers to the client."""
import logging
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Request
from google.auth.exceptions import TransportError
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError
from src.core.exceptions import AppCheckError
from src.middleware import app_check

IP = "203.0.113.7"
CLAIMS = {"sub": "1:1:web:site", "app_id": "1:1:web:site"}


@pytest.fixture(autouse=True)
def _strict(monkeypatch, caplog):
    monkeypatch.setattr(app_check, "ENABLE_APP_CHECK", True)
    monkeypatch.setattr(app_check.settings, "APP_CHECK_ALLOWED_APP_IDS", [])
    monkeypatch.setattr(app_check, "init_firebase", lambda: None)
    caplog.set_level(logging.DEBUG)


def _request(token: str | None = "token", **headers: str) -> Request:
    raw = [(b"x-firebase-appcheck", token.encode())] if token else []
    raw += [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()]
    return Request({
        "type": "http", "method": "POST", "path": "/chat/stream", "headers": raw, "state": {},
        "client": (IP, 4711),
    })


def _verify(**kwargs) -> MagicMock:
    return patch.object(app_check.app_check, "verify_token", **kwargs)


async def _refused(request: Request) -> AppCheckError:
    with pytest.raises(AppCheckError) as refused:
        await app_check.validate_app_check_token(request)
    return refused.value


def _events(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str | None]]:
    return [(r.event, getattr(r, "reason", None)) for r in caplog.records if hasattr(r, "event")]


async def test_verification_runs_off_the_event_loop():
    threads: list[int] = []
    with _verify(side_effect=lambda _token: threads.append(threading.get_ident()) or CLAIMS):
        assert await app_check.validate_app_check_token(_request()) == CLAIMS
    assert len(threads) == 1 and threads[0] != threading.get_ident()


@pytest.mark.parametrize("error", [PyJWKClientError("no such kid"), ValueError("expired")])
async def test_unknown_key_is_invalid(caplog, error):
    with _verify(side_effect=error):
        refused = await _refused(_request())
    assert _events(caplog) == [("app_check_invalid", "invalid")]
    assert refused.status_code == 403 and refused.detail == {"reason": "verification_failed"}


@pytest.mark.parametrize("error", [PyJWKClientConnectionError("down"), TransportError("down")])
async def test_key_fetch_failure_has_its_own_event(caplog, error):
    with _verify(side_effect=error):
        refused = await _refused(_request())
    assert _events(caplog) == [("app_check_keys_unavailable", None)]
    assert refused.detail == {"reason": "verification_failed"}  # the client reads the same answer


async def test_token_of_another_app_is_refused(caplog, monkeypatch):
    monkeypatch.setattr(app_check.settings, "APP_CHECK_ALLOWED_APP_IDS", ["1:1:web:other"])
    request = _request()
    with _verify(return_value=CLAIMS):
        refused = await _refused(request)
    assert _events(caplog) == [("app_check_invalid", "wrong_app")]
    assert refused.detail == {"reason": "verification_failed"}
    assert not hasattr(request.state, "app_check_tier")


@pytest.mark.parametrize("allowed", [[], ["1:1:web:site"]])
async def test_token_of_the_site_is_accepted(caplog, monkeypatch, allowed):
    monkeypatch.setattr(app_check.settings, "APP_CHECK_ALLOWED_APP_IDS", allowed)
    with _verify(return_value=CLAIMS):
        assert await app_check.validate_app_check_token(_request()) == CLAIMS
    assert _events(caplog) == []


async def test_monitoring_mode_logs_and_never_refuses(caplog, monkeypatch):
    monkeypatch.setattr(app_check, "ENABLE_APP_CHECK", False)
    with _verify(side_effect=ValueError("expired")):
        assert await app_check.validate_app_check_token(_request()) is None
    assert _events(caplog) == [("app_check_invalid", "invalid")]


async def test_no_ip_in_any_log_line(caplog):
    with _verify(return_value=CLAIMS):
        await app_check.validate_app_check_token(_request())
    with _verify(side_effect=ValueError("expired")):
        await _refused(_request())
    await _refused(_request(token=None))
    assert caplog.records
    assert IP not in caplog.text and all(IP not in str(r.__dict__) for r in caplog.records)


async def test_client_header_cannot_forge_an_event(caplog):
    forged = '"event":"app_check_invalid"\n'
    with patch.object(app_check, "_verified_identity", AsyncMock(return_value=None)):
        await _refused(_request(token=None, x_appcheck_error=forged))
    assert _events(caplog) == [("app_check_missing", None)]
