"""
WebAuthn Passkeys Authentication API.

Implements FIDO2/WebAuthn protocol for biometric authentication:
- Challenge-response mechanism (anti-replay)
- Public key cryptography (private key never leaves device)
- Platform authenticator (FaceID/TouchID)
"""

import base64
import logging
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fido2.server import Fido2Server
from fido2.utils import websafe_decode, websafe_encode
from fido2.webauthn import (
    AttestedCredentialData,
    AuthenticatorAttachment,
    AuthenticatorData,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntity,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from firebase_admin import auth
from google.api_core.exceptions import FailedPrecondition, NotFound

# firestore.SERVER_TIMESTAMP comes from the typed google.cloud.firestore
# (firebase_admin's re-export is a dynamic runtime loop pyright can't resolve).
from google.cloud import firestore
from pydantic import BaseModel, Field
from src.auth.jwt_handler import get_current_user_id, verify_token
from src.core.config import settings
from src.core.exceptions import PasskeyNotFoundError, RecentLoginRequiredError
from src.core.rate_limit import limiter
from src.core.trust_tiers import signed_in_recently
from src.db.firebase_client import get_firestore_client
from src.schemas.internal import UserSession
from src.schemas.passkey import PasskeyListResponse, PasskeySummary
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/passkey", tags=["auth"])

# No more webauthn_json_mapping.enabled = True in fido2 2.x

# 🛡️ Challenges live in Firestore, not in process memory (security audit
# 2026-10-03, M7/L7). Cloud Run runs up to 20 instances without session
# affinity, so the verify call could land on an instance that never saw the
# challenge; and the per-process cap of 1000 let anyone lock every user out of
# passkey login with ~1000 anonymous requests. Expired documents are rejected
# on read; a Firestore TTL policy on `expires_at` can delete them.
_CHALLENGES = "passkey_challenges"
_CHALLENGE_TTL = timedelta(seconds=60)
_CHALLENGE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

# Allowed RP_IDs - only these domains are valid for passkey operations.
# SECURITY (SYD-SEC-11): exact hosts only, no pattern. The legacy
# "website-renovation.vercel.app" now belongs to a third party, and the old
# "*-ionmidori.vercel.app" preview pattern matched none of our previews (they
# end in "-ionmidoris-projects.vercel.app") but any stranger's project whose
# name ends that way. A *.vercel.app name is free for anyone to take, so no
# pattern on it is safe: passkeys work on production (and localhost in dev).
_PRODUCTION_RP_ID = "sydbioedilizia.vercel.app"
_DEV_RP_ID = "localhost"


def _resolve_rp_id(request: Request) -> str:
    """Resolve RP_ID with domain whitelist validation."""
    rp_id = settings.RP_ID
    if rp_id:
        return rp_id

    candidate = None
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    x_forwarded_host = request.headers.get("x-forwarded-host")

    if origin:
        try:
            parsed = urlparse(origin)
            candidate = parsed.hostname
        except ValueError:
            # urlparse only raises ValueError (malformed IPv6 literal, non-numeric
            # port). A bare `except: pass` also swallowed programming errors and
            # left no trace on a security-relevant path — fall through to the
            # Host / X-Forwarded-Host candidates, but say so.
            logger.warning(f"[Passkey] Unparsable Origin header, ignored: {origin!r}")

    if not candidate and x_forwarded_host:
        candidate = x_forwarded_host.split(":")[0]

    if not candidate and host:
        candidate = host.split(":")[0]

    # Hostnames are case-insensitive (DNS) but Python string/regex checks are not:
    # normalise to lowercase before any whitelist or regex comparison so a mixed-
    # case Origin/Host header can't bypass validation (Gemini review).
    if candidate:
        candidate = candidate.lower()

    if candidate == _PRODUCTION_RP_ID:
        return candidate

    if settings.ENV == "development":
        return _DEV_RP_ID

    # Header values are client input: repr() and a cap keep CR/LF and floods out
    # of the log, and the response never echoes them back.
    logger.warning(
        "[Passkey] Rejected RP_ID candidate: %r (Origin: %r, Host: %r, X-Fwd: %r)",
        (candidate or "")[:200],
        (origin or "")[:200],
        (host or "")[:200],
        (x_forwarded_host or "")[:200],
    )
    raise HTTPException(
        status_code=400,
        detail="Domain not authorized for Biometrics",
    )


def _get_fido2_server(rp_id: str) -> Fido2Server:
    """Get a Fido2Server instance for the given RP ID."""
    # In Vercel previews, the origin is the exact preview URL
    # So we should be flexible or explicitly pass it from the request if possible,
    # but for Fido2Server initialization, setting verify_origin correctly is key.
    # Often, using a custom verify_origin function is safer if dynamic origins are used.

    rp = PublicKeyCredentialRpEntity(id=rp_id, name="SYD - AI Renovation Assistant")
    return Fido2Server(rp)


class PasskeyRegistrationRequest(BaseModel):
    user_id: str = Field(..., description="Firebase User ID")

def _challenge_key(state_challenge) -> str:
    """Normalise a fido2 state challenge to the base64url key the browser echoes
    back in clientDataJSON.

    python-fido2 2.x returns ``state['challenge']`` as an (unpadded) base64url
    *string* — already exactly what the client puts in
    ``clientDataJSON.challenge``. Older versions returned raw *bytes*. Both must
    map to the same key we look up at verify time
    (``client_data['challenge'].rstrip('=')``). The previous code re-encoded the
    str via ``websafe_encode(s.encode())`` (double-encoding), so the store key
    never matched and every verify failed with "Challenge expired or invalid".
    """
    if isinstance(state_challenge, bytes):
        return websafe_encode(state_challenge)
    return state_challenge.rstrip("=")


def _save_challenge_sync(key: str, user_id: str | None, state: dict) -> None:
    uv = state.get("user_verification")
    get_firestore_client().collection(_CHALLENGES).document(key).set({
        "user_id": user_id,
        "challenge": state["challenge"],
        "user_verification": uv.value if uv else None,
        "expires_at": datetime.now(UTC) + _CHALLENGE_TTL,
    })


def _pop_challenge_sync(key: str | None) -> dict | None:
    """Single use: read, then delete only if nobody touched the document since,
    so two concurrent verifies of the same challenge cannot both succeed."""
    if not key or not _CHALLENGE_KEY_RE.match(key):
        return None
    db = get_firestore_client()
    ref = db.collection(_CHALLENGES).document(key)
    snap = ref.get()
    if not snap.exists:
        return None
    try:
        ref.delete(option=db.write_option(last_update_time=snap.update_time))
    except (FailedPrecondition, NotFound):
        return None
    data = snap.to_dict() or {}
    if data.get("expires_at") is None or data["expires_at"] < datetime.now(UTC):
        return None
    uv = data.get("user_verification")
    return {
        "user_id": data.get("user_id"),
        "state": {
            "challenge": data["challenge"],
            "user_verification": UserVerificationRequirement(uv) if uv else None,
        },
    }


async def _save_challenge(key: str, user_id: str | None, state: dict) -> None:
    await run_in_threadpool(_save_challenge_sync, key, user_id, state)


async def _pop_challenge(key: str | None) -> dict | None:
    return await run_in_threadpool(_pop_challenge_sync, key)


# Shown back only to its owner, to tell one passkey from another ("iPhone", "Windows · Chrome").
_DEVICE_NAME_RE = re.compile(r"(?=.*\w)[\w ·.-]{1,40}")
_CREDENTIAL_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,1400}")


