"""
Firebase App Check Middleware

Validates App Check tokens from client requests to prevent bot abuse.
Uses feature flag (ENABLE_APP_CHECK) for safe rollback.

Security Features:
- Validates tokens via Firebase Admin SDK
- Blocks requests without valid tokens (when enabled), unless the identity they
  carry places them in a trust tier (below)
- Logs telemetry for monitoring
"""

import asyncio
import logging
import re
from typing import Any, Literal

from fastapi import Request
from firebase_admin import app_check
from firebase_admin.exceptions import FirebaseError
from google.auth.exceptions import GoogleAuthError
from jwt.exceptions import PyJWKClientConnectionError, PyJWKSetError, PyJWTError
from src.auth.jwt_handler import _verify_id_token_cached
from src.core.config import settings
from src.core.exceptions import AppCheckError
from src.core.rate_limit import charge_extra
from src.core.trust_tiers import TIER_ACCOUNT, TIER_ATTESTED, TIER_GUEST, TIER_WEAK_ACCOUNT
from src.db.firebase_client import init_firebase
from src.middleware.edge_origin import sanitize_log_path

logger = logging.getLogger(__name__)

# Feature flag - Set to "true" in production after monitoring phase
ENABLE_APP_CHECK = settings.ENABLE_APP_CHECK

# Events of a token that did not pass, counted by the metrics in `deploy/observability/`.
AppCheckEvent = Literal["app_check_invalid", "app_check_keys_unavailable"]
AppCheckInvalidReason = Literal["invalid", "wrong_app"]

# ── Trust tiers ──────────────────────────────────────────────────────────────
# Device attestation (App Check) is a layer ON TOP of identity, not a
# replacement for it (Firebase App Check docs). Some devices cannot attest:
# reCAPTCHA v3 scored Safari on iPhone low (firebase-js-sdk #9135; iOS 26 freezes
# the User-Agent), and with reCAPTCHA Enterprise, the only provider now, iPhone
# calls without a token were still seen (2 Dec 2026). Every call of such a device
# goes out without a token and the chat answered "Missing App Check token".
# A request without a token is therefore placed by the identity it carries:
#
#   attested  valid App Check token: everything, full rates.
#   account   strong identity without attestation — verified email AND a
#             linked Google or Apple identity (however it signed in, a passkey
#             too): every route, chat at a reduced rate (main.py), admin powers
#             only after a recent sign-in (src/auth/admin.py, step-up).
#   weak      any other account (password only — a verified throwaway mailbox
#             is cheap —, passkey on such an account): its own dashboard reads
#             and the removal of its own passkeys (_WEAK_ACCOUNT_ROUTES).
#   guest     anonymous: only the claim ticket that lets its login start.
#
# A PRESENT but invalid App Check token is never rescued: that is a forged or
# tampered client, not a device that could not attest.
# Routes an unverified (but non-anonymous) account may use without App Check: reads of
# the user's own data, each route still checks ownership. The one deletion is a passkey
# of its own, so the one of a lost phone can be removed; it needs a recent sign-in.
_WEAK_ACCOUNT_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"/api/projects/[^/]+")),
    ("GET", re.compile(r"/api/projects/[^/]+/(rooms|files|messages)")),
    ("GET", re.compile(r"/api/quote/user/[^/]+")),
    ("GET", re.compile(r"/api/quote/[^/]+")),
    ("GET", re.compile(r"/api/quote/[^/]+/pdf")),
    ("GET", re.compile(r"/api/quote/[^/]+/history")),
    ("POST", re.compile(r"/api/guest-claim")),
    ("GET", re.compile(r"/api/me/chat")),
    ("GET", re.compile(r"/api/me/chats")),
    ("GET", re.compile(r"/api/passkey/credentials")),
    ("DELETE", re.compile(r"/api/passkey/credentials/[^/]+")),
)

# The guest asks for its claim ticket before signing in (a proof for its own
# uid, nothing else): without it the login could not start on those devices.
_ANONYMOUS_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("POST", re.compile(r"/api/guest-claim/ticket")),
)


def _matches(routes: tuple[tuple[str, re.Pattern[str]], ...], method: str, path: str) -> bool:
    return any(method == m and pattern.fullmatch(path) for m, pattern in routes)


# Providers whose account costs a real identity (a phone-verified Google
# account, an Apple ID): what a script cannot mint by the thousand.
_STRONG_PROVIDERS = frozenset({"google.com", "apple.com"})


def _is_strong_identity(decoded: dict[str, Any]) -> bool:
    """Verified email AND a linked Google or Apple identity.

    `firebase.identities` lists every provider linked to the user, whatever it
    signed in with: a passkey sign-in (custom token) of a Google account stays
    strong, a passkey on a throwaway account does not.
    """
    firebase = decoded.get("firebase", {})
    if firebase.get("sign_in_provider") == "anonymous" or decoded.get("email_verified") is not True:
        return False
    identities = firebase.get("identities")
    return isinstance(identities, dict) and bool(_STRONG_PROVIDERS & identities.keys())


