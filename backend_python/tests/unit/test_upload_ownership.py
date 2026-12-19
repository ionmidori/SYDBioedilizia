"""
M1 (security audit 2026-10-03): /api/upload/image must not attach files to a
project owned by another user (files, prompt-injection content, cover swap).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.exceptions import PermissionDenied, ResourceNotFound
from src.core.rate_limit import limiter
from src.repositories.conversation_repository import ConversationRepository
from src.schemas.internal import UserSession
from src.tools.quota import QuotaDecision, QuotaReservation
from src.utils.datetime_utils import utc_now

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _repo_with_owner(owner: str | None) -> ConversationRepository:
    doc = MagicMock(exists=owner is not None)
    doc.to_dict.return_value = {"userId": owner}
    db = MagicMock()
    db.collection.return_value.document.return_value.get = AsyncMock(return_value=doc)
    repo = ConversationRepository()
    repo._get_async_db = MagicMock(return_value=db)  # type: ignore[method-assign]
    repo.save_file_metadata = AsyncMock()  # type: ignore[method-assign]
    return repo


@pytest.fixture()
def _auth(monkeypatch: pytest.MonkeyPatch):
    # The middleware reads its module-level copy of the flag, not settings:
    # patching settings left App Check on, and the 403 below came from it.
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid="attacker-uid", is_authenticated=True)
    yield
    app.dependency_overrides.clear()


async def _upload(repo: ConversationRepository, quota_check: AsyncMock | None = None):
    quota_check = quota_check or AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 5, utc_now()), utc_now()))
    with patch("src.api.routes.upload.get_conversation_repository", return_value=repo), \
         patch("src.api.routes.upload.reserve_quota", new=quota_check), \
         patch("src.api.routes.upload.release_quota", new=AsyncMock()), \
         patch("src.api.routes.upload._firebase_upload", return_value=("https://signed", None)) as up:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/upload/image",
                data={"session_id": "victim-session"},
                files={"file": ("a.png", _PNG, "image/png")},
            )
    return resp, up


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_upload_to_foreign_session_is_rejected():
    repo = _repo_with_owner("victim-uid")
    resp, up = await _upload(repo)
    assert resp.status_code == 403
    up.assert_not_called()
    repo.save_file_metadata.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", [None, "attacker-uid"])
async def test_access_allowed_for_new_or_own_session(owner):
    await _repo_with_owner(owner).assert_session_access("sess", "attacker-uid")  # no raise


@pytest.mark.asyncio
async def test_a_guest_placeholder_session_is_not_shared():
    """A guest's chat reaches an account only through the guest claim, with proof."""
    with pytest.raises(PermissionDenied):
        await _repo_with_owner("guest_abcdefgh").assert_session_access("sess", "attacker-uid")


# ── SYD-SEC-02: uploads go to an existing chat, with the caller's tier and a rate limit ──

def _as(user: UserSession) -> None:
    app.dependency_overrides[verify_token] = lambda: user


_REGISTERED = UserSession(uid="attacker-uid", is_authenticated=True)
_GUEST = UserSession(uid="attacker-uid", is_authenticated=True, is_anonymous=True)


@pytest.mark.asyncio
async def test_a_missing_session_is_not_found_when_it_must_exist():
    with pytest.raises(ResourceNotFound):
        await _repo_with_owner(None).assert_session_access("sess", "attacker-uid", require_existing=True)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_a_registered_user_cannot_upload_to_a_chat_that_does_not_exist():
    # Their chat id comes from GET /api/me/chat, which creates the session.
    _as(_REGISTERED)
    repo = _repo_with_owner(None)
    resp, up = await _upload(repo)

    assert resp.status_code == 404
    up.assert_not_called()
    repo.save_file_metadata.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_a_guest_may_upload_before_the_first_message_creates_the_chat():
    _as(_GUEST)
    quota_check = AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 4, utc_now()), utc_now()))
    resp, up = await _upload(_repo_with_owner(None), quota_check)

    assert resp.status_code == 200
    up.assert_called_once()
    assert quota_check.await_args.kwargs == {"is_anonymous": True, "network": None}


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_a_registered_upload_is_metered_in_the_registered_tier():
    _as(_REGISTERED)
    quota_check = AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 4, utc_now()), utc_now()))
    resp, _ = await _upload(_repo_with_owner("attacker-uid"), quota_check)

    assert resp.status_code == 200
    assert quota_check.await_args.kwargs == {"is_anonymous": False, "network": None}


def test_every_upload_route_has_a_rate_limit():
    for route in ("upload_image", "upload_document", "upload_video"):
        assert limiter._route_limits.get(f"src.api.routes.upload.{route}"), route


@pytest.mark.asyncio
@pytest.mark.usefixtures("_auth")
async def test_the_twenty_first_photo_in_a_minute_is_refused():
    _as(_REGISTERED)
    repo = _repo_with_owner("attacker-uid")
    statuses = [(await _upload(repo))[0].status_code for _ in range(21)]

    assert statuses[:20] == [200] * 20
    assert statuses[20] == 429
