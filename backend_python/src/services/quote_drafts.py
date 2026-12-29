"""
Persist an AI-generated quote draft without clobbering the admin's work.

Before Phase 128 `suggest_quote_items` did a plain `set()` on
`projects/{pid}/private_data/quote`: a second request in the chat silently
replaced items edited by the admin, and even reset an approved quote to
`draft`. Now the write runs in a Firestore transaction gated by
`quote_state.ai_draft_action`:

- no quote / soft-deleted  → create the draft and assign its PRV number;
- `draft`                  → update items + financials, keep number, notes
                             and creation date, bump `version`;
- `sent` / `rejected`      → the next revision of the same quote as a draft
                             (same number, `version + 1`, diff with the
                             previous one); what the client received stays;
- the team is working on it → no write; the caller relays the request to the
                             team (`quote_followup`).

The confirmation card (`editable_only`) may only create or update a draft: it
never opens a revision nor touches a quote the team has.

Every content change also writes an immutable revision
(`.../quote/revisions/{version}`), and the dossier data gathered outside the
transaction (client snapshot, site details, media) is stored with the draft.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from google.api_core.exceptions import GoogleAPIError
from google.cloud.firestore_v1 import DELETE_FIELD, FieldFilter, Query, async_transactional
from pydantic import ValidationError

from src.db.projects.freeze import ensure_not_frozen
from src.schemas.price_range import PriceEstimate
from src.schemas.quote import (
    ManualWorkItem,
    QuoteFinancials,
    QuoteItem,
    QuoteRequest,
    QuoteRevision,
    QuoteRoom,
    QuoteSchema,
    RevisionActorType,
    RevisionRoomSpec,
)
from src.schemas.site_details import SiteDetails
from src.services.client_profile import build_client_snapshot, build_search_keys, get_client_profile
from src.services.quote_carry_over import CurrentQuote, priced_labels
from src.services.quote_diff import diff_items
from src.services.quote_dossier import BUILDING_FIELDS, DossierInputs
from src.services.quote_numbering import allocate_quote_number
from src.services.quote_state import QuoteEvent, QuoteStatus, ai_draft_action, transition
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

REVISIONS_SUBCOLLECTION = "revisions"
# How many revisions back the last AI draft and the team's removals are looked for.
AI_REVISION_LOOKBACK = 20
CLIENT_REVISION_REASON = "Nuova richiesta del cliente in chat"

# Reads in the draft's transaction: False when the draft was computed from older data
# (STALE, the caller computes it again). Unlike `spec_store.TransactionGuard`, which raises.
DraftGuard = Callable[[Any], Awaitable[bool]]


class DraftSaveOutcome(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    REVISED = "revised"
    # Nothing written: the team is working on the quote.
    WITH_THE_TEAM = "with_the_team"
    # Nothing written: `editable_only` and the quote is no draft the client can change.
    NOT_EDITABLE = "not_editable"
    # Nothing written: the `guard` found the draft computed from older data (the card).
    STALE = "stale"


@dataclass(frozen=True)
class DraftSaveResult:
    outcome: DraftSaveOutcome
    status: str
    quote_number: str | None
    version: int
    # The client already received a version of this quote (a revision of it).
    sent_before: bool = False


@dataclass(frozen=True)
class QuoteStatusView:
    """Where the quote of a chat stands (no items): the agent's context and
    the quote tool's early exit read it outside any transaction."""
    status: str
    delivery_status: str | None
    quote_number: str | None
    version: int
    sent_before: bool
    # Precision of the draft's price range (the only part the client may read).
    precision: int | None = None
    # No line (a draft emptied by a full chat clear): nothing to send.
    empty: bool = False
    # The rooms the quote prices (a line or a hand-quoted work), in its order: the quote
    # agent asks what to change before re-analysing one of them.
    priced_sections: tuple[str, ...] = ()


def _priced_sections(data: dict[str, Any]) -> tuple[str, ...]:
    """The labels of the stored quote's rooms that carry a line or a hand-quoted work.
    Read from the raw document: a malformed entry is skipped, never an error."""
    request = data.get("request")
    manual = request.get("manual_work") if isinstance(request, dict) else None
    works = [*_listed(data.get("items")), *_listed(manual)]
    return tuple(priced_labels(
        (w.get("room_id") for w in works),
        ((r.get("room_id"), r.get("room_label")) for r in _listed(data.get("rooms"))),
    ))


def _listed(value: Any) -> list[dict[str, Any]]:
    """The dict entries of a stored list ([] for anything else)."""
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def quote_doc_ref(db: Any, project_id: str) -> Any:
    return db.collection("projects").document(project_id).collection("private_data").document("quote")


