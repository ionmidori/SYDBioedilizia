from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.core.money import Money
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.price_range import PriceEstimate, PricePrecision
from src.schemas.room import RoomType
from src.utils.datetime_utils import utc_now

# Canonical status lifecycle — transitions enforced by src/services/quote_state.py:
# draft → pending_review → in_review → approved → sent | rejected (deleted = soft delete)
QuoteStatusType = Literal[
    "draft", "pending_review", "in_review", "approved", "sent", "rejected", "deleted"
]

# Email delivery outcome, tracked separately from the review status.
QuoteDeliveryStatusType = Literal[
    "none", "queued", "sent", "delivered", "bounced", "complained", "failed"
]

QuoteChannelType = Literal["chat", "dashboard"]

class QuoteItem(BaseModel):
    model_config = {"extra": "forbid"}
    sku: str = Field(..., description="Unique Identifier from Master Price Book")
    description: str = Field(..., description="Item description")
    unit: str = Field(..., description="Measurement unit (mq, cad, m, etc.)")
    # allow_inf_nan=False: JSON `Infinity` is a 422 here, not a failure of the money arithmetic.
    qty: float = Field(..., ge=0, allow_inf_nan=False, description="Quantity to be executed")
    unit_price: float = Field(..., ge=0, allow_inf_nan=False, description="Price per unit")
    total: Money = Field(..., ge=0, description="qty x unit_price, to the cent (src/core/money.py)")
    ai_reasoning: str | None = Field(None, description="Why the AI suggested this item")
    category: str | None = Field(None, description="Category of the work (e.g., Demolitions)")
    manual_override: bool = Field(False, description="Whether the item was manually edited by admin")
    room_id: str | None = Field(None, description="Room section of the line (see QuoteRoom); None on a quote without rooms")
    # A line the price book lacks, priced from the regional prezzario (e.g. "Prezzario Regionale
    # Lazio 2023 · art. A 3.01.15.f."): the team's badge; never sent to the client.
    price_source: str | None = Field(None, max_length=200, description="Source of a price not from the SYD price book")
    # A container or trip line has a whole `qty`: without its m³, reading it again would count the
    # empty part as debris. Only the team reads it.
    debris_mc: float | None = Field(default=None, ge=0, allow_inf_nan=False, description="Debris the line takes away, in m³")


class QuoteRoom(BaseModel):
    """A section of a multi-room quote: one per room, plus "Generale" for the
    project-wide lines (src/services/room_aggregation.py)."""
    model_config = {"extra": "forbid"}
    room_id: str
    room_label: str
    room_type: RoomType
    floor_mq: float | None = Field(default=None, ge=0, allow_inf_nan=False, description="Floor area from the room brief")
    walls_mq: float | None = Field(default=None, ge=0, allow_inf_nan=False, description="Wall area from the room brief")
    room_subtotal: Money = Field(default=Decimal("0.00"), ge=0, description="Sum of the room's line totals (pre-VAT)")


class QuoteFinancials(BaseModel):
    """Totals computed by `src.core.money.compute_totals` (amounts to the cent)."""
    model_config = {"extra": "forbid"}
    subtotal: Money = Field(default=Decimal("0.00"))
    vat_rate: float = Field(0.22)
    vat_amount: Money = Field(default=Decimal("0.00"))
    grand_total: Money = Field(default=Decimal("0.00"))



# Why a work is quoted by hand (src/services/intervention_expansion.py, ManualWork):
# a package's work without a price-book line, an element taken off and put back,
# a client request outside the price book, a library line the live price book lacks.
ManualWorkOriginType = Literal["package", "reuse", "client_request", "price_book"]


class ManualWorkItem(BaseModel):
    """A work the technician quotes by hand (no price-book line computed it)."""
    model_config = {"extra": "forbid"}
    work: str = Field(..., description="The work, in Italian")
    room_id: str | None = Field(default=None, description="Quote section of the work; None on a quote without rooms")
    # Stored with the item: a room with only manual work has no quote section to name it.
    room_label: str | None = Field(default=None, description="Room name shown to the admin")
    origin: ManualWorkOriginType


