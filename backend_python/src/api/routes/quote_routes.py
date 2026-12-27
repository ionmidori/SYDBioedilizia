"""
Quote API Routes — the CLIENT side of quotes (list / get / pdf / delete draft).

Security: All endpoints require JWT authentication (Depends(verify_token)).
          Project-specific actions verify caller owns the project (or is admin).

  - GET  /user/{user_id}       — List all quotes for a user (IDOR-safe: enforces uid match)
  - GET  /{project_id}         — Get quote by project (null when there is none)
  - GET  /{project_id}/history — Revision in progress (no prices) + revisions received
  - GET  /{project_id}/pdf     — On-demand short-lived PDF signed URL (15 min), ?revision=N
  - POST /{project_id}/submit  — Send the draft to the team (Idempotency-Key)
  - DELETE /{project_id}       — Delete quote draft (not approved/sent)

A quote that was already sent and is being revised in the admin console is
shown to its owner as the version they received (services/client_quote_view.py):
the revision in progress stays confidential until it is approved and sent.

The draft is created by the AI (services/quote_drafts.py) and submitted by its
owner (services/quote_submission.py, shared with the chat tool). Every admin decision — edit, approve, reject, send — lives
in /api/admin/quotes (admin_quotes.py): revisions, review lock, If-Match, state machine.

Storage path: projects/{project_id}/private_data/quote
"""
from __future__ import annotations

import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from google.api_core.exceptions import FailedPrecondition
from pydantic import BaseModel
from src.auth.admin import has_admin_role
from src.auth.jwt_handler import verify_token
from src.core.exceptions import IdempotencyKeyRequiredError, PermissionDenied
from src.core.money import Money, to_cents
from src.core.rate_limit import limiter
from src.db.firebase_client import get_async_firestore_client
from src.db.projects.freeze import ensure_not_frozen, is_frozen
from src.schemas.internal import UserSession
from src.schemas.quote import ClientQuote, QuoteHistoryItem, QuoteHistoryResponse, RevisionInProgress
from src.services.client_quote_summary import client_view, shows_not_included
from src.services.client_quote_view import (
    client_view_source,
    revision_state,
    sent_pdf_path,
    sent_revisions,
    serves_sent_copy,
)
from src.services.quote_state import QuoteEvent, transition
from src.services.quote_submission import submit_pending_proposal, submit_project_quote
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)
# /api prefix: client-facing routers live under /api/* — the Next.js rewrite
# maps /api/py/:path* → backend /api/:path*, and NEXT_PUBLIC_API_URL ends in
# /api. Without it the dashboard "Preventivi" calls 404'd (found in smoke).
router = APIRouter(prefix="/api/quote", tags=["Quote"])

# ─── Path parameter: project_id with strict format validation ─────────────────
_PROJECT_ID = Path(
    ...,
    min_length=1,
    max_length=128,
    pattern=r"^[a-zA-Z0-9_-]+$",
    description="Project ID (alphanumeric, hyphens and underscores only)",
)


# ─── Schemas ─────────────────────────────────────────────────────────────────

class QuoteListItemResponse(BaseModel):
    """Golden Sync: web_client/types/quote.ts → QuoteListItem."""
    model_config = {"extra": "ignore"}
    project_id: str
    project_name: str = ""
    # Human-readable reference (PRV-YYYY-NNNN); None for quotes not yet numbered.
    quote_number: str | None = None
    status: str
    # Confidential until admin approval: masked to 0.0 for non-admin callers
    # when status != "approved" (the draft is reviewed by the admin first).
    grand_total: Money
    item_count: int
    updated_at: str
    pdf_available: bool = False
    # The client opened another chat: they can read this quote, and change it once they
    # open its chat again (POST /api/me/chats/{project_id}/open).
    chat_frozen: bool = False


class QuoteSubmitResponse(BaseModel):
    """Golden Sync: web_client/types/quote.ts → QuoteSubmitResponse."""
    model_config = {"extra": "forbid"}
    project_id: str
    status: str
    quote_number: str | None = None
    # True when the quote was already with the team: nothing was sent again.
    duplicate: bool = False