def revision_ref(quote_ref: Any, version: int) -> Any:
    return quote_ref.collection(REVISIONS_SUBCOLLECTION).document(str(version))


async def read_recent_revisions(transaction: Any, quote_ref: Any, up_to: int) -> list[dict[str, Any]]:
    """The last `AI_REVISION_LOOKBACK` revisions with version <= `up_to`, newest first
    (one-field query: no composite index)."""
    query = (
        quote_ref.collection(REVISIONS_SUBCOLLECTION)
        .where(filter=FieldFilter("version", "<=", up_to))
        .order_by("version", direction=Query.DESCENDING)
        .limit(AI_REVISION_LOOKBACK)
    )
    return [snap.to_dict() or {} for snap in await query.get(transaction=transaction)]


def build_revision(
    version: int,
    items: list[QuoteItem],
    financials: QuoteFinancials,
    admin_notes: str | None,
    actor_kind: RevisionActorType,
    actor_uid: str | None,
    when: datetime,
    reason: str | None = None,
    rooms: list[QuoteRoom] | None = None,
    specs: Sequence[RevisionRoomSpec] = (),
    estimate: PriceEstimate | None = None,
) -> dict[str, Any]:
    revision = QuoteRevision(
        version=version,
        items=items,
        rooms=rooms or [],
        financials=financials,
        admin_notes=admin_notes,
        actor_kind=actor_kind,
        actor_uid=actor_uid,
        reason=reason,
        created_at=when,
        specs=list(specs),
        estimate=estimate,
    )
    # `specs` is excluded from every dump (API): stored by hand, room_id None included.
    return revision.model_dump(exclude_none=True) | {"specs": [spec.model_dump() for spec in revision.specs]}


def _merged_request(request: QuoteRequest, dossier: DossierInputs) -> dict[str, Any]:
    """Site details from the project, then what this generation knows."""
    merged = {**dossier.request_details, **request.model_dump(exclude_none=True)}
    return QuoteRequest(**merged).model_dump(exclude_none=True)


