"""Trust tiers when the browser has no App Check token.

reCAPTCHA v3 scores Safari on iPhone low (firebase-js-sdk #9135, iOS 26 frozen
User-Agent): the token exchange answers 403, the SDK stops asking for a day and
every call goes out without a token. Device attestation is a layer on top of
identity, not a replacement (Firebase App Check docs), so a request without it
is placed in a tier by the identity it carries:

- strong account (verified email AND a linked Google or Apple identity, however
  it signed in — a passkey too): every route, at a reduced chat rate; admin
  powers only after a recent sign-in (src/auth/admin.py, tests in
  test_admin_auth.py);
- other signed-in accounts (password only, passkey on a throwaway account):
  their own dashboard reads;
- anonymous guest: only the claim ticket that lets the login start;
- no or invalid ID token, or a forged App Check token: refused.
"""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Request
from src.core.exceptions import AppCheckError
from src.middleware import app_check


def _token(uid: str, provider: str, identities: dict, email_verified: bool | None = True) -> dict:
    decoded = {"uid": uid, "aud": "proj", "firebase": {"sign_in_provider": provider, "identities": identities}}
    if email_verified is not None:
        decoded["email_verified"] = email_verified
    return decoded


GOOGLE = _token("u1", "google.com", {"google.com": ["1"], "email": ["a@gmail.com"]})
APPLE = _token("u2", "apple.com", {"apple.com": ["2"], "email": ["x@privaterelay.appleid.com"]})
# Passkey sign-in mints a custom token: strong only for an account that has Google/Apple.
PASSKEY_ON_GOOGLE = _token("u3", "custom", {"google.com": ["3"], "email": ["b@gmail.com"]})
PASSKEY_ON_THROWAWAY = _token("u5", "custom", {}, email_verified=None)
# Verified through a mailbox link: as cheap as a throwaway mailbox.
VERIFIED_PASSWORD = _token("u6", "password", {"email": ["c@mail.example"]})
UNVERIFIED_PASSWORD = _token("u4", "password", {"email": ["d@mail.example"]}, email_verified=False)
ANONYMOUS = {"uid": "a1", "aud": "proj", "firebase": {"sign_in_provider": "anonymous"}}


@pytest.fixture(autouse=True)
def _strict(monkeypatch):
    monkeypatch.setattr(app_check, "ENABLE_APP_CHECK", True)
    monkeypatch.setattr(app_check.settings, "GOOGLE_CLOUD_PROJECT", "proj")
    # No Firebase credentials in CI: the SDK init is not what these tests exercise.
    monkeypatch.setattr(app_check, "init_firebase", lambda: None)


def _request(method: str, path: str, bearer: str | None = "tok") -> Request:
    headers = [(b"authorization", f"Bearer {bearer}".encode())] if bearer else []
    return Request({"type": "http", "method": method, "path": path, "headers": headers, "state": {}})


def _verified(decoded):
    return patch.object(app_check, "_verify_id_token_cached", AsyncMock(return_value=decoded))


CHATBOT_ROUTES = [
    ("POST", "/chat/stream"),
    ("POST", "/api/upload/image"),
    ("POST", "/api/projects/abc/rooms"),
    ("POST", "/api/quote/abc/submit"),
    ("GET", "/api/projects"),
    ("GET", "/api/reports/gallery"),
    ("PATCH", "/api/projects/abc/details"),
    ("GET", "/api/me/chat"),
]


@pytest.mark.parametrize(
    "decoded", [GOOGLE, APPLE, PASSKEY_ON_GOOGLE], ids=["google", "apple", "passkey-on-google"]
)
@pytest.mark.parametrize(("method", "path"), CHATBOT_ROUTES)
async def test_a_strong_account_uses_the_whole_app_without_app_check(decoded, method, path):
    req = _request(method, path)
    with _verified(decoded):
        assert await app_check.validate_app_check_token(req) is None
    assert req.state.app_check_tier == app_check.TIER_ACCOUNT


async def test_an_attested_request_is_marked_attested():
    req = Request({
        "type": "http", "method": "POST", "path": "/chat/stream", "state": {},
        "headers": [(b"x-firebase-appcheck", b"good")],
    })
    with patch.object(app_check.app_check, "verify_token", return_value={"sub": "app"}):
        assert await app_check.validate_app_check_token(req) == {"sub": "app"}
    assert req.state.app_check_tier == app_check.TIER_ATTESTED


@pytest.mark.parametrize("path", ["/api/admin/quotes", "/api/admin/portfolio"])
async def test_admin_paths_pass_the_middleware_and_are_left_to_ensure_admin(path):
    """The step-up is enforced by ensure_admin on every admin power, not by URL here."""
    req = _request("GET", path)
    with _verified(GOOGLE):
        assert await app_check.validate_app_check_token(req) is None
    assert req.state.app_check_tier == app_check.TIER_ACCOUNT


