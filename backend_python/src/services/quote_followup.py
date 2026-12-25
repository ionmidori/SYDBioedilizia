"""A change asked in the chat while the team has the quote (Phase 139 PR-3).

When the quote is submitted, in review or approved and about to be sent, the
chat must not write its items (`quote_state.ai_draft_action` → "relay"): the
change SYD drafted (quote_proposal) waits for the client's button (decision of 2 Dec
2026): `stage_proposal` keeps it apart, `send_pending_proposal` sends it on the click
(POST /api/quote/{id}/proposal/submit). A request that changes nothing, misses a detail
or could not be analysed is answered in the chat and never staged (29 Nov 2026). The quote records
it (`client_followup`, shown in the admin dossier) and the admin gets one email per
quote version and status, so a chatty client does not flood the inbox while the
team has not acted yet.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import async_transactional
from pydantic import ValidationError

from src.core.config import settings
from src.core.exceptions import ProposalNotPendingError, QuoteNoLongerWithAdminError
from src.db.projects.freeze import ensure_not_frozen
from src.schemas.admin_quote import QuoteProposal
from src.services.email import outbox
from src.services.email_templates import admin_client_followup_email, digest_from_quote
from src.services.quote_diff import changed_rooms
from src.services.quote_drafts import quote_doc_ref
from src.services.quote_proposal import ProposalDraft, proposal_digest, proposal_payload, proposal_ref, to_proposal
from src.services.quote_state import ai_draft_action, status_label_it
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

# The change waiting for the client's confirmation (private_data/quote_proposal_pending).
PENDING_PROPOSAL_DOC = "quote_proposal_pending"
# The quote version the change was staged on: a change left from an earlier round (the admin
# sent the quote, a new revision went back to the admin) is never offered nor sent.
STAGED_ON_VERSION = "staged_on_version"
# _send_tx's outbox id when the quote left the admin's hands: the staged change was dropped.
_DROPPED = "__dropped__"


@dataclass(frozen=True)
class FollowupResult:
    status: str
    quote_number: str | None
    # True when the admin email was queued by this request.
    notified: bool


def followup_id_for(project_id: str, version: int, status: str) -> str:
    """Deterministic outbox id: one admin email per quote version and status
    (approving or sending does not change the version, the status does)."""
    return "followup_" + hashlib.sha256(f"{project_id}:{version}:{status}".encode()).hexdigest()[:24]


async def _transact(db: Any, body: Any) -> Any:
    """Run `body(transaction)` in a Firestore transaction (retried on contention).
    Single seam for the in-memory fakes used by the unit tests."""

    @async_transactional
    async def _txn(transaction: Any) -> Any:
        return await body(transaction)

    return await _txn(db.transaction())


async def relay_tx(
    transaction: Any, db: Any, project_id: str, now: datetime, *, proposal: ProposalDraft
) -> tuple[FollowupResult | None, str | None]:
    """Record the request with the AI revision `proposal` (stored apart:
    quote_proposal) and queue the admin email. Returns (None, None) when the chat
    may write the quote after all (the status changed): the caller drafts
    instead. Otherwise the result and the outbox id to dispatch."""
    ref = quote_doc_ref(db, project_id)
    snap = await ref.get(transaction=transaction)
    if not snap.exists:
        return None, None
    quote: dict[str, Any] = snap.to_dict() or {}
    status = quote.get("status")
    if ai_draft_action(status, quote.get("delivery_status")) != "relay":
        return None, None

    version = int(quote.get("version") or 1)
    # A proposal carrying lines read on an older version stays on it: "Applica" then
    # refuses it (outdated) instead of reverting what the team changed meanwhile.
    stored = to_proposal(proposal, version=proposal.based_on_version or version, now=now)
    return await _record_tx(transaction, db, project_id, now, quote=quote, stored=stored)


async def _record_tx(
    transaction: Any, db: Any, project_id: str, now: datetime, *, quote: dict[str, Any], stored: QuoteProposal
) -> tuple[FollowupResult, str | None]:
    """Record the request on the quote, store the proposal for the admin and queue the
    admin email (once per version and status). The quote was read in `transaction`."""
    ref = quote_doc_ref(db, project_id)
    status = quote.get("status")
    version = int(quote.get("version") or 1)
    previous = quote.get("client_followup") or {}
    count = int(previous.get("count") or 0) + 1 if previous.get("version") == version else 1
    # One email per version and status; the id proposals always had (a plain request
    # had its own until 29 Nov), so an email already sent is not sent again.
    out_ref = db.collection(outbox.OUTBOX).document(followup_id_for(project_id, version, f"{status}:proposal"))
    # Every read before the first write (Firestore transactions).
    already_emailed = (await out_ref.get(transaction=transaction)).exists

    transaction.update(ref, {"client_followup": {"requested_at": now, "count": count, "version": version}})
    transaction.set(proposal_ref(db, project_id), proposal_payload(stored))
    result = FollowupResult(str(status), quote.get("quote_number"), notified=False)
    if already_emailed:
        return result, None
    if not settings.ADMIN_EMAIL:
        # Still visible in the admin dossier, but nobody is emailed.
        logger.error("Admin notification skipped: ADMIN_EMAIL not configured.")
        return result, None
    content = admin_client_followup_email(
        digest=digest_from_quote(quote), status_label=status_label_it(status), admin_url=settings.ADMIN_DASHBOARD_URL,
        proposal=proposal_digest(stored, quote.get("rooms") or []),
    )
    transaction.set(
        out_ref,
        outbox.message_entry(
            kind="admin_notification", to=settings.ADMIN_EMAIL, subject=content.subject,
            text=content.text, html=content.html, now=now, project_id=project_id,
        ),
    )
    return FollowupResult(result.status, result.quote_number, notified=True), out_ref.id


@dataclass(frozen=True)
class ProposalStaged:
    """A change waiting for the client's confirmation (nothing reached the admin)."""
    status: str
    quote_number: str | None


