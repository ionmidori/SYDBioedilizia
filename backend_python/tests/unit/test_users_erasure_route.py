"""DELETE /api/users/me — Art. 17 right to erasure, through UserErasureService."""
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import ErasureInProgressError
from src.schemas.internal import UserSession
from src.services.erasure.models import ErasureMode, ErasureReport, ErasureStatus


def _session(**claims) -> UserSession:
    return UserSession(uid="u1", is_authenticated=True, claims=claims)


@pytest.fixture()
def _auth(monkeypatch: pytest.MonkeyPatch):
    """A caller who signed in a minute ago (erasure needs a recent sign-in)."""
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: _session(auth_time=int(time.time()) - 60)
    yield
    app.dependency_overrides.clear()


async def _delete(erase: AsyncMock):
    service = MagicMock()
    service.erase = erase
    with patch("src.api.routes.users_router.get_user_erasure_service", return_value=service):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.delete("/api/users/me")


def _report(status: ErasureStatus) -> ErasureReport:
    return ErasureReport(uid="u1", mode=ErasureMode.ACCOUNT_DELETION, status=status)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_completed_erasure_is_204():
    erase = AsyncMock(return_value=_report(ErasureStatus.COMPLETED))

    resp = await _delete(erase)

    assert resp.status_code == 204
    erase.assert_awaited_once_with("u1", ErasureMode.ACCOUNT_DELETION, requested_by="self")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_unfinished_erasure_is_503_and_will_complete_on_its_own():
    resp = await _delete(AsyncMock(return_value=_report(ErasureStatus.FAILED)))

    assert resp.status_code == 503
    body = resp.json()
    assert body["error_code"] == "GDPR_ERASURE_PENDING"
    assert "automaticamente" in body["message"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_a_second_request_while_erasing_is_409():
    resp = await _delete(AsyncMock(side_effect=ErasureInProgressError()))

    assert resp.status_code == 409
    assert resp.json()["error_code"] == "GDPR_ERASURE_IN_PROGRESS"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({"auth_time": int(time.time()) - 86_400}, id="signed-in-a-day-ago"),
        pytest.param({}, id="no-auth-time"),
    ],
)
async def test_erasure_without_a_recent_sign_in_is_refused_and_erases_nothing(monkeypatch, claims):
    """SYD-SEC-05: an ID token keeps working for days through refreshes, so a stolen
    one must not be enough to delete the account for good (Firebase "recent sign-in
    required"). Asked even with App Check: attestation does not prove the person."""
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: _session(**claims)
    try:
        erase = AsyncMock(return_value=_report(ErasureStatus.COMPLETED))
        resp = await _delete(erase)
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 403
    body = resp.json()
    # Its own code, not an App Check failure; `reason` stays for older clients.
    assert body["error_code"] == "RECENT_LOGIN_REQUIRED"
    assert body["detail"]["reason"] == "recent_login_required"
    erase.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_guest_can_erase_its_data_without_a_recent_sign_in(monkeypatch):
    """A guest's `auth_time` never moves and signing in again makes a new uid:
    the step-up would lock its data out of erasure (Art. 17) for good."""
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: UserSession(
        uid="u1", is_authenticated=True, is_anonymous=True, claims={"auth_time": int(time.time()) - 86_400}
    )
    try:
        erase = AsyncMock(return_value=_report(ErasureStatus.COMPLETED))
        resp = await _delete(erase)
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 204
    erase.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_erasure_window_is_its_own_not_the_admin_one(monkeypatch):
    """Relaxing the admin window (iPhone admins) must not weaken the erasure."""
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    monkeypatch.setattr(settings, "APP_CHECK_FALLBACK_ADMIN_MAX_AUTH_AGE_SECONDS", 86_400)
    monkeypatch.setattr(settings, "ERASURE_MAX_AUTH_AGE_SECONDS", 900)
    app.dependency_overrides[verify_token] = lambda: _session(auth_time=int(time.time()) - 3_600)
    try:
        erase = AsyncMock(return_value=_report(ErasureStatus.COMPLETED))
        resp = await _delete(erase)
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 403
    erase.assert_not_awaited()