@pytest.mark.parametrize(
    "decoded", [PASSKEY_ON_THROWAWAY, VERIFIED_PASSWORD], ids=["passkey-throwaway", "verified-password"]
)
async def test_cheap_identities_do_not_get_the_account_tier(decoded):
    with _verified(decoded), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("POST", "/chat/stream"))


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/projects/0a1b2c3d-1111-2222-3333-444455556666"),
        ("GET", "/api/quote/user/u1"),
        ("GET", "/api/quote/0a1b2c3d-1111-2222-3333-444455556666"),
        ("GET", "/api/quote/0a1b2c3d-1111-2222-3333-444455556666/pdf"),
        ("GET", "/api/quote/0a1b2c3d-1111-2222-3333-444455556666/history"),
        ("POST", "/api/guest-claim"),
        ("GET", "/api/me/chat"),
        ("GET", "/api/me/chats"),
        ("GET", "/api/passkey/credentials"),
        ("DELETE", "/api/passkey/credentials/AbC_123-x"),
    ],
)
async def test_an_unverified_account_still_reads_its_dashboard(method, path):
    with _verified(UNVERIFIED_PASSWORD):
        assert await app_check.validate_app_check_token(_request(method, path)) is None


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/chat/stream"), ("POST", "/api/upload/image"), ("POST", "/api/passkey/register/options"),
    ("DELETE", "/api/passkey/credentials"), ("DELETE", "/api/users/me"),
    ("POST", "/api/me/chats"), ("POST", "/api/me/chats/abc/open"),
])
async def test_an_unverified_account_gets_nothing_more(method, path):
    """An email/password account is as cheap to make as a guest until the email is verified."""
    with _verified(UNVERIFIED_PASSWORD), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request(method, path))


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/chat/stream"), ("GET", "/api/quote/abc"), ("POST", "/api/guest-claim"), ("GET", "/api/me/chat"),
     ("GET", "/api/passkey/credentials"), ("DELETE", "/api/passkey/credentials/abc")],
)
async def test_an_anonymous_guest_gets_no_fallback(method, path):
    with _verified(ANONYMOUS), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request(method, path))


async def test_a_guest_gets_its_claim_ticket_without_app_check():
    """Without the ticket the guest's login cannot start on those devices."""
    with _verified(ANONYMOUS):
        assert await app_check.validate_app_check_token(_request("POST", "/api/guest-claim/ticket")) is None


async def test_the_claim_ticket_still_needs_a_verified_token():
    failing = AsyncMock(side_effect=ValueError("bad token"))
    with patch.object(app_check, "_verify_id_token_cached", failing), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("POST", "/api/guest-claim/ticket"))


async def test_no_bearer_gets_no_fallback():
    with pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("POST", "/chat/stream", bearer=None))


async def test_invalid_id_token_gets_no_fallback():
    failing = AsyncMock(side_effect=ValueError("bad token"))
    with patch.object(app_check, "_verify_id_token_cached", failing), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("POST", "/chat/stream"))


async def test_wrong_audience_gets_no_fallback():
    with _verified({**GOOGLE, "aud": "other"}), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("POST", "/chat/stream"))


async def test_invalid_app_check_token_is_not_rescued():
    """The fallback covers a MISSING token only: a forged or expired one is still rejected."""
    req = Request({
        "type": "http", "method": "POST", "path": "/chat/stream", "state": {},
        "headers": [(b"authorization", b"Bearer tok"), (b"x-firebase-appcheck", b"forged")],
    })
    with _verified(GOOGLE), patch.object(app_check.app_check, "verify_token", side_effect=ValueError), \
            patch.object(app_check, "init_firebase"), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(req)


OWN_DATA_READS = ["/api/projects/abc/rooms", "/api/projects/abc/files", "/api/projects/abc/messages"]


def _request_with_app_check(path: str) -> Request:
    return Request({
        "type": "http", "method": "GET", "path": path, "state": {},
        "headers": [(b"authorization", b"Bearer tok"), (b"x-firebase-appcheck", b"token")],
    })


@pytest.mark.parametrize("path", OWN_DATA_READS)
@pytest.mark.parametrize(
    ("decoded", "tier"),
    [(GOOGLE, app_check.TIER_ACCOUNT), (UNVERIFIED_PASSWORD, app_check.TIER_WEAK_ACCOUNT)],
    ids=["strong", "weak"],
)
async def test_an_account_reads_its_own_data_without_app_check(decoded, tier, path):
    req = _request("GET", path)
    with _verified(decoded):
        assert await app_check.validate_app_check_token(req) is None
    assert req.state.app_check_tier == tier


@pytest.mark.parametrize("path", OWN_DATA_READS)
async def test_a_guest_does_not_read_its_data_without_app_check(path):
    with _verified(ANONYMOUS), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request("GET", path))


@pytest.mark.parametrize("path", OWN_DATA_READS)
@pytest.mark.parametrize("decoded", [GOOGLE, UNVERIFIED_PASSWORD], ids=["strong", "weak"])
async def test_an_invalid_token_is_refused_on_own_data_too(decoded, path):
    with _verified(decoded), patch.object(app_check.app_check, "verify_token", side_effect=ValueError), \
            pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request_with_app_check(path))


@pytest.mark.parametrize("path", OWN_DATA_READS)
async def test_a_guest_with_a_valid_token_reads_its_data(path):
    """The site tells a new chat (404) from a refused listener (200) with this read."""
    req = _request_with_app_check(path)
    with _verified(ANONYMOUS), patch.object(app_check.app_check, "verify_token", return_value={"sub": "app"}):
        assert await app_check.validate_app_check_token(req) == {"sub": "app"}
    assert req.state.app_check_tier == app_check.TIER_ATTESTED


@pytest.mark.parametrize(("method", "path"), [
    *(("POST", path) for path in OWN_DATA_READS),
    ("PATCH", "/api/projects/abc/files/f1"), ("DELETE", "/api/projects/abc/files/f1"),
    ("PATCH", "/api/projects/abc/rooms/r1"), ("GET", "/api/projects/abc/rooms/r1/sheet"),
])
async def test_a_weak_account_gets_only_those_reads_of_a_project(method, path):
    with _verified(UNVERIFIED_PASSWORD), pytest.raises(AppCheckError):
        await app_check.validate_app_check_token(_request(method, path))