async def apply_ai_draft(
    transaction: Any,
    db: Any,
    project_id: str,
    quote: QuoteSchema,
    request: QuoteRequest,
    when: datetime,
    dossier: DossierInputs | None = None,
    specs: Sequence[RevisionRoomSpec] = (),
    *,
    editable_only: bool = False,
    guard: DraftGuard | None = None,
) -> DraftSaveResult:
    """Transaction body (reads first, then writes). Separate from the
    `@async_transactional` wrapper so the decision logic is unit-testable.

    `specs`: what the AI lines were expanded from, kept on the AI revision.
    `editable_only`: only create or update a draft (NOT_EDITABLE otherwise).
    `guard`: read in the transaction before any write; False → STALE, nothing written.
    ChatFrozen, nothing written: the client opened another chat (a reply still running)."""
    await ensure_not_frozen(db, project_id, transaction=transaction)
    dossier = dossier or DossierInputs()
    ref = quote_doc_ref(db, project_id)
    snap = await ref.get(transaction=transaction)
    current: dict[str, Any] = (snap.to_dict() or {}) if snap.exists else {}
    current_status = current.get("status") if snap.exists else None
    action = ai_draft_action(current_status, current.get("delivery_status"))
    current_version = int(current.get("version") or 1)
    sent_before = bool(current.get("sent_at"))

    if editable_only and action in ("revise", "relay"):
        return DraftSaveResult(
            DraftSaveOutcome.NOT_EDITABLE, str(current_status), current.get("quote_number"), current_version,
            sent_before,
        )
    if action == "relay":
        return DraftSaveResult(
            DraftSaveOutcome.WITH_THE_TEAM, str(current_status), current.get("quote_number"), current_version,
            sent_before,
        )
    # Before the quote number is allocated: that is a read and a write too.
    if guard is not None and not await guard(transaction):
        return DraftSaveResult(
            DraftSaveOutcome.STALE, str(current_status), current.get("quote_number"), current_version, sent_before
        )

    media = [m.model_dump(exclude_none=True) for m in dossier.media]

    if action == "create":
        number = await allocate_quote_number(transaction, db, when)
        payload = quote.model_dump(exclude_none=True)
        payload.update(
            {
                "status": "draft",
                "version": 1,
                "created_at": when,
                "updated_at": when,
                "quote_number": number.formatted,
                "quote_year": number.year,
                "quote_seq": number.seq,
                "request": _merged_request(request, dossier),
                "media": media,
                "search_keys": build_search_keys(number.formatted, dossier.client_snapshot),
            }
        )
        if dossier.client_snapshot is not None:
            payload["client_snapshot"] = dossier.client_snapshot.model_dump(exclude_none=True)
        # A soft-deleted quote is replaced wholesale: it was a different request.
        transaction.set(ref, payload)
        transaction.set(
            revision_ref(ref, 1),
            build_revision(
                1, quote.items, quote.financials, None, "ai", None, when,
                rooms=quote.rooms, specs=specs, estimate=_team_estimate(quote),
            ),
        )
        return DraftSaveResult(DraftSaveOutcome.CREATED, "draft", number.formatted, 1)

    # "update" refreshes an unsubmitted draft; "revise" opens the next revision
    # of a sent/rejected quote. Both write the AI content as version n+1.
    version = current_version + 1
    merged = _merged_request(request, dossier)
    # The house was read: a floor or lift it no longer holds leaves the quote too.
    gone = () if dossier.site == SiteDetails() else tuple(f for f in BUILDING_FIELDS if f not in merged)
    updates: dict[str, Any] = {
        "items": [item.model_dump(exclude_none=True) for item in quote.items],
        # Replaced, not merged: a quote regenerated without rooms has no sections.
        "rooms": [room.model_dump(exclude_none=True) for room in quote.rooms],
        "financials": quote.financials.model_dump(),
        # Replaced too: a draft without a range (no library) keeps no stale one.
        "estimate": estimate.model_dump() if (estimate := _team_estimate(quote)) is not None else DELETE_FIELD,
        "user_id": quote.user_id,
        "doc_type": "quote",
        "updated_at": when,
        "version": version,
        "media": media,
        # Dotted paths: never wipe request fields written elsewhere.
        **{f"request.{k}": v for k, v in merged.items()},
        **{f"request.{k}": DELETE_FIELD for k in gone},
    }
    quote_number = current.get("quote_number")
    if not quote_number:
        # Legacy draft created before numbering existed.
        number = await allocate_quote_number(transaction, db, when)
        quote_number = number.formatted
        updates.update({"quote_number": quote_number, "quote_year": number.year, "quote_seq": number.seq})

    snapshot = dossier.client_snapshot
    if snapshot is not None:
        updates["client_snapshot"] = snapshot.model_dump(exclude_none=True)
    updates["search_keys"] = build_search_keys(quote_number, snapshot)

    revision = build_revision(
        version, quote.items, quote.financials, current.get("admin_notes"), "ai", None, when,
        rooms=quote.rooms, specs=specs, estimate=_team_estimate(quote),
    )
    if action == "revise":
        updates.update(_revision_updates(str(current_status)))
        revision["reason"] = CLIENT_REVISION_REASON
        revision["diff"] = [
            c.model_dump(exclude_none=True) for c in diff_items(current.get("items") or [], updates["items"])
        ]

    transaction.update(ref, updates)
    transaction.set(revision_ref(ref, version), revision)
    outcome = DraftSaveOutcome.REVISED if action == "revise" else DraftSaveOutcome.UPDATED
    return DraftSaveResult(outcome, "draft", quote_number, version, sent_before)


def _revision_updates(current_status: str) -> dict[str, Any]:
    """Back to a draft the client submits again, no longer approved. The sent
    copy (`sent_at`, PDF, deliveries) is untouched: the client keeps seeing the
    quote they received until the team sends the new revision."""
    return {
        "status": transition(current_status, QuoteEvent.CLIENT_REVISE).value,
        "admin_decision": DELETE_FIELD,
        "review.approved_revision": DELETE_FIELD,
        "review.approved_by": DELETE_FIELD,
        "review.approved_at": DELETE_FIELD,
        "client_followup": DELETE_FIELD,
        "client_revision": True,
    }


async def read_quote_status(db: Any, project_id: str, *, transaction: Any | None = None) -> QuoteStatusView | None:
    """The quote of `project_id`, or None when there is none (or it was deleted);
    with `transaction`, the transaction's read of it."""
    snap = await quote_doc_ref(db, project_id).get(transaction=transaction)
    data: dict[str, Any] = (snap.to_dict() or {}) if snap.exists else {}
    status = data.get("status")
    if not snap.exists or status == QuoteStatus.DELETED:
        return None
    return QuoteStatusView(
        status=str(status),
        delivery_status=data.get("delivery_status"),
        quote_number=data.get("quote_number"),
        version=int(data.get("version") or 1),
        sent_before=bool(data.get("sent_at")),
        precision=(data.get("estimate") or {}).get("precision"),
        empty=not data.get("items"),
        priced_sections=_priced_sections(data),
    )