# A quoted work the new draft reduces or drops. Its message names the work, maybe in the client's
# own words: the learning ledger replaces it (schemas/learning_ledger.py).
REDUCED_WORKS_KIND = "quoted_work_reduced"


class QuoteAiWarning(BaseModel):
    """Something in the AI draft the technician should check."""
    model_config = {"extra": "forbid"}
    # Open string (not a Literal): a stored draft must stay readable when the expansion adds a kind.
    kind: str = Field(..., description="Warning kind (src/services/intervention_expansion.py, WarningKind)")
    message: str = Field(..., description="What to check, in Italian")
    room_id: str | None = Field(default=None, description="Quote section the warning is about")
    room_label: str | None = Field(default=None, description="Room name shown to the admin")
    skus: list[str] = Field(default_factory=list, description="Price-book lines involved")


class QuoteRequest(BaseModel):
    """What the client asked for — shown to the admin in the quote dossier."""
    model_config = {"extra": "forbid"}
    summary: str | None = Field(default=None, description="AI summary of the requested works (Italian)")
    technical_notes: str | None = Field(default=None, description="Site notes from the project's construction details")
    address: str | None = Field(default=None, description="Site address")
    footage_sqm: float | None = Field(default=None, ge=0, description="Surface in square metres")
    # Left out of a dump when not said: a backend without these fields still reads the quote.
    floor_number: int | None = Field(
        default=None, ge=-2, le=60, exclude_if=lambda floor: floor is None, description="Floor, 0 = ground floor"
    )
    second_floor: int | None = Field(
        default=None, ge=-2, le=60, exclude_if=lambda floor: floor is None,
        description="The other floor of a home on two floors (floor_number is the lower one)",
    )
    has_elevator: bool | None = Field(
        default=None, exclude_if=lambda elevator: elevator is None, description="Whether the building has a lift"
    )
    budget_cap: float | None = Field(default=None, ge=0, description="Client budget cap in EUR")
    channel: QuoteChannelType | None = Field(default=None, description="Where the request started")
    session_id: str | None = Field(default=None, description="Chat session the draft was generated from")
    # Replaced by every AI draft (an empty list clears the previous draft's).
    manual_work: list[ManualWorkItem] = Field(default_factory=list, description="Works to quote by hand")
    ai_warnings: list[QuoteAiWarning] = Field(default_factory=list, description="AI draft points to check")


class ClientSnapshot(BaseModel):
    """Who asked for the quote, captured when the draft is created.

    A snapshot (not a live join) so the admin inbox can list and search
    quotes without a Firebase Auth call per row. GDPR erasure clears it.
    """
    model_config = {"extra": "forbid"}
    uid: str
    display_name: str | None = Field(default=None)
    email: str | None = Field(default=None)
    phone: str | None = Field(default=None)
    is_guest: bool = False
    captured_at: datetime = Field(default_factory=utc_now)


MediaKindType = Literal["input_photo", "render", "video", "link"]


class MediaRef(BaseModel):
    """A photo, render or link attached to the request.

    Stores the Storage object path, never a signed URL: signed URLs expire,
    fresh short-lived ones are minted on read from `blob_path`.
    """
    model_config = {"extra": "forbid"}
    media_id: str = Field(..., description="projects/{pid}/files document id")
    kind: MediaKindType
    blob_path: str | None = Field(default=None, description="Object path in the app bucket")
    external_url: str | None = Field(default=None, description="Only for kind=link (never fetched server-side)")
    mime: str | None = Field(default=None)
    label: str = Field(..., description="Human label, e.g. 'Foto 1', 'Render 2'")
    source_media_id: str | None = Field(default=None, description="Photo a render was generated from")
    created_at: datetime | None = Field(default=None)


RevisionActorType = Literal["ai", "admin", "system"]

RevisionChangeType = Literal["added", "removed", "changed"]


class RevisionChange(BaseModel):
    """One line-item difference between a revision and the previous one."""
    model_config = {"extra": "forbid"}
    change: RevisionChangeType
    sku: str
    room_id: str | None = Field(default=None, description="Room section of the line (multi-room quotes)")
    before: dict[str, Any] | None = Field(default=None, description="qty/unit_price/total/description before")
    after: dict[str, Any] | None = Field(default=None, description="qty/unit_price/total/description after")


