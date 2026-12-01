"""
Admin authorisation — the single source of truth for "is this caller an admin".

Admins are Firebase users with the custom claim `role=admin` (set with
`scripts/set_admin_claim.py`). The Next.js `/admin` area only hides UI; every
admin capability is enforced here, server-side.

With `ADMIN_REQUIRE_MFA=true` the ID token must also prove a second factor
(`firebase.sign_in_second_factor`, set by Identity Platform MFA).
"""
from __future__ import annotations

from typing import Any

from fastapi import Depends
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import AdminRequiredError, AppCheckError, AuthError
from src.core.trust_tiers import is_attested, signed_in_recently
from src.schemas.internal import UserSession

ADMIN_ROLE = "admin"


def _role_claim_is_admin(user_session: UserSession) -> bool:
    return user_session.claims.get("role") == ADMIN_ROLE


def has_second_factor(claims: dict[str, Any]) -> bool:
    firebase_claims = claims.get("firebase")
    if not isinstance(firebase_claims, dict):
        return False
    return bool(firebase_claims.get("sign_in_second_factor"))


def _mfa_satisfied(user_session: UserSession) -> bool:
    return not settings.ADMIN_REQUIRE_MFA or has_second_factor(user_session.claims)


def _fresh_enough(user_session: UserSession) -> bool:
    """Admin powers without device attestation need a recent sign-in (step-up).

    The App Check fallback (iPhone: reCAPTCHA failing) admits a strong account
    without the device signal; for admin powers the identity must then be
    fresh, the Firebase "recent sign-in required" pattern.
    """
    return is_attested(user_session.app_check_tier) or signed_in_recently(user_session.claims)


def has_admin_role(user_session: UserSession) -> bool:
    """True only if the session may exercise admin powers.

    Used by every "owner or admin" check, so it must apply the SAME policy as
    `require_admin` — including MFA when `ADMIN_REQUIRE_MFA` is on. Checking
    the role claim alone would let a password-only admin session bypass MFA
    on the legacy routes (approve, PATCH, batch decide, admin storage).
    """
    return _role_claim_is_admin(user_session) and _mfa_satisfied(user_session) and _fresh_enough(user_session)


def ensure_admin(user_session: UserSession) -> UserSession:
    """Raise unless the session is a (non-anonymous) admin, with MFA if required."""
    if not user_session.is_authenticated or user_session.is_anonymous:
        raise AuthError("Authentication required.")
    if not _role_claim_is_admin(user_session):
        raise AdminRequiredError()
    if not _mfa_satisfied(user_session):
        raise AdminRequiredError("Multi-factor authentication is required for admin actions.")
    if not _fresh_enough(user_session):
        # Same error the App Check middleware uses: the client asks for a new sign-in.
        raise AppCheckError("Recent sign-in required", detail={"reason": "recent_login_required"})
    return user_session


async def require_admin(user_session: UserSession = Depends(verify_token)) -> UserSession:
    """FastAPI dependency for every `/api/admin/*` route."""
    return ensure_admin(user_session)
