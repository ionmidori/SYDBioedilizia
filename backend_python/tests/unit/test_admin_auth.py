"""Single admin authorisation check (Phase 128)."""
import time

import pytest
from src.auth.admin import ensure_admin, has_admin_role, has_second_factor, require_admin
from src.core.config import settings
from src.core.exceptions import AdminRequiredError, AuthError, RecentLoginRequiredError
from src.core.trust_tiers import TIER_ACCOUNT, TIER_ATTESTED
from src.schemas.internal import UserSession


def _session(**overrides) -> UserSession:
    base = {"uid": "u1", "email": "a@b.it", "is_authenticated": True, "claims": {"role": "admin"}}
    base.update(overrides)
    return UserSession(**base)


def test_role_claim_decides():
    assert has_admin_role(_session())
    assert not has_admin_role(_session(claims={}))
    assert not has_admin_role(_session(claims={"role": "Admin"}))  # exact match only


def test_second_factor_claim():
    assert has_second_factor({"firebase": {"sign_in_second_factor": "totp"}})
    assert not has_second_factor({"firebase": {}})
    assert not has_second_factor({"firebase": "totp"})
    assert not has_second_factor({})


def test_admin_passes():
    session = _session()
    assert ensure_admin(session) is session


def test_non_admin_gets_403_admin_required():
    with pytest.raises(AdminRequiredError) as exc:
        ensure_admin(_session(claims={"role": "user"}))
    assert exc.value.status_code == 403
    assert exc.value.error_code == "ADMIN_REQUIRED"


@pytest.mark.parametrize("overrides", [{"is_authenticated": False}, {"is_anonymous": True}])
def test_unauthenticated_or_anonymous_admin_claim_is_refused(overrides):
    with pytest.raises(AuthError):
        ensure_admin(_session(**overrides))


def test_mfa_enforced_only_when_enabled(monkeypatch):
    from src.auth import admin as admin_module

    monkeypatch.setattr(admin_module.settings, "ADMIN_REQUIRE_MFA", True)
    with pytest.raises(AdminRequiredError):
        ensure_admin(_session())
    with_mfa = _session(claims={"role": "admin", "firebase": {"sign_in_second_factor": "totp"}})
    assert ensure_admin(with_mfa) is with_mfa


async def test_dependency_returns_the_session():
    session = _session()
    assert await require_admin(session) is session


def test_shared_role_check_also_requires_mfa_when_enabled(monkeypatch):
    """Legacy "owner or admin" routes use has_admin_role: it must not let a
    password-only admin bypass ADMIN_REQUIRE_MFA (security review, PR 1.1)."""
    from src.auth import admin as admin_module

    monkeypatch.setattr(admin_module.settings, "ADMIN_REQUIRE_MFA", True)
    assert not has_admin_role(_session())
    assert has_admin_role(_session(claims={"role": "admin", "firebase": {"sign_in_second_factor": "totp"}}))


# ── Admin without device attestation (iPhone: App Check fallback tier) ───────
# The admin's identity is the control that matters; without the device signal
# it must be a FRESH sign-in (Firebase "recent sign-in required" pattern). The
# check lives here, not on a URL prefix, so every admin power is covered:
# /api/admin/*, /api/v1/admin/storage and the "owner or admin" branches.

def _unattested(seconds_since_sign_in: int | None) -> UserSession:
    claims: dict = {"role": "admin"}
    if seconds_since_sign_in is not None:
        claims["auth_time"] = int(time.time()) - seconds_since_sign_in
    return _session(claims=claims, app_check_tier=TIER_ACCOUNT)


def test_unattested_admin_with_a_recent_sign_in_passes():
    session = _unattested(60)
    assert ensure_admin(session) is session
    assert has_admin_role(session)


@pytest.mark.parametrize("seconds", [None, settings.APP_CHECK_FALLBACK_ADMIN_MAX_AUTH_AGE_SECONDS + 60])
def test_unattested_admin_with_an_old_sign_in_must_sign_in_again(seconds):
    session = _unattested(seconds)
    with pytest.raises(RecentLoginRequiredError) as exc:
        ensure_admin(session)
    assert exc.value.status_code == 403
    assert exc.value.error_code == "RECENT_LOGIN_REQUIRED"
    assert exc.value.detail == {"reason": "recent_login_required"}
    assert not has_admin_role(session)  # "owner or admin" branches too


def test_attested_admin_is_not_asked_to_sign_in_again():
    old = int(time.time()) - 30 * 86400
    session = _session(claims={"role": "admin", "auth_time": old}, app_check_tier=TIER_ATTESTED)
    assert ensure_admin(session) is session
