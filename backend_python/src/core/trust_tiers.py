"""Trust tiers of a request, decided by the App Check middleware.

Device attestation (App Check) is a layer on top of identity. When the browser
cannot attest (iPhone: reCAPTCHA low scores or timeouts), the middleware
places the request in a tier by the identity it carries and leaves the tier on
`request.state.app_check_tier`; `verify_token` copies it into the UserSession
so authorisation checks (src/auth/admin.py) and rate limits can use it.
"""
from __future__ import annotations

import time
from typing import Any

from src.core.config import settings

TIER_ATTESTED = "attested"
"""Valid App Check token."""
TIER_ACCOUNT = "account"
"""No token, strong identity (verified email + linked Google/Apple): every route, reduced rates."""
TIER_WEAK_ACCOUNT = "weak_account"
"""No token, other signed-in account: its own dashboard reads and the removal of its own passkeys."""
TIER_GUEST = "guest"
"""No token, anonymous: only the claim ticket."""


def is_attested(tier: str | None) -> bool:
    """True with a valid App Check token, or when App Check is not enforced (no tier set)."""
    return tier is None or tier == TIER_ATTESTED


def signed_in_recently(claims: dict[str, Any], max_age_seconds: int | None = None) -> bool:
    """The ID token's sign-in (`auth_time`) is at most `max_age_seconds` old
    (default: the admin step-up window)."""
    auth_time = claims.get("auth_time")
    if not isinstance(auth_time, int | float):
        return False
    if max_age_seconds is None:
        max_age_seconds = settings.APP_CHECK_FALLBACK_ADMIN_MAX_AUTH_AGE_SECONDS
    return time.time() - auth_time <= max_age_seconds