class QuotePdfUrlResponse(BaseModel):
    model_config = {"extra": "ignore"}
    pdf_url: str
    expires_in_seconds: int = 900


# ─── Security Helpers ─────────────────────────────────────────────────────────

def _is_admin(user_session: UserSession) -> bool:
    return has_admin_role(user_session)


# Review/pipeline metadata the client must never receive: who reviewed or
# started the review, the raw decision, and Storage locations / long-lived
# signed URLs (the client downloads the PDF via GET /{id}/pdf, 15-min URL).
_CLIENT_HIDDEN_FIELDS = (
    "reviewed_by",
    "started_by",
    "admin_decision",
    "pdf_url",
    "pdf_blob_path",
    # Admin dossier data: Storage paths, search index, contact snapshot.
    "media",
    "search_keys",
    "client_snapshot",
    "review",  # admin uids, lock and approval metadata
    "pdf_revision",
    "last_delivery_id",  # outbox/delivery internals
    "client_followup",  # changes relayed to the team (admin dossier)
    "client_revision",  # who opened the revision in progress (the history reads it)
)
# Notes of the AI draft for the technician: works to quote by hand, points to
# check (price-book codes, internal checks). Admin dossier only, at any status.
_CLIENT_HIDDEN_REQUEST_FIELDS = ("manual_work", "ai_warnings")


def _strip_internal_fields(data: dict) -> dict:
    """🛡️ Client view of a quote: works in words with their total (no code, quantity
    or unit price), no review metadata nor the AI draft's notes for the technician;
    admin notes only once approved (they are printed on the PDF, but drafts may hold
    internal notes). Of the price range, the precision only: its amounts are the
    team's (Phase 140 step 3)."""
    view = client_view(data.get("items") or [], data.get("rooms") or [])
    # Read before the Storage path is dropped below.
    data["not_included"] = view.not_included if shows_not_included(data) else []
    data["items"], data["rooms"] = view.items, view.rooms
    for field in _CLIENT_HIDDEN_FIELDS:
        data.pop(field, None)
    estimate = data.pop("estimate", None)
    if isinstance(estimate, dict):
        data["estimate"] = {"precision": estimate.get("precision")}
    if isinstance(request := data.get("request"), dict):
        data["request"] = {k: v for k, v in request.items() if k not in _CLIENT_HIDDEN_REQUEST_FIELDS}
    if data.get("status") not in ("approved", "sent"):
        data.pop("admin_notes", None)
    return data


def _client_items(items: list[dict]) -> list[dict]:
    """🛡️ Lines without their reasoning: it names library formulas and coefficients
    (e.g. "mq * 2.2 * 1.05 con mq=6"), for the team only; nor the source of a price
    the team took from the regional prezzario."""
    return [{**item, "ai_reasoning": None, "price_source": None} for item in items]


def _mask_draft_prices(data: dict) -> dict:
    """🛡️ The draft is confidential until admin approval: hide every price (and,
    like every client view, the line reasoning)."""
    data["items"] = [{**item, "unit_price": 0.0, "total": 0.0} for item in _client_items(data.get("items") or [])]
    data["rooms"] = [{**room, "room_subtotal": 0.0} for room in data.get("rooms") or []]
    data["financials"] = {}
    return data


async def _verify_project_ownership(
    project_id: str, user_session: UserSession
) -> None:
    """
    Raise 403 if the authenticated user does not own the project.
    Admins bypass ownership checks.
    Raises 404 if the project does not exist.
    """
    if has_admin_role(user_session):
        return  # Admins can access any project

    db = get_async_firestore_client()
    doc = await db.collection("projects").document(project_id).get()
    if not doc.exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )
    project_data = doc.to_dict() or {}
    if project_data.get("userId") != user_session.uid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        )


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _quote_doc_ref(project_id: str):
    """Canonical Firestore path: projects/{project_id}/private_data/quote."""
    db = get_async_firestore_client()
    return (
        db.collection("projects")
        .document(project_id)
        .collection("private_data")
        .document("quote")
    )