async def _taken_out(quote_ref: Any, version: int) -> dict[tuple[str | None, str], datetime]:
    """`CurrentQuote.taken_out`, from the revisions up to `version`: what an edit of the team no
    longer has of the revision before it, until a later one has it again. Empty when they cannot
    be read: the quote is recomputed all the same."""
    try:
        revisions = await read_recent_revisions(None, quote_ref, version)
    except GoogleAPIError as exc:
        logger.warning("[QuoteDrafts] Revisions not readable.", extra={"error_type": type(exc).__name__})
        return {}
    taken: dict[tuple[str | None, str], datetime] = {}
    before: set[tuple[str | None, str]] = set()
    for revision in reversed(revisions):
        lines = {(i.get("room_id"), str(i.get("sku"))) for i in _listed(revision.get("items"))}
        when = revision.get("created_at")
        if revision.get("actor_kind") == "admin" and isinstance(when, datetime):
            taken |= dict.fromkeys(before - lines, when)
        else:
            # A room the client took out or cleared starts again, if they ask for it later.
            left = {section for section, _ in before} - {section for section, _ in lines}
            taken = {line: at for line, at in taken.items() if line[0] not in left}
        taken = {line: at for line, at in taken.items() if line not in lines}
        before = lines
    return taken


async def read_current_quote(db: Any, project_id: str) -> CurrentQuote | None:
    """The lines, sections and hand-quoted work of the stored quote, for the
    sections a new AI draft keeps (src/services/quote_carry_over.py). None when
    there is no quote, it was deleted, it cannot be read or a line does not
    validate: better no carry-over than a wrong one (or a failed quote)."""
    try:
        snap = await quote_doc_ref(db, project_id).get()
    except GoogleAPIError as exc:
        logger.warning(
            "[QuoteDrafts] Current quote not readable: no section carried over.",
            extra={"error_type": type(exc).__name__},
        )
        return None
    data: dict[str, Any] = (snap.to_dict() or {}) if snap.exists else {}
    if not snap.exists or data.get("status") == QuoteStatus.DELETED:
        return None
    version = int(data.get("version") or 1)
    taken_out = await _taken_out(quote_doc_ref(db, project_id), version)
    try:
        return CurrentQuote(
            version=version,
            taken_out=taken_out,
            items=[QuoteItem.model_validate(i) for i in data.get("items") or []],
            rooms=[QuoteRoom.model_validate(r) for r in data.get("rooms") or []],
            manual_work=[
                ManualWorkItem.model_validate(m) for m in (data.get("request") or {}).get("manual_work") or []
            ],
        )
    except ValidationError as exc:
        # No project id: it may be a guest's session id (an access token).
        logger.warning(
            "[QuoteDrafts] Current quote not readable: no section carried over.",
            extra={"errors": exc.error_count()},
        )
        return None


def _team_estimate(quote: QuoteSchema) -> PriceEstimate | None:
    """The draft's range with its amounts: what a writer stores. The client's view
    (precision only) never comes back as a draft."""
    return quote.estimate if isinstance(quote.estimate, PriceEstimate) else None


async def save_ai_draft(
    db: Any,
    project_id: str,
    quote: QuoteSchema,
    request: QuoteRequest,
    now: datetime | None = None,
    dossier: DossierInputs | None = None,
    specs: Sequence[RevisionRoomSpec] = (),
    *,
    editable_only: bool = False,
    guard: DraftGuard | None = None,
) -> DraftSaveResult:
    """Create or refresh the AI draft for `project_id` atomically (see `apply_ai_draft`)."""
    when = now or utc_now()

    @async_transactional
    async def _txn(transaction: Any) -> DraftSaveResult:
        return await apply_ai_draft(
            transaction, db, project_id, quote, request, when, dossier, specs,
            editable_only=editable_only, guard=guard,
        )

    result = await _txn(db.transaction())
    logger.info(
        "[QuoteDraft] AI draft %s",
        result.outcome.value,
        # quote_number is the correlation key: never the project id (= chat
        # session id, an access token for guests — CodeQL py/clear-text-logging).
        extra={"quote_number": result.quote_number, "status": result.status},
    )
    return result


async def refresh_quote_owner(db: Any, project_id: str, new_user_id: str) -> None:
    """After a guest → registered claim: point the quote at the new owner and
    refresh the client snapshot (the guest had no name/email). Best-effort:
    the claim itself already succeeded."""
    ref = quote_doc_ref(db, project_id)
    try:
        snap = await ref.get()
        if not snap.exists:
            return
        data = snap.to_dict() or {}
        profile = await get_client_profile(new_user_id)
        snapshot = build_client_snapshot(new_user_id, profile, utc_now())
        await ref.update(
            {
                "user_id": new_user_id,
                "client_snapshot": snapshot.model_dump(exclude_none=True),
                "search_keys": build_search_keys(data.get("quote_number"), snapshot),
            }
        )
    except Exception as exc:  # noqa: BLE001 — never fail a completed claim on enrichment
        logger.warning(
            "[QuoteDraft] Quote owner refresh after claim failed", extra={"error_type": type(exc).__name__}
        )