def pending_ref(db: Any, project_id: str) -> Any:
    """The change the chat analysed, waiting for the client's button (decision of 2 Dec 2026)."""
    return db.collection("projects").document(project_id).collection("private_data").document(PENDING_PROPOSAL_DOC)


async def has_pending_proposal(db: Any, project_id: str, *, version: int) -> bool:
    """A change staged on this quote version waits for the client's button (the card shows it)."""
    snap = await pending_ref(db, project_id).get()
    return bool(snap.exists) and (snap.to_dict() or {}).get(STAGED_ON_VERSION) == version


async def proposed_room_ids(db: Any, project_id: str, *, version: int) -> frozenset[str]:
    """The rooms with works in a change already analysed on this quote version: waiting for the
    client's button, or sent and not applied yet. The quote does not price them, but the
    client's request for them is done. Only while the team has the quote ("relay"): the version
    does not change when the quote leaves it."""
    # The sent one is read here, not with `read_proposal`: that takes a Firestore error for "none sent".
    waiting, sent = (
        (snap.to_dict() or {}) if snap.exists else {}
        for snap in await asyncio.gather(pending_ref(db, project_id).get(), proposal_ref(db, project_id).get())
    )
    changes: list[dict[str, Any]] = []
    if waiting.get(STAGED_ON_VERSION) == version:
        changes.append(waiting)
    if sent.get("based_on_version") == version and sent.get("applied_at") is None:
        changes.append(sent)
    works = [work for change in changes for key in ("items", "manual_work") for work in change.get(key) or []]
    return frozenset(work["room_id"] for work in works if isinstance(work.get("room_id"), str))


async def _drop_tx(transaction: Any, db: Any, project_id: str, room_id: str | None) -> bool:
    pending = pending_ref(db, project_id)
    snap = await pending.get(transaction=transaction)
    if not snap.exists:
        return False
    if room_id is not None:
        change: dict[str, Any] = snap.to_dict() or {}
        quote_snap = await quote_doc_ref(db, project_id).get(transaction=transaction)
        quote: dict[str, Any] = (quote_snap.to_dict() or {}) if quote_snap.exists else {}
        rooms = changed_rooms(
            quote.get("items") or [], change.get("items") or [],
            (quote.get("request") or {}).get("manual_work") or [], change.get("manual_work") or [],
        )
        # No room's works differ (a finish, the site costs): no telling whose change it is, so it goes.
        if rooms and room_id not in rooms:
            return False
    transaction.delete(pending)
    return True