# ─── CRUD Endpoints ──────────────────────────────────────────────────────────
# NOTE: /user/{user_id} must be declared BEFORE /{project_id} at the same depth
# to ensure FastAPI resolves the literal "user" segment correctly.

@router.get(
    "/user/{user_id}",
    response_model=list[QuoteListItemResponse],
    summary="List all quotes for a user (IDOR-safe)",
)
@limiter.limit("60/minute")
async def list_user_quotes(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    user_id: str,
    user_session: UserSession = Depends(verify_token),
) -> list[QuoteListItemResponse]:
    """
    List all quotes across projects owned by a user.
    IDOR fix: caller can only access their own quotes.
    Admin can access any user's quotes.
    """
    # IDOR guard: caller must match user_id or be admin
    if user_id != user_session.uid and not has_admin_role(user_session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied.",
        )

    db = get_async_firestore_client()
    projects_query = db.collection("projects").where("userId", "==", user_id)
    project_docs = await projects_query.get()

    is_admin = has_admin_role(user_session)

    results: list[QuoteListItemResponse] = []
    for proj_doc in project_docs:
        quote_ref = proj_doc.reference.collection("private_data").document("quote")
        quote_doc = await quote_ref.get()
        if quote_doc.exists:
            qdata = quote_doc.to_dict() or {}
            # Exclude soft-deleted quotes
            if qdata.get("status") == "deleted":
                continue
            if not is_admin:
                qdata = await client_view_source(db, proj_doc.id, qdata)
            quote_status = qdata.get("status", "draft")
            financials = qdata.get("financials", {})
            items = qdata.get("items", [])
            updated = qdata.get("updated_at", "")
            if hasattr(updated, "isoformat"):
                updated = updated.isoformat()

            # Confidentiality: the draft is reviewed by the admin first —
            # non-admin callers see the total only once approved.
            shown = is_admin or quote_status in ("approved", "sent")
            grand_total = to_cents(financials.get("grand_total") or 0) if shown else to_cents(0)

            proj_data = proj_doc.to_dict() or {}
            results.append(
                QuoteListItemResponse(
                    project_id=proj_doc.id,
                    project_name=proj_data.get("name", ""),
                    quote_number=qdata.get("quote_number"),
                    status=quote_status,
                    grand_total=grand_total,
                    item_count=len(items),
                    updated_at=str(updated),
                    pdf_available=bool(qdata.get("pdf_blob_path") or qdata.get("pdf_url"))
                    and (is_admin or quote_status in ("approved", "sent")),
                    chat_frozen=is_frozen(proj_data),
                )
            )

    return results


@router.get(
    "/{project_id}",
    response_model=ClientQuote | None,
    summary="Get quote by project ID (null when the project has none)",
)
@limiter.limit("60/minute")
async def get_quote(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    user_session: UserSession = Depends(verify_token),
) -> ClientQuote | None:
    """Retrieve the quote document for a project. Caller must own the project or be admin.

    A house without a quote (yet, or deleted) is a normal state, not an error:
    null, so opening the house does not log a 404 every time."""
    await _verify_project_ownership(project_id, user_session)

    doc = await _quote_doc_ref(project_id).get()
    data = (doc.to_dict() or {}) if doc.exists else {}
    if not doc.exists or data.get("status") == "deleted":
        return None
    data["id"] = doc.id
    if not _is_admin(user_session):
        if serves_sent_copy(data):
            data = await client_view_source(get_async_firestore_client(), project_id, data)
        if data.get("status") not in ("approved", "sent"):
            data = _mask_draft_prices(data)
        data = _strip_internal_fields(data)
    return ClientQuote(**data)