def _device_name(value: object) -> str | None:
    return value if isinstance(value, str) and _DEVICE_NAME_RE.fullmatch(value) else None


def _list_passkeys_sync(user_id: str) -> list[PasskeySummary]:
    docs = get_firestore_client().collection("users").document(user_id).collection("passkeys").stream()
    found = []
    for doc in docs:
        data = doc.to_dict() or {}
        found.append(PasskeySummary(
            id=doc.id,
            device_name=data.get("device_name"),
            created_at=data.get("created_at"),
            last_used_at=data.get("last_used_at"),
        ))
    # Sorted here: an `order_by` would leave out the documents without the date.
    return sorted(found, key=lambda p: p.created_at.timestamp() if p.created_at else 0, reverse=True)


def _remove_passkey_sync(user_id: str, passkey_id: str) -> bool:
    """Only among the passkeys of `user_id`; False when there is none with this id."""
    if not _CREDENTIAL_ID_RE.fullmatch(passkey_id):
        return False
    ref = get_firestore_client().collection("users").document(user_id).collection("passkeys").document(passkey_id)
    if not ref.get().exists:
        return False
    ref.delete()
    return True


def _recently_signed_in_user(user_session: UserSession = Depends(verify_token)) -> str:
    """Adding or removing a way to sign in needs a recent sign-in. Same window as the account
    erasure: a passkey sign-in is itself a recent one, so a wider window here
    would widen that one too."""
    if not signed_in_recently(user_session.claims, settings.ERASURE_MAX_AUTH_AGE_SECONDS):
        raise RecentLoginRequiredError()
    return user_session.uid