class QuoteReview(BaseModel):
    """Admin review state: who holds the lock, who approved/rejected and why."""
    model_config = {"extra": "forbid"}
    locked_by: str | None = Field(default=None, description="Admin uid holding the review lock")
    locked_at: datetime | None = Field(default=None)
    approved_by: str | None = Field(default=None)
    approved_at: datetime | None = Field(default=None)
    approved_revision: int | None = Field(default=None, description="Version frozen by the approval")
    reason: str | None = Field(default=None, description="Last reject/reopen reason")


class ClientFollowup(BaseModel):
    """A change the client asked in the chat while the team had the quote
    (src/services/quote_followup.py): nothing was written to the items."""
    model_config = {"extra": "forbid"}
    requested_at: datetime
    count: int = Field(..., ge=1, description="Requests on this version")
    version: int = Field(..., ge=1, description="Quote version the requests were made on")


class RevisionRoomSpec(BaseModel):
    """The spec one quoted unit of an AI revision was expanded from (Phase 140 step 2)."""
    model_config = {"extra": "forbid"}
    # Quote section of the unit: a room, "Generale", or None for a chat without rooms.
    room_id: str | None
    spec: RoomInterventionSpec


class QuoteRevision(BaseModel):
    """Immutable snapshot at projects/{pid}/private_data/quote/revisions/{version}."""
    model_config = {"extra": "forbid"}
    version: int = Field(..., ge=1)
    items: list[QuoteItem] = Field(default_factory=list)
    rooms: list[QuoteRoom] = Field(default_factory=list)
    financials: QuoteFinancials = Field(default_factory=QuoteFinancials)  # type: ignore[arg-type]
    admin_notes: str | None = Field(default=None)
    actor_uid: str | None = Field(default=None)
    actor_kind: RevisionActorType
    reason: str | None = Field(default=None)
    diff: list[RevisionChange] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    # What the lines were computed from: on an AI revision, for the learning ledger; on a
    # restored one, for the next restore (services/applied_specs.py).
    # The room's own spec is rewritten even when no draft is, so the revision keeps
    # its copy. exclude=True: never in an API response (no TypeScript twin), so
    # build_revision writes it explicitly.
    specs: list[RevisionRoomSpec] = Field(default_factory=list, exclude=True)
    # AI revisions only: the price range of the draft (src/services/price_range.py).
    estimate: PriceEstimate | None = Field(default=None)


DeliveryRecordStatusType = Literal["queued", "sent", "delivered", "bounced", "complained", "failed"]


class DeliveryEventRecord(BaseModel):
    """A provider-reported outcome stored on the delivery (webhook)."""
    model_config = {"extra": "forbid"}
    event: str
    at: datetime
    detail: str | None = Field(default=None)


class QuoteDelivery(BaseModel):
    """projects/{pid}/private_data/quote/deliveries/{delivery_id}: one send of
    the approved PDF to one recipient (immutable recipient, mutable outcome)."""
    model_config = {"extra": "forbid"}
    delivery_id: str
    to: str
    cc: list[str] = Field(default_factory=list)
    subject: str | None = Field(default=None, description="Subject override (else the template subject)")
    message: str | None = Field(default=None, description="Optional note from the admin, added to the body")
    revision: int = Field(..., ge=1)
    pdf_blob_path: str
    status: DeliveryRecordStatusType = "queued"
    provider: str
    provider_message_id: str | None = Field(default=None)
    attempts: int = 0
    last_error: str | None = Field(default=None, description="Error type only — never the message body")
    events: list[DeliveryEventRecord] = Field(default_factory=list)
    created_by: str
    created_at: datetime
    sent_at: datetime | None = Field(default=None)
    updated_at: datetime | None = Field(default=None)