@router.get(
    "/{project_id}/history",
    response_model=QuoteHistoryResponse,
    summary="Revision in progress (without prices) and every revision the client received",
)
@limiter.limit("60/minute")
async def get_quote_history(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    user_session: UserSession = Depends(verify_token),
) -> QuoteHistoryResponse:
    """The house quote over time: the next revision while it is prepared (by
    room, in words, prices masked like a draft) and the revisions emailed to the client.
    Caller must own the project or be admin."""
    await _verify_project_ownership(project_id, user_session)

    db = get_async_firestore_client()
    doc = await _quote_doc_ref(project_id).get()
    data = (doc.to_dict() or {}) if doc.exists else {}
    if not doc.exists or data.get("status") == "deleted":
        return QuoteHistoryResponse()

    state = revision_state(data)
    in_progress = None
    if state == "draft":
        # What the client asked for, before it reaches the team.
        masked = _mask_draft_prices(dict(data))
        view = client_view(masked["items"], masked["rooms"])
        in_progress = RevisionInProgress.model_validate(
            {"state": state, "items": view.items, "rooms": view.rooms, "not_included": view.not_included}
        )
    elif state is not None:
        # The team may be editing the lines: only where the revision stands.
        in_progress = RevisionInProgress(state=state)
    sent = [
        QuoteHistoryItem(
            revision=r.revision, sent_at=r.sent_at, grand_total=to_cents(r.grand_total),
            pdf_available=bool(r.pdf_blob_path),
        )
        for r in await sent_revisions(db, project_id)
    ]
    return QuoteHistoryResponse(in_progress=in_progress, sent=sent)


@router.get(
    "/{project_id}/pdf",
    response_model=QuotePdfUrlResponse,
    summary="Get on-demand short-lived PDF signed URL (15 min TTL)",
)
@limiter.limit("20/minute")
async def get_quote_pdf_url(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    revision: int | None = Query(None, ge=1, description="A revision the client received (history)"),
    user_session: UserSession = Depends(verify_token),
) -> QuotePdfUrlResponse:
    """
    Generates a fresh 15-minute signed URL for the project's quote PDF.
    Does NOT use long-lived cached URLs — every call produces a new short-lived token.
    Caller must own the project or be admin.
    Non-admin callers can only fetch the PDF of an approved or sent quote (the
    draft is confidential until the admin review — client area "Preventivi"
    section); while a sent quote is revised, the PDF they were sent.
    With `revision`: the PDF emailed for that revision, only if it reached the
    client (never the PDF of a revision that was not sent).
    """
    await _verify_project_ownership(project_id, user_session)

    if revision is not None:
        sent_path = await sent_pdf_path(get_async_firestore_client(), project_id, revision)
        if sent_path is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="This revision was never sent.",
            )
        return await _signed_pdf_url(project_id, sent_path)

    quote_doc = await _quote_doc_ref(project_id).get()
    qdata = (quote_doc.to_dict() or {}) if quote_doc.exists else {}
    is_admin = has_admin_role(user_session)
    if not is_admin and serves_sent_copy(qdata):
        # Under revision: the owner downloads the PDF they were sent.
        qdata = await client_view_source(get_async_firestore_client(), project_id, qdata)
    if not is_admin and qdata.get("status") not in ("approved", "sent"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not yet available for this project.",
        )

    # Blob path saved at approval time; legacy fallback for pre-existing quotes.
    return await _signed_pdf_url(project_id, qdata.get("pdf_blob_path") or f"projects/{project_id}/quote.pdf")


async def _signed_pdf_url(project_id: str, blob_path: str) -> QuotePdfUrlResponse:
    """A fresh 15-minute signed URL for `blob_path` (404 if the blob is missing)."""

    try:
        from firebase_admin import storage as fb_storage

        def _generate_url() -> str | None:
            bucket = fb_storage.bucket()
            blob = bucket.blob(blob_path)
            if not blob.exists():
                return None
            return blob.generate_signed_url(
                expiration=timedelta(minutes=15), method="GET", version="v4"
            )

        pdf_url = await run_in_threadpool(_generate_url)
    except Exception as e:
        logger.exception("Error generating PDF URL.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate PDF URL.",
        ) from e

    if pdf_url is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not yet generated for this project. Approve the quote first.",
        )

    return QuotePdfUrlResponse(pdf_url=pdf_url, expires_in_seconds=900)