async def drop_pending_proposal(db: Any, project_id: str, *, room_id: str | None = None) -> bool:
    """The client cleared the chat (or one room's): the change waiting for the button goes with
    the talk that asked it. With `room_id`, only a change to that room's works (the others it
    holds are carried over from the quote). A change already sent stays with the admin. True
    when one was dropped."""
    return await _transact(db, lambda tx: _drop_tx(tx, db, project_id, room_id))


async def _stage_tx(
    transaction: Any, db: Any, project_id: str, now: datetime, *, proposal: ProposalDraft
) -> ProposalStaged | None:
    # A reply still running when the client opened another chat.
    await ensure_not_frozen(db, project_id, transaction=transaction)
    ref = quote_doc_ref(db, project_id)
    snap = await ref.get(transaction=transaction)
    quote: dict[str, Any] = (snap.to_dict() or {}) if snap.exists else {}
    if not snap.exists or ai_draft_action(quote.get("status"), quote.get("delivery_status")) != "relay":
        return None
    version = int(quote.get("version") or 1)
    stored = to_proposal(proposal, version=proposal.based_on_version or version, now=now)
    transaction.set(pending_ref(db, project_id), proposal_payload(stored) | {STAGED_ON_VERSION: version})
    return ProposalStaged(str(quote.get("status")), quote.get("quote_number"))


async def stage_proposal(
    db: Any, project_id: str, *, proposal: ProposalDraft, now: datetime | None = None
) -> ProposalStaged | None:
    """Keep the change the chat analysed until the client sends it with the card's button:
    no request recorded, no email. Replaces a change already waiting. None when the
    quote is not with the admin any more (the caller drafts instead); ChatFrozen when
    the client opened another chat meanwhile."""
    when = now or utc_now()
    return await _transact(db, lambda tx: _stage_tx(tx, db, project_id, when, proposal=proposal))


async def _send_tx(transaction: Any, db: Any, project_id: str, now: datetime) -> tuple[FollowupResult, str | None]:
    # First: the change of a frozen chat waits there, whatever became of the quote.
    await ensure_not_frozen(db, project_id, transaction=transaction)
    pending = pending_ref(db, project_id)
    quote_snap = await quote_doc_ref(db, project_id).get(transaction=transaction)
    pending_snap = await pending.get(transaction=transaction)
    if not pending_snap.exists:
        raise ProposalNotPendingError()
    quote: dict[str, Any] = (quote_snap.to_dict() or {}) if quote_snap.exists else {}
    dropped = FollowupResult(str(quote.get("status")), quote.get("quote_number"), notified=False), _DROPPED
    if not quote_snap.exists or ai_draft_action(quote.get("status"), quote.get("delivery_status")) != "relay":
        transaction.delete(pending)
        return dropped
    data: dict[str, Any] = pending_snap.to_dict() or {}
    if data.pop(STAGED_ON_VERSION, None) != int(quote.get("version") or 1):
        transaction.delete(pending)  # left from an earlier round of the quote
        return dropped
    try:
        # Sent now: the admin's "Applica" matches this creation time.
        staged = QuoteProposal.model_validate(data).model_copy(update={"created_at": now})
    except ValidationError:
        # Staged by an older release: dropped (409, the client writes the change again), never a 500 at each click.
        logger.warning("Pending client change no longer valid, dropped.",
                       extra={"quote_number": quote.get("quote_number")})
        transaction.delete(pending)
        return dropped
    result, queued_id = await _record_tx(transaction, db, project_id, now, quote=quote, stored=staged)
    transaction.delete(pending)
    return result, queued_id


async def send_pending_proposal(db: Any, project_id: str, now: datetime | None = None) -> FollowupResult:
    """The client pressed the card's button: the change waiting for it reaches the admin
    (proposal, request recorded, one email per version and status). Raises
    ProposalNotPendingError when nothing waits, QuoteNoLongerWithAdminError (and drops the
    change) when the admin sent or rejected the quote meanwhile."""
    when = now or utc_now()
    result, queued_id = await _transact(db, lambda tx: _send_tx(tx, db, project_id, when))
    if queued_id == _DROPPED:
        raise QuoteNoLongerWithAdminError()
    if queued_id:
        await outbox.dispatch_soon(db, queued_id, when)
    # The quote number only: the project id is the chat session id (an access token).
    logger.info("Client change sent to the admin.", extra={"quote_number": result.quote_number,
                                                            "notified": result.notified})
    return result
