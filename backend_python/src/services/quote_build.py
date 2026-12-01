"""The draft of a quote from the expanded lines of its units (Phase 140, step 3).

One pipeline for both writers of the AI draft: the quote tool, after the
model's analysis, and the confirmation card, which recalculates without the
model. It prices the lines, merges the rooms into sections ("Generale" holds
the project-wide lines), computes the totals and the price range, and names the
room of each manual work and warning for the team. No I/O but the cached price
book; never logs the project id (for guests it is an access token).
"""
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from src.core.logger import get_logger
from src.core.money import line_total, sum_amounts
from src.schemas.intervention_spec import RoomInterventionSpec, StoredMeasureSource
from src.schemas.price_range import PriceEstimate
from src.schemas.quote import (
    ManualWorkItem,
    QuoteAiWarning,
    QuoteFinancials,
    QuoteRoom,
    QuoteSchema,
    RevisionRoomSpec,
)
from src.schemas.room import DEFAULT_ROOM_ID, RoomSchema
from src.services.intervention_expansion import Expansion
from src.services.price_range import PricedLine, estimate, load_price_range_policy
from src.services.pricing_service import PricingService
from src.services.quote_carry_over import (
    LEGACY_SECTION_ID,
    LEGACY_SECTION_LABEL,
    NOTHING_CARRIED,
    CarriedSections,
    CurrentQuote,
    sections_to_carry,
)
from src.services.room_aggregation import aggregate_rooms, load_rules, room_sections, with_subtotals

logger = get_logger(__name__)

# Below this grand total a draft of several lines usually means malformed AI output.
_SUSPICIOUS_GRAND_TOTAL = Decimal(100)


@dataclass(frozen=True)
class UnitBuild:
    """One quoted unit: a room, "Generale", or the whole chat of a project without rooms."""
    section_id: str | None  # quote section of its lines; None: a quote without sections
    label: str | None  # room name the team reads next to its manual work; None: no sections
    expansion: Expansion
    spec: RoomInterventionSpec | None  # what the lines were expanded from (None: no library)


@dataclass(frozen=True)
class BuiltDraft:
    quote: QuoteSchema
    manual_work: list[ManualWorkItem]
    ai_warnings: list[QuoteAiWarning]
    specs: list[RevisionRoomSpec]  # for the AI revision (learning ledger)


def price_book_units() -> dict[str, str]:
    """SKU → unit of the live price book, what `expand` checks the library lines against."""
    return {str(item["sku"]): str(item["unit"]) for item in PricingService.load_price_book()}


def _sources(spec: RoomInterventionSpec | None) -> dict[str, StoredMeasureSource]:
    return {m.name: m.source for m in spec.measures} if spec is not None else {}


def _manual_work(units: Sequence[UnitBuild]) -> list[ManualWorkItem]:
    return [
        ManualWorkItem(work=work.work, room_id=u.section_id, room_label=u.label, origin=work.origin)
        for u in units
        for work in u.expansion.manual_work
    ]


def _ai_warnings(units: Sequence[UnitBuild]) -> list[QuoteAiWarning]:
    return [
        QuoteAiWarning(
            kind=warning.kind, message=warning.message, room_id=u.section_id, room_label=u.label,
            skus=list(warning.skus),
        )
        for u in units
        for warning in u.expansion.warnings
    ]


def _estimate(units: Sequence[UnitBuild], financials: QuoteFinancials, manual_count: int) -> PriceEstimate | None:
    """The range of the draft, from each line's own price before the rooms are merged.

    Scaled by the final grand total over the sum of those prices, so the range is
    centred on the total the team reviews (merging and volume discounts included)."""
    book = {str(item["sku"]): item for item in PricingService.load_price_book()}
    priced = [
        PricedLine(line, line_total(line.qty, book[line.sku]["unit_price"]), _sources(u.spec))
        for u in units
        for line in u.expansion.lines
        if line.sku in book
    ]
    return estimate(
        priced,
        manual_count=manual_count,
        grand_total=financials.grand_total,
        subtotal=sum_amounts(p.amount for p in priced),
        policy=load_price_range_policy(),
    )