class QuoteSchema(BaseModel):
    id: str | None = None
    # Discriminator for the `private_data` collection-group query (admin inbox).
    doc_type: Literal["quote"] = "quote"
    project_id: str
    user_id: str
    # Human-readable reference, immutable once assigned (src/services/quote_numbering.py).
    quote_number: str | None = Field(default=None, description="e.g. PRV-2026-0042 — never contains personal data")
    quote_year: int | None = None
    quote_seq: int | None = None
    status: QuoteStatusType = Field("draft", description="See src/services/quote_state.py")
    delivery_status: QuoteDeliveryStatusType = "none"
    items: list[QuoteItem] = Field(default_factory=list)
    # Sections of a multi-room quote, in display order (empty: a quote without rooms).
    rooms: list[QuoteRoom] = Field(default_factory=list)
    financials: QuoteFinancials = Field(default_factory=QuoteFinancials)  # type: ignore[arg-type]
    # Price range of the AI draft, for the team; the client reads its precision only.
    estimate: PriceEstimate | PricePrecision | None = None
    admin_notes: str | None = None
    request: QuoteRequest | None = None
    client_snapshot: ClientSnapshot | None = None
    media: list[MediaRef] = Field(default_factory=list)
    # Lower-cased tokens (number, name, email) for the admin inbox search.
    search_keys: list[str] = Field(default_factory=list)
    review: QuoteReview | None = None
    client_followup: ClientFollowup | None = None
    # The revision in progress was opened by the client in the chat (Phase 139
    # PR-3): only then does the client history show it. Cleared when the admin
    # revises or reopens the quote (that work stays confidential).
    client_revision: bool | None = None
    # Last time the client sent the quote to the team (src/services/quote_submission.py).
    submitted_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    # Optimistic-concurrency token: bumped on every content change.
    version: int = 1
    # Written when a quote is approved (services/admin_quotes.approve + pdf render).
    # Typed here so stored approved quotes still validate under extra="forbid".
    pdf_url: str | None = None
    pdf_blob_path: str | None = None
    pdf_revision: int | None = None
    last_delivery_id: str | None = None
    sent_at: datetime | None = None
    admin_decision: str | None = None
    reviewed_by: str | None = None
    started_by: str | None = None
    delivered_at: datetime | None = None
    deleted_at: datetime | None = None

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ClientQuote(QuoteSchema):
    """GET /api/quote/{id}. For the owner the lines are told in words
    (services/client_quote_summary.py): code and unit blank, quantity and unit price 0.

    A response only, never stored: an older instance reads stored quotes with
    extra="forbid". Golden Sync: web_client/types/quote.ts → ClientQuote."""
    # Supplies the client buys for the works quoted; empty for the admin.
    not_included: list[str] = Field(default_factory=list)


# ── Client history of the house quote (GET /api/quote/{id}/history) ──────────

RevisionInProgressState = Literal["draft", "with_team", "rejected"]


class RevisionInProgress(BaseModel):
    """The next revision of a quote the client already received, before it is
    sent: what the client asked for, by room, WITHOUT prices (masked to 0).
    Golden Sync: web_client/types/quote.ts → RevisionInProgress."""
    model_config = {"extra": "forbid"}
    # draft: the client can send it to the team; with_team: the team has it;
    # rejected: the team declined it (a new request in the chat opens another).
    state: RevisionInProgressState
    items: list[QuoteItem] = Field(default_factory=list)
    rooms: list[QuoteRoom] = Field(default_factory=list)
    not_included: list[str] = Field(default_factory=list)


class QuoteHistoryItem(BaseModel):
    """A revision that reached the client. Golden Sync: types/quote.ts → QuoteHistoryItem."""
    model_config = {"extra": "forbid"}
    revision: int = Field(..., ge=1, description="Version of the quote that was emailed (Rev. N)")
    sent_at: datetime = Field(..., description="First time this revision left the provider")
    grand_total: Money
    pdf_available: bool = False


class QuoteHistoryResponse(BaseModel):
    """Golden Sync: web_client/types/quote.ts → QuoteHistory."""
    model_config = {"extra": "forbid"}
    in_progress: RevisionInProgress | None = None
    sent: list[QuoteHistoryItem] = Field(default_factory=list, description="Newest first")