async def _verified_identity(request: Request) -> dict[str, Any] | None:
    """Decoded Firebase ID token of this project, or None."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    try:
        init_firebase()
        decoded = await _verify_id_token_cached(
            auth_header.removeprefix("Bearer "), settings.AUTH_TOKEN_CACHE_SECONDS
        )
    except (ValueError, FirebaseError) as e:  # invalid/expired/revoked: no fallback
        logger.warning(f"[App Check] Fallback ID token rejected: {type(e).__name__}")
        return None
    expected_aud = settings.GOOGLE_CLOUD_PROJECT or settings.FIREBASE_PROJECT_ID
    if expected_aud and decoded.get("aud") != expected_aud:
        return None
    return decoded


def _fallback_tier(decoded: dict[str, Any], method: str, path: str) -> str | None:
    """Tier granted to an unattested request with this identity on this route, or None."""
    if decoded.get("firebase", {}).get("sign_in_provider") == "anonymous":
        return TIER_GUEST if _matches(_ANONYMOUS_ROUTES, method, path) else None
    if _is_strong_identity(decoded):
        return TIER_ACCOUNT
    return TIER_WEAK_ACCOUNT if _matches(_WEAK_ACCOUNT_ROUTES, method, path) else None


def _log_event(event: AppCheckEvent, reason: AppCheckInvalidReason | None = None) -> None:
    logger.warning(event, extra={"event": event} if reason is None else {"event": event, "reason": reason})


def _verify_token_sync(token: str) -> dict[str, Any]:
    init_firebase()
    return app_check.verify_token(token)


async def _verified_claims(token: str) -> dict[str, Any] | None:
    """Claims of a valid App Check token of an accepted app, or None (logged as an event)."""
    try:
        # Off the event loop: the SDK is synchronous and downloads Google's keys when its copy expires.
        claims = await asyncio.to_thread(_verify_token_sync, token)
    except (PyJWKClientConnectionError, PyJWKSetError, GoogleAuthError, FirebaseError, OSError, RuntimeError):
        # The check could not run: nothing is known about the token.
        _log_event("app_check_keys_unavailable")
        return None
    except (ValueError, PyJWTError):  # expired, malformed, unknown key, another project
        _log_event("app_check_invalid", "invalid")
        return None
    allowed = settings.APP_CHECK_ALLOWED_APP_IDS
    if allowed and claims.get("sub") not in allowed:
        _log_event("app_check_invalid", "wrong_app")
        return None
    return claims


async def validate_app_check_token(request: Request) -> dict | None:
    """
    Validate App Check token from request headers.

    In Monitoring Mode (ENABLE_APP_CHECK=False), it logs the result but never blocks.
    In Strict Mode (ENABLE_APP_CHECK=True), it raises AppCheckError for invalid/missing
    tokens, unless the request's identity places it in a trust tier (module docstring).
    The tier is left on `request.state.app_check_tier` for the routes (chat rate).
    """
    app_check_token = request.headers.get("X-Firebase-AppCheck")

    # Runs whenever a token is present, also in monitoring mode (telemetry)
    decoded_token = await _verified_claims(app_check_token) if app_check_token else None
    if decoded_token:
        request.state.app_check_tier = TIER_ATTESTED

    # Enforcement Logic
    if ENABLE_APP_CHECK:
        if not app_check_token:
            # X-AppCheck-Error: why the browser has no token (SDK error code, set by
            # web_client/lib/api-client.ts) — the diagnosis on iPhone.
            route_obj = request.scope.get("route")
            safe_path = getattr(route_obj, "path", None) or sanitize_log_path(request.url.path)
            diagnosis = {
                "client_error": request.headers.get("X-AppCheck-Error", "")[:80],
                "user_agent": request.headers.get("User-Agent", "")[:200],
                "path": safe_path,
            }
            decoded = await _verified_identity(request)
            tier = _fallback_tier(decoded, request.method, request.url.path) if decoded else None
            if tier:
                request.state.app_check_tier = tier
                logger.warning(
                    "[App Check] Missing token, allowed by identity",
                    extra={"event": "app_check_auth_fallback", "tier": tier,
                           "uid": decoded.get("uid") if decoded else None, **diagnosis},
                )
                return None
            logger.warning(
                "[App Check] [STRICT] Missing token",
                extra={"event": "app_check_missing", **diagnosis},
            )
            raise AppCheckError("Missing App Check token", detail={"reason": "missing_header"})

        if not decoded_token:
            # The token did not pass, or could not be checked: the event is already logged.
            raise AppCheckError("Invalid App Check token", detail={"reason": "verification_failed"})

    return decoded_token


def charge_unattested(request: Request, endpoint_key: str, cost: int) -> None:
    """Charge `cost` extra hits on `endpoint_key` to a request admitted by identity alone.

    An account without device attestation keeps working, at a reduced rate: the
    signal that would tell a script from a phone is missing. Raises
    RateLimitExceeded (429) when the caller's bucket is exhausted.
    """
    if cost and getattr(request.state, "app_check_tier", None) == TIER_ACCOUNT:
        charge_extra(request, endpoint_key, cost)


def get_app_check_status() -> dict:
    """
    Get current App Check configuration status.
    Used for health checks and debugging.

    Returns:
        Dict with enforcement status and configuration
    """
    return {
        "enabled": ENABLE_APP_CHECK,
        "enforcement_mode": "strict" if ENABLE_APP_CHECK else "monitoring",
        "header_name": "X-Firebase-AppCheck"
    }