def _user_completing_registration(user_session: UserSession = Depends(verify_token)) -> str:
    """The second step, when the device already holds the passkey: the same window plus the
    life of the challenge, which was given to this user after the check above."""
    max_age = settings.ERASURE_MAX_AUTH_AGE_SECONDS + int(_CHALLENGE_TTL.total_seconds())
    if not signed_in_recently(user_session.claims, max_age):
        raise RecentLoginRequiredError()
    return user_session.uid


@router.post("/register/options")
@limiter.limit("10/minute")
async def get_registration_options(
    request: Request,
    body: PasskeyRegistrationRequest,
    user_id: str = Depends(_recently_signed_in_user)
):
    """Generate WebAuthn registration options using python-fido2."""
    if user_id != body.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot register passkey for another user")

    rp_id = _resolve_rp_id(request)
    server = _get_fido2_server(rp_id)

    # Get existing credentials to prevent re-registration
    db = get_firestore_client()
    existing_creds = []
    try:
        passkeys = db.collection("users").document(user_id).collection("passkeys").stream()
        for pk in passkeys:
            data = pk.to_dict()
            if data and "credential_data" in data:
                # Basic representation to exclude
                existing_creds.append({"id": websafe_decode(pk.id), "type": "public-key"})
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching existing credentials: {e}")

    user_entity = PublicKeyCredentialUserEntity(
        id=user_id.encode("utf-8"),
        name=user_id,
        display_name="SYD User"
    )

    options, state = server.register_begin(
        user=user_entity,
        credentials=existing_creds,
        # Resident (discoverable) credential required: authentication supports a
        # username-less flow only (no list of keys in /authenticate/options)
        resident_key_requirement=ResidentKeyRequirement.REQUIRED,
        user_verification=UserVerificationRequirement.REQUIRED,
        authenticator_attachment=AuthenticatorAttachment.PLATFORM,
    )

    # Key the anti-replay store by the same base64url challenge the browser will
    # echo back in clientDataJSON (see _challenge_key).
    challenge_b64 = _challenge_key(state["challenge"])

    await _save_challenge(challenge_b64, user_id, state)

    logger.info(f"Generated passkey registration challenge for user {user_id} (RP_ID: {rp_id})")

    return dict(options)