def _in_room_order(sections: Sequence[QuoteRoom], rooms: Sequence[RoomSchema]) -> list[QuoteRoom]:
    """The sections with the rooms' current names, in the project's room order:
    "Richiesta precedente" after the rooms, "Generale" last."""
    labels = {r.room_id: r.label for r in rooms}
    order = {r.room_id: i for i, r in enumerate(rooms) if r.room_id != DEFAULT_ROOM_ID}
    tail = {LEGACY_SECTION_ID: len(order), DEFAULT_ROOM_ID: len(order) + 1}
    renamed = [
        s.model_copy(update={"room_label": labels[s.room_id]})
        if s.room_id in labels and s.room_id != DEFAULT_ROOM_ID
        else s
        for s in sections
    ]
    return sorted(renamed, key=lambda s: order.get(s.room_id, tail.get(s.room_id, len(order))))


def build_draft(
    project_id: str,
    user_id: str,
    units: Sequence[UnitBuild],
    rooms: Sequence[RoomSchema],
    *,
    to_quote: bool,
    carried: CarriedSections = NOTHING_CARRIED,
) -> BuiltDraft:
    """The AI draft of `units`: one section per room when `to_quote` (the project
    has rooms to quote), `rooms` naming them; a quote without sections otherwise.

    `carried` (src/services/quote_carry_over.py) are the sections of the current
    quote the analysis did not touch: added unchanged after the new sections,
    with subtotals and totals recomputed on all the lines."""
    sku_list = [
        {"sku": line.sku, "qty": float(line.qty), "ai_reasoning": line.reasoning, "room_id": u.section_id}
        for u in units
        for line in u.expansion.lines
    ]
    quote = PricingService.create_quote_from_skus(project_id, user_id, sku_list)
    if to_quote:
        # A carried project-wide line (debris, site costs) joins the new ones: appended as it
        # is, it would be quoted twice. The team's edits stay as they are.
        project_wide = load_rules().project_wide_skus
        joined = [i for i in carried.items if i.sku in project_wide and not i.manual_override]
        kept = [i for i in carried.items if i.sku not in project_wide or i.manual_override]
        labels = {r.room_id: r.label for r in rooms} | {LEGACY_SECTION_ID: LEGACY_SECTION_LABEL}
        items = aggregate_rooms([*quote.items, *joined], labels)
        sections = room_sections(rooms, items)
        if not carried.empty:
            items = [*items, *kept]
            sections = with_subtotals(_in_room_order([*sections, *carried.rooms], rooms), items)
        quote = quote.model_copy(update={
            "items": items,
            "rooms": sections,
            "financials": PricingService.calculate_financials(items),
        })
    else:
        carried = NOTHING_CARRIED
    manual_work = [*_manual_work(units), *carried.manual_work]
    quote = quote.model_copy(update={"estimate": _estimate(units, quote.financials, len(manual_work))})
    if quote.financials.grand_total < _SUSPICIOUS_GRAND_TOTAL and len(quote.items) > 1:
        logger.warning(
            "[QuoteBuild] Suspicious grand total: verify the price book and the AI output.",
            extra={"grand_total": float(quote.financials.grand_total), "items": len(quote.items)},
        )
    return BuiltDraft(
        quote=quote,
        manual_work=manual_work,
        ai_warnings=[*_ai_warnings(units), *carried.warnings],
        specs=[RevisionRoomSpec(room_id=u.section_id, spec=u.spec) for u in units if u.spec is not None],
    )


def build_draft_keeping(
    project_id: str,
    user_id: str,
    units: Sequence[UnitBuild],
    rooms: Sequence[RoomSchema],
    *,
    to_quote: bool,
    current: CurrentQuote | None,
    archived_room_ids: set[str],
    keep_archived: bool,
    rest_of_home_quoted: bool,
) -> tuple[BuiltDraft, CarriedSections]:
    """`build_draft` keeping the sections of `current` the units do not replace
    (src/services/quote_carry_over.py): the draft and what was carried. Shared by
    the quote tool and the card's recalculation. The new draft's sections, "Generale"
    included, are known only once built; a unit without lines replaces its section too."""
    built = build_draft(project_id, user_id, units, rooms, to_quote=to_quote)
    if not to_quote or current is None:
        return built, NOTHING_CARRIED
    carried = sections_to_carry(
        current,
        {room.room_id for room in built.quote.rooms} | {u.section_id for u in units if u.section_id},
        {room.room_id for room in rooms},
        archived_room_ids,
        keep_archived=keep_archived,
        rest_of_home_quoted=rest_of_home_quoted,
    )
    if carried is NOTHING_CARRIED:
        return built, NOTHING_CARRIED
    logger.info(
        "[QuoteBuild] Sections carried over.",
        extra={"sections": [room.room_id for room in carried.rooms], "lines": len(carried.items)},
    )
    return build_draft(project_id, user_id, units, rooms, to_quote=True, carried=carried), carried