@router.post(
    "/{project_id}/submit",
    response_model=QuoteSubmitResponse,
    summary="Send the quote draft to the team for review",
)
@limiter.limit("10/hour")
async def submit_quote(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user_session: UserSession = Depends(verify_token),
) -> QuoteSubmitResponse:
    """
    draft → pending_review and the admin is notified by email (outbox). Only
    the project's owner, with a registered account; a quote already with the
    team answers `duplicate=true` and sends nothing.
    """
    if not idempotency_key or not 8 <= len(idempotency_key) <= 128:
        raise IdempotencyKeyRequiredError()
    if user_session.is_guest:
        raise PermissionDenied(message="Sign in to send the quote request.")
    result = await submit_project_quote(user_session.uid, project_id, idempotency_key=idempotency_key)
    return QuoteSubmitResponse(
        project_id=result.project_id,
        status=result.status,
        quote_number=result.quote_number,
        duplicate=result.duplicate,
    )


@router.post(
    "/{project_id}/proposal/submit",
    response_model=QuoteSubmitResponse,
    summary="Send the change waiting for the client's confirmation",
)
@limiter.limit("10/hour")
async def submit_proposal(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    user_session: UserSession = Depends(verify_token),
) -> QuoteSubmitResponse:
    """
    A change asked in the chat while the admin has the quote waits for the client's
    button (decision of 2 Dec 2026): this sends it. Only the project's owner, with a
    registered account; 404 when nothing waits, 409 when the quote changed meanwhile
    (the change is dropped). The admin gets one email per quote version and status.
    """
    if not idempotency_key or not 8 <= len(idempotency_key) <= 128:
        raise IdempotencyKeyRequiredError()
    if user_session.is_guest:
        raise PermissionDenied(message="Sign in to send the change.")
    result = await submit_pending_proposal(user_session.uid, project_id)
    return QuoteSubmitResponse(
        project_id=result.project_id,
        status=result.status,
        quote_number=result.quote_number,
        duplicate=result.duplicate,
    )


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft-delete quote draft",
)
@limiter.limit("5/hour")
async def delete_quote(
    request: Request,  # pyright: ignore[reportUnusedParameter]  # required by slowapi
    project_id: str = _PROJECT_ID,
    user_session: UserSession = Depends(verify_token),
) -> None:
    """
    Soft-delete a quote document (sets status='deleted' for audit trail).
    Only drafts in 'draft' or 'pending_review' status can be deleted.
    Caller must own the project or be admin. In a frozen chat only an admin can.
    """
    await _verify_project_ownership(project_id, user_session)
    if not has_admin_role(user_session):
        await ensure_not_frozen(get_async_firestore_client(), project_id)

    ref = _quote_doc_ref(project_id)
    doc = await ref.get()
    if not doc.exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No quote found for project '{project_id}'.",
        )

    qdata = doc.to_dict() or {}
    # A quote that reached the client stays, even while the admin revises it.
    if qdata.get("status") in ("approved", "sent", "deleted") or qdata.get("sent_at"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete a quote with status '{qdata.get('status')}'.",
        )
    # Every status change goes through the state machine (409 for a legacy status).
    new_status = transition(str(qdata.get("status") or ""), QuoteEvent.DELETE)

    # Soft-delete: preserve audit trail. Precondition on the read: never delete a
    # quote the team changed in the meantime (e.g. approved it).
    db = get_async_firestore_client()
    try:
        await ref.update(
            {"status": new_status.value, "deleted_at": utc_now()},
            option=db.write_option(last_update_time=doc.update_time),
        )
    except FailedPrecondition as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="The quote changed meanwhile: reload it."
        ) from exc