@router.post("/register/verify")
@limiter.limit("10/minute")
async def verify_registration(
    request: Request,
    credential: dict,  # Receive generic dict to pass to fido2
    user_id: str = Depends(_user_completing_registration)
):
    """Verify and store passkey credential using python-fido2."""
    device_name = _device_name(credential.pop("device_name", None))  # ours, not part of WebAuthn
    try:
        client_data_json = base64.urlsafe_b64decode(credential["response"]["clientDataJSON"] + "==").decode('utf-8')
        import json
        client_data = json.loads(client_data_json)
        # clientDataJSON challenge is standard base64url without padding
        challenge_b64 = client_data.get("challenge").rstrip("=")
    except Exception as e:
        logger.error(f"Invalid clientDataJSON: {e}")
        raise HTTPException(status_code=400, detail="Invalid clientDataJSON") from e

    challenge_data = await _pop_challenge(challenge_b64)
    if not challenge_data:
        raise HTTPException(status_code=400, detail="Challenge expired or invalid")

    if challenge_data["user_id"] != user_id:
        raise HTTPException(status_code=403, detail="Challenge mismatch")

    rp_id = _resolve_rp_id(request)
    server = _get_fido2_server(rp_id)

    try:
        auth_data = server.register_complete(
            challenge_data["state"],
            credential
        )
    except Exception as e:
        logger.error(f"Registration verification failed: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail="Passkey registration failed.") from e

    # register_complete populates credential_data on success; guard for typing/safety.
    cred_data = auth_data.credential_data
    if cred_data is None:
        raise HTTPException(status_code=400, detail="Registration failed: missing credential data")

    db = get_firestore_client()

    # Store credential in Firestore
    cred_id_b64 = websafe_encode(cred_data.credential_id)

    credential_doc = {
        "credential_id": cred_id_b64,
        # AttestedCredentialData is a bytes subclass in python-fido2 2.x: persist
        # its raw bytes (websafe base64) and reconstruct via the constructor at
        # authentication time. There is no to_dict()/from_dict() in 2.x.
        "credential_data": websafe_encode(bytes(cred_data)),
        # The signature counter lives on the AuthenticatorData, not on the
        # credential data (which has no sign_count attribute).
        "sign_count": auth_data.counter,
        "device_name": device_name,
        "created_at": firestore.SERVER_TIMESTAMP
    }

    db.collection("users").document(user_id).collection("passkeys").document(cred_id_b64).set(credential_doc)
    logger.info(f"Passkey registered successfully for user {user_id}")

    return {
        "success": True,
        "message": "Passkey registrata con successo"
    }


@router.post("/authenticate/options")
@limiter.limit("20/minute")
async def get_authentication_options(request: Request):
    """Generate WebAuthn authentication options using python-fido2.

    The same answer for everyone: the browser finds the passkey by itself (they are
    all registered as discoverable) and the body is not read.
    """
    rp_id = _resolve_rp_id(request)
    server = _get_fido2_server(rp_id)

    options, state = server.authenticate_begin(
        user_verification=UserVerificationRequirement.REQUIRED,
    )

    # Key the anti-replay store by the same base64url challenge the browser will
    # echo back in clientDataJSON (see _challenge_key).
    challenge_b64 = _challenge_key(state["challenge"])
    await _save_challenge(challenge_b64, None, state)

    logger.info(f"Generated passkey authentication challenge RP_ID: {rp_id}")
    return dict(options)


@router.post("/authenticate/verify")
@limiter.limit("20/minute")
async def verify_authentication(
    request: Request,
    assertion: dict
):
    """Verify passkey authentication assertion using python-fido2."""
    try:
        client_data_json = base64.urlsafe_b64decode(assertion["response"]["clientDataJSON"] + "==").decode('utf-8')
        import json
        client_data = json.loads(client_data_json)
        challenge_b64 = client_data.get("challenge").rstrip("=")
    except Exception as e:
        raise HTTPException(status_code=400, detail="Invalid clientDataJSON") from e

    challenge_data = await _pop_challenge(challenge_b64)
    if not challenge_data:
        raise HTTPException(status_code=400, detail="Challenge scaduta o invalida")

    # Determine user_id
    user_handle_b64 = assertion["response"].get("userHandle")
    user_id = None

    if user_handle_b64:
        try:
            padding = "==" if len(user_handle_b64) % 4 else ""
            user_id = base64.urlsafe_b64decode(user_handle_b64 + padding).decode('utf-8')
        except Exception as e:
            raise HTTPException(status_code=400, detail="Invalid userHandle") from e

    if not user_id:
         raise HTTPException(status_code=400, detail="Impossibile identificare l'utente")

    db = get_firestore_client()
    passkey_ref = db.collection("users").document(user_id).collection("passkeys").document(assertion["id"]).get()

    if not passkey_ref.exists:
        raise HTTPException(status_code=404, detail="Passkey non riconosciuta")

    stored_cred_data = passkey_ref.to_dict().get("credential_data")
    if not stored_cred_data:
        raise HTTPException(status_code=500, detail="Credential data missing from DB")

    # AttestedCredentialData is a bytes subclass in python-fido2 2.x: reconstruct
    # it directly from the stored websafe base64 bytes (mirrors the registration
    # serialization). authenticate_complete expects a Sequence[AttestedCredentialData].
    try:
        cred_obj = AttestedCredentialData(websafe_decode(stored_cred_data))
    except Exception as e:
        logger.error(f"Failed to reconstruct credential: {e}")
        raise HTTPException(status_code=500, detail="Corrupted credential data") from e

    rp_id = _resolve_rp_id(request)
    server = _get_fido2_server(rp_id)

    try:
        server.authenticate_complete(
            challenge_data["state"],
            [cred_obj],
            assertion
        )
    except Exception as e:
        logger.error(f"Authentication verification failed: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail="Passkey authentication failed.") from e

    # SECURITY (F-11): enforce a monotonically increasing signature counter to
    # detect cloned authenticators, then persist the new value. Per WebAuthn
    # spec §6.1.1, if both the stored and received counters are non-zero and the
    # received one does not exceed the stored one, the authenticator may be a
    # clone. Many platform authenticators (TouchID/FaceID) always report 0 — in
    # that case the check is skipped (both zero) but we still store what we get.
    stored_sign_count = passkey_ref.to_dict().get("sign_count", 0)
    try:
        raw_auth_data = websafe_decode(assertion["response"]["authenticatorData"])
        new_sign_count = AuthenticatorData(raw_auth_data).counter
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[Passkey] Could not parse signature counter: {e}")
        new_sign_count = None

    if new_sign_count is not None:
        # NB: check `stored_sign_count > 0` explicitly, NOT truthiness of both
        # counters. A cloned authenticator reporting counter 0 against a stored
        # non-zero counter is a regression (0 <= stored) and must be rejected;
        # the old `stored and new_sign_count and ...` form let 0 bypass the check
        # because 0 is falsy. When stored is 0 the authenticator doesn't count,
        # so no regression can be detected — accept and store what we get.
        if stored_sign_count > 0 and new_sign_count <= stored_sign_count:
            logger.error(
                f"[Passkey] Signature counter regression for user {user_id}: "
                f"stored={stored_sign_count} received={new_sign_count} — possible cloned authenticator"
            )
            raise HTTPException(status_code=401, detail="Authentication rejected: counter anomaly")

    used: dict[str, object] = {"last_used_at": firestore.SERVER_TIMESTAMP}
    if new_sign_count is not None:
        used["sign_count"] = new_sign_count
    try:
        # `update`, never `set`: a passkey removed in the meantime must not come back.
        stored_ref = db.collection("users").document(user_id).collection("passkeys").document(assertion["id"])
        await run_in_threadpool(stored_ref.update, used)
    except NotFound as e:  # removed after the read above: no session for it
        raise HTTPException(status_code=404, detail="Passkey non riconosciuta") from e
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[Passkey] Failed to persist counter and last use: {e}")

    try:
        custom_token_bytes = auth.create_custom_token(user_id)
        token = custom_token_bytes.decode('utf-8')
    except Exception as e:
        logger.error(f"Error creating custom token: {e}")
        raise HTTPException(status_code=500, detail="Token generation failed") from e

    logger.info(f"Passkey authentication successful for user {user_id}")

    return {
        "success": True,
        "token": token,
        "user_id": user_id
    }


@router.get("/check")
@limiter.limit("60/minute")
async def check_has_passkeys(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    uid: str = Depends(get_current_user_id),
):
    """Check if the authenticated user has any registered passkeys."""
    try:
        db = get_firestore_client()
        docs = list(db.collection("users").document(uid).collection("passkeys").limit(1).stream())
        return {"has_passkeys": len(docs) > 0}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[passkey/check] Firestore query failed for {uid}: {e}")
        return {"has_passkeys": False}


@router.get("/credentials", response_model=PasskeyListResponse)
@limiter.limit("30/minute")
async def list_passkeys(request: Request, user_id: str = Depends(get_current_user_id)) -> PasskeyListResponse:
    """The passkeys of the authenticated user, newest first."""
    return PasskeyListResponse(passkeys=await run_in_threadpool(_list_passkeys_sync, user_id))


@router.delete("/credentials/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("10/minute")
async def remove_passkey(
    request: Request,
    passkey_id: str,
    user_id: str = Depends(_recently_signed_in_user),
) -> Response:
    """Remove a passkey of the authenticated user. Sessions already open stay open:
    the profile points to `POST /api/users/me/sessions/revoke` for those."""
    if not await run_in_threadpool(_remove_passkey_sync, user_id, passkey_id):
        raise PasskeyNotFoundError()
    logger.info(f"Passkey removed for user {user_id}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
