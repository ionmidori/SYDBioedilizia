"""The draft of a quote from the expanded lines of its units (Phase 140, step 3).

One pipeline for both writers of the AI draft: the quote tool, after the
model's analysis, and the confirmation card, which recalculates without the
model. It prices the lines, merges the rooms into sections ("Generale" holds
the project-wide lines), computes the totals and the price range, and names the
room of each manual work and warning for the team. No I/O but the cached price
book; never logs the project id (for guests it is an access token).
"""
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from src.core.config import settings
from src.core.logger import get_logger
from src.core.money import Amount, line_total, sum_amounts, sum_quantities, to_decimal
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.intervention_spec import ClientRequest, PrezzarioLine, RoomInterventionSpec, StoredMeasureSource
from src.schemas.price_range import PriceEstimate
from src.schemas.quote import (
    ManualWorkItem,
    QuoteAiWarning,
    QuoteFinancials,
    QuoteItem,
    QuoteRoom,
    QuoteSchema,
    RevisionRoomSpec,
)
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.schemas.windows import StoredWindow
from src.services.assembly_library import load_library
from src.services.client_requests import request_warnings, without_forbidden
from src.services.insight_engine import InsightAnalysis
from src.services.intervention_expansion import (
    TAKEN_OUT_AGAIN_KIND,
    ExpandedLine,
    Expansion,
    ExpansionWarning,
    expand,
)
from src.services.package_choices import live_requests
from src.services.price_book_update import successors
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
from src.services.quoted_works import team_line_checks
from src.services.room_aggregation import (
    aggregate_rooms,
    debris_volume_mc,
    load_rules,
    merge_room_less_debris,
    room_sections,
    take_debris_out,
    with_subtotals,
)
from src.services.spec_confirmation import analysis_from_spec, spec_measures, team_checks
from src.services.window_measures import PRICED_WINDOW_SKUS, window_measures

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


def stored_prezzario(spec: RoomInterventionSpec) -> list[PrezzarioLine]:
    """The prezzario lines of a stored spec, none when the fallback is switched off: its
    works go back to the technician on the next recalculation."""
    return spec.prezzario_lines if settings.PREZZARIO_FALLBACK_ENABLED else []


def _sources(spec: RoomInterventionSpec | None) -> dict[str, StoredMeasureSource]:
    """Where each measure of the spec comes from, the windows' computed ones included."""
    if spec is None:
        return {}
    computed = window_measures(spec.windows) if spec.windows else {}
    return {**{name: source for name, (_, source) in computed.items()}, **{m.name: m.source for m in spec.measures}}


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


def _unit_price(line: ExpandedLine, book: Mapping[str, Mapping[str, Any]]) -> Decimal | float | None:
    """The line's own price (a prezzario line), else the price book's; None: not priced."""
    if line.unit_price is not None:
        return line.unit_price
    item = book.get(line.sku)
    return item["unit_price"] if item is not None else None


def _priced_line(line: ExpandedLine, section_id: str | None) -> dict[str, Any]:
    """What `PricingService.create_quote_from_skus` prices: a prezzario line with its own price."""
    data: dict[str, Any] = {"sku": line.sku, "qty": float(line.qty), "ai_reasoning": line.reasoning, "room_id": section_id}
    if line.origin == "prezzario":
        data |= {
            "unit_price": line.unit_price, "unit": line.unit, "description": line.description,
            "price_source": line.price_source,
        }
    return data


def _estimate(units: Sequence[UnitBuild], financials: QuoteFinancials, manual_count: int) -> PriceEstimate | None:
    """The range of the draft, from each line's own price before the rooms are merged.

    Scaled by the final grand total over the sum of those prices, so the range is
    centred on the total the team reviews (merging and volume discounts included)."""
    book = {str(item["sku"]): item for item in PricingService.load_price_book()}
    priced = [
        PricedLine(line, line_total(line.qty, price), _sources(u.spec))
        for u in units
        for line in u.expansion.lines
        if (price := _unit_price(line, book)) is not None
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


_CHECK_ERRORS = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError)


def _check_failed(exc: Exception) -> ExpansionWarning:
    # The type alone: the error may quote the client's words.
    logger.warning("[QuoteBuild] Client requests not checked.", extra={"error_type": type(exc).__name__})
    return ExpansionWarning("admin_check", "Controllo delle richieste del cliente non riuscito: verificare in chat.")


def section_skus(current: CurrentQuote | None, section_id: str | None, *, has_quote: bool) -> frozenset[str] | None:
    """The codes the current quote has in a section (None: a chat without rooms), the team's
    lines included; None when there is a quote and it cannot be read (`read_current_quote`)."""
    if current is None:
        return None if has_quote else frozenset()
    return frozenset(item.sku for item in current.items if item.room_id == section_id)


def expand_checked(
    analysis: InsightAnalysis,
    library: AssemblyLibrary,
    book_units: Mapping[str, str],
    measures: Mapping[str, Decimal],
    requests: Sequence[ClientRequest],
    *,
    quoted_skus: Collection[str] | None = None,
    room_type: str | None = None,
    prezzario: Sequence[PrezzarioLine] = (),
    unsettled: Collection[str] = (),
    windows: Sequence[StoredWindow] = (),
) -> Expansion:
    """`expand`, with the draft checked against the register of the client's `requests`: every
    path to a quote's lines goes through here. The outcome is never stored, it is computed each
    time. `quoted_skus`: what the room's quote has already (`section_skus`), never taken out.
    A check that breaks never fails the quote: the technician is told to read the chat."""
    try:
        allowed, found = without_forbidden(analysis, requests, quoted_skus, book_units)
    except _CHECK_ERRORS as exc:
        allowed, found = analysis, [_check_failed(exc)]
    expansion = expand(
        allowed, library, book_units, measures, room_type=room_type, prezzario=prezzario, unsettled=unsettled,
        windows=windows,
    )
    try:
        found += request_warnings(requests, expansion, allowed, library, book_units)
    except _CHECK_ERRORS as exc:
        found.append(_check_failed(exc))
    return replace(expansion, warnings=[*expansion.warnings, *dict.fromkeys(found)])


_OLDER_LIBRARY = "Prezzi e pacchetti aggiornati: ricontrollare caldaia, infissi, cappa e vecchia cucina"


def _older_library(stored: str, current: str) -> bool:
    """Whether a spec was computed with an earlier major version of the packages."""
    old, new = stored.split(".")[0], current.split(".")[0]
    return old.isdigit() and new.isdigit() and int(old) < int(new)


def expand_stored_spec(
    spec: RoomInterventionSpec,
    library: AssemblyLibrary,
    book_units: Mapping[str, str],
    *,
    room_type: str | None = None,
    quoted_skus: Collection[str] | None = None,
) -> Expansion:
    """Deterministic expansion of a stored spec (0 ms, no LLM), checked against its register of
    requests (`expand_checked`), with its team checks once each, and one more when the packages
    changed since (`_older_library`).
    `room_type`: items of another room, stored before P0.3, are quoted by hand;
    `quoted_skus`: see `expand_checked`."""
    expansion = expand_checked(
        analysis_from_spec(spec, ""), library, book_units, spec_measures(spec), live_requests(spec, library),
        quoted_skus=quoted_skus, room_type=room_type, prezzario=stored_prezzario(spec), unsettled=spec.conflicts,
        windows=spec.windows,
    )
    shown = {w.message for w in expansion.warnings if w.kind == "admin_check"}
    notes = [*team_checks(spec), *([_OLDER_LIBRARY] if _older_library(spec.library_version, library.version) else [])]
    checks = [ExpansionWarning("admin_check", note) for note in dict.fromkeys(notes) if note not in shown]
    return replace(expansion, warnings=[*expansion.warnings, *checks])


def without_removed(
    expansion: Expansion, spec: RoomInterventionSpec, current: CurrentQuote | None, section_id: str | None
) -> Expansion:
    """The lines of a room, computed from its `spec`, but the ones the team deleted or moved to
    another section (`CurrentQuote.taken_out`; a project-wide line is looked for in "Generale").
    A line taken out on a replaced code stays out under the codes that take its place (`successors`),
    with a check for the team: one new code may stand for more than the line it took out.
    Debris is one group: with none of its codes left in the quote, a removed one takes the room's
    debris out; while one is left, the debris is recalculated, with a check.
    `section_id` None: a chat without rooms, one section for every line.
    When the analysis that made the spec is newer than the edit, the team is told: only they
    can tell the client's new request from the model repeating itself."""
    if current is None:
        return expansion
    project_wide = load_rules().project_wide_skus if section_id is not None else frozenset[str]()
    by_hand = {work.sku for work in expansion.manual_work if work.sku is not None}
    given = {line.sku for line in expansion.lines} | by_hand
    own = {i.sku for i in current.items if i.room_id == section_id and i.manual_override}
    gone, given_again = set[str](), list[str]()
    replaced: dict[str, list[tuple[str, datetime]]] = {}  # new code -> the lines taken out it replaces
    for (section, sku), when in current.taken_out.items():
        if section != (DEFAULT_ROOM_ID if sku in project_wide else section_id):
            continue
        gone.add(sku)
        if sku in given:
            if spec.generated_at > when:
                given_again.append(sku)
            continue
        for new in successors(sku, in_room=section_id is not None) & given - own:
            replaced.setdefault(new, []).append((sku, when))
    debris = load_rules().debris_skus
    home = DEFAULT_ROOM_ID if section_id is not None else None
    removed = {sku: when for (section, sku), when in current.taken_out.items() if section == home and sku in debris}
    recalculated: list[str] = []
    if removed:
        left = {item.sku for item in current.items if item.room_id == home and item.sku in debris}
        if left:
            gone -= debris
            given_again = [sku for sku in given_again if sku not in debris]
            if given & debris:
                recalculated = sorted(removed.keys() - left)
        else:
            for sku in given & debris - removed.keys():
                replaced.setdefault(sku, []).extend(removed.items())
            gone |= debris
    gone |= replaced.keys()
    # A work quoted by hand stands for its code: the team's line on it, or its removal, settles
    # it, and so does the team's line of "Generale" on a code of the whole home.
    home_own = {i.sku for i in current.items if i.room_id == DEFAULT_ROOM_ID and i.manual_override}
    after_team: dict[str, list[str]] = {}  # work by hand -> the lines the team corrected that it replaces
    for sku in sorted(own):
        for new in successors(sku, in_room=section_id is not None) & by_hand - own - gone:
            after_team.setdefault(new, []).append(sku)
    settled = by_hand & (own | gone | (home_own & project_wide) | after_team.keys())
    return replace(
        expansion,
        lines=[line for line in expansion.lines if line.sku not in gone],
        manual_work=[work for work in expansion.manual_work if work.sku not in settled],
        warnings=[
            *(w for w in expansion.warnings if not w.skus or not (gone | settled).issuperset(w.skus)),
            *(ExpansionWarning(TAKEN_OUT_AGAIN_KIND, _taken_out_note(sku), (sku,)) for sku in given_again),
            *(
                ExpansionWarning(
                    TAKEN_OUT_AGAIN_KIND if spec.generated_at > min(when for _, when in old) else "admin_check",
                    _replaced_note(new, [sku for sku, _ in old]),
                    (new,),
                )
                for new, old in sorted(replaced.items())
            ),
            *(ExpansionWarning("admin_check", _recalculated_note(sku), (sku,)) for sku in recalculated),
            *(
                ExpansionWarning("admin_check", _corrected_note(new, old), (new,))
                for new, old in sorted(after_team.items())
            ),
        ],
    )


def _taken_out_note(sku: str) -> str:
    return (
        f"{sku}: riga tolta o spostata da SYD, riproposta dalla nuova analisi e lasciata fuori: "
        "verificare se il cliente la chiede di nuovo"
    )


def _replaced_note(new: str, old: Sequence[str]) -> str:
    return (
        f"{new}: sostituisce {', '.join(sorted(old))}, che SYD aveva tolto, quindi è lasciata fuori: "
        "verificare se resta qualcosa da quotare a mano"
    )


def _corrected_note(new: str, old: Sequence[str]) -> str:
    return (
        f"{new}: sostituisce {', '.join(old)}, che SYD aveva modificato, quindi non è aggiunta: "
        "verificare se resta qualcosa da quotare a mano"
    )


def _recalculated_note(sku: str) -> str:
    return f"{sku}: tolta da SYD, ma il preventivo ha ancora altre macerie, ricalcolate: verificare"


def _without_superseded(
    items: list[QuoteItem], overrides: Sequence[QuoteItem], beside: Collection[tuple[str | None, str]],
    labels: Mapping[str, str],
) -> tuple[list[QuoteItem], list[QuoteAiWarning]]:
    """A line the team corrected on a replaced code stands for its new codes (`successors`): the
    computed ones go, so the work is not counted twice, and the team is told. Not when the draft
    still computes the old code, nor when the team's line is one more beside a computed one.
    A corrected debris line stands for the whole group: the other code goes too, unless the quote
    has it beside (then it stays, with a check)."""
    project_wide, debris = load_rules().project_wide_skus, load_rules().debris_skus
    computed = {(i.room_id, i.sku) for i in items}
    kept, warnings = items, list[QuoteAiWarning]()
    for override in overrides:
        room = override.room_id
        if override.sku in debris:
            new = debris - {override.sku}
            if (room, override.sku) in beside:
                continue
            if kept_beside := sorted(sku for sku in new if (room, sku) in beside and (room, sku) in computed):
                warnings.append(QuoteAiWarning(
                    kind="admin_check",
                    message=(
                        f"{override.sku}: riga modificata da SYD accanto a {', '.join(kept_beside)} calcolata: "
                        "verificare che le macerie non siano contate due volte"
                    ),
                    room_id=room, room_label=labels.get(room) if room else None,
                    skus=[override.sku, *kept_beside],
                ))
                continue
        else:
            new = successors(override.sku, in_room=room is not None)
            if (room, override.sku) in computed or any((room, sku) in beside for sku in (override.sku, *new)):
                continue
        # The home has one of it ("Generale"): its new codes are superseded in every section.
        anywhere = room == DEFAULT_ROOM_ID and override.sku in project_wide
        superseded = [i for i in kept if i.sku in new and not i.manual_override and (anywhere or i.room_id == room)]
        if not superseded:
            continue
        kept = [i for i in kept if i not in superseded]
        skus = sorted({i.sku for i in superseded})
        warnings.append(QuoteAiWarning(
            kind="admin_check",
            message=(
                f"{override.sku}: riga modificata da SYD, lasciata com'è. La voce nuova che la sostituisce "
                f"({', '.join(skus)}) non è aggiunta: verificare se resta qualcosa da quotare a mano"
            ),
            room_id=room, room_label=labels.get(room) if room else None, skus=[override.sku, *skus],
        ))
    return kept, warnings


_DISPOSAL_SKU = "DEM-004"
_DISPOSAL_BESIDE_WINDOWS = "Lo smaltimento degli infissi è già nel prezzo a mq: verificare"


def _disposal_beside_windows(
    items: Sequence[QuoteItem], labels: Mapping[str, str], said: Sequence[QuoteAiWarning]
) -> list[QuoteAiWarning]:
    """The window prices include taking the old ones away: a disposal line in a room that has
    one of them, asked by the model or corrected by the team, may count it twice. Only
    flagged: it may be an outside door."""
    with_windows = {i.room_id for i in items if i.sku in PRICED_WINDOW_SKUS}
    rooms = dict.fromkeys(i.room_id for i in items if i.sku == _DISPOSAL_SKU and i.room_id in with_windows)
    already = {(w.room_id, w.message) for w in said}
    return [
        QuoteAiWarning(
            kind="admin_check", message=_DISPOSAL_BESIDE_WINDOWS, room_id=room,
            room_label=labels.get(room) if room else None, skus=[_DISPOSAL_SKU],
        )
        for room in rooms if (room, _DISPOSAL_BESIDE_WINDOWS) not in already
    ]


def _apply_manual_overrides(
    items: list[QuoteItem], overrides: Sequence[QuoteItem], beside: Collection[tuple[str | None, str]] = ()
) -> list[QuoteItem]:
    """Overlay team-edited lines (`manual_override=True`) onto re-expanded carried rooms.
    `beside`: the (room, SKU) the quote has as a line of its own too: the team's is another one."""
    out = list(items)
    for override in overrides:
        match = next(
            (
                idx for idx, item in enumerate(out)
                if item.room_id == override.room_id and item.sku == override.sku and not item.manual_override
                and (item.room_id, item.sku) not in beside
            ),
            None,
        )
        if match is not None:
            out[match] = override
        else:
            out.append(override)
    return out


def _reexpand_carried_units(
    units: Sequence[UnitBuild],
    rooms: Sequence[RoomSchema],
    current: CurrentQuote,
    archived_room_ids: set[str],
    keep_archived: bool,
    stored_specs: Mapping[str, RoomInterventionSpec] | None,
) -> list[UnitBuild]:
    """Re-expand untouched rooms that have a stored `RoomInterventionSpec` so they join
    pre-aggregation (`SMAL-001`, singletons, volume discounts, and `PriceEstimate`)."""
    if not stored_specs:
        return []
    library = load_library()
    if library is None:
        return []
    analysed_ids = {u.section_id for u in units if u.section_id}
    current_section_ids = (
        {i.room_id for i in current.items if i.room_id}
        | {r.room_id for r in current.rooms if r.room_id}
        | {w.room_id for w in current.manual_work if w.room_id}
    )
    project_wide = load_rules().project_wide_skus
    book_units = price_book_units()
    reexpanded: list[UnitBuild] = []
    for room in rooms:
        rid = room.room_id
        if rid == DEFAULT_ROOM_ID or rid in analysed_ids or rid not in stored_specs:
            continue
        if rid in archived_room_ids and not keep_archived:
            continue
        spec = stored_specs[rid]
        expansion = expand_stored_spec(
            spec, library, book_units, room_type=room.room_type, quoted_skus=section_skus(current, rid, has_quote=True),
        )
        if not (expansion.lines or expansion.manual_work):
            continue
        in_current = rid in current_section_ids
        # A prezzario line is a client's request (quoted by hand before 4 Dec 2026): it decides nothing here.
        book_lines = [line for line in expansion.lines if line.origin != "prezzario"]
        only_project_wide = (
            DEFAULT_ROOM_ID in current_section_ids
            and bool(book_lines)
            and not expansion.missing_measures
            and all(line.sku in project_wide for line in book_lines)
        )
        if not (in_current or only_project_wide):
            continue
        # Last: a room whose lines the team all took out is still a recomputed one.
        expansion = without_removed(expansion, spec, current, rid)
        reexpanded.append(UnitBuild(section_id=rid, label=room.label, expansion=expansion, spec=spec))
    return reexpanded


def _debris_units(project_id: str, user_id: str) -> dict[str, QuoteItem]:
    """A line of one unit of each debris code of the live price book (`aggregate_rooms`)."""
    skus = [{"sku": sku, "qty": 1} for sku in sorted(load_rules().debris_skus)]
    return {item.sku: item for item in PricingService.create_quote_from_skus(project_id, user_id, skus).items}


def quoted_as_computed(current: CurrentQuote, room_id: str, expansion: Expansion) -> bool:
    """Whether the room's lines in the quote are the ones its spec gives, the team's apart. A
    spec can be newer than the quote (a confirmation waiting for another room's measure)."""
    project_wide = load_rules().project_wide_skus
    teams = {i.sku for i in current.items if i.room_id == room_id and i.manual_override}

    def totals(lines: Iterable[tuple[str, Amount]]) -> dict[str, Decimal]:
        by_sku: dict[str, list[Amount]] = {}
        for sku, qty in lines:
            if sku not in teams and sku not in project_wide:
                by_sku.setdefault(sku, []).append(qty)
        return {sku: sum_quantities(quantities) for sku, quantities in by_sku.items()}

    return totals((i.sku, i.qty) for i in current.items if i.room_id == room_id) == totals(
        (line.sku, line.qty) for line in expansion.lines
    )


def without_debris_of(project_id: str, user_id: str, current: CurrentQuote, expansion: Expansion) -> CurrentQuote:
    """`current` without the debris of `expansion` in "Generale": a room the client restarted."""
    volume = debris_volume_mc((line.sku, line.qty) for line in expansion.lines)
    if not volume:
        return current
    return replace(current, items=take_debris_out(current.items, volume, _debris_units(project_id, user_id)))


def build_draft(
    project_id: str,
    user_id: str,
    units: Sequence[UnitBuild],
    rooms: Sequence[RoomSchema],
    *,
    to_quote: bool,
    carried: CarriedSections = NOTHING_CARRIED,
    manual_overrides: Sequence[QuoteItem] = (),
    beside: Collection[tuple[str | None, str]] = (),
) -> BuiltDraft:
    """The AI draft of `units`: one section per room when `to_quote` (the project
    has rooms to quote), `rooms` naming them; a quote without sections otherwise.

    `carried` (src/services/quote_carry_over.py) are the sections of the current
    quote the analysis did not touch: added unchanged after the new sections,
    with subtotals and totals recomputed on all the lines."""
    sku_list = [_priced_line(line, u.section_id) for u in units for line in u.expansion.lines]
    quote = PricingService.create_quote_from_skus(project_id, user_id, sku_list)
    superseded: list[QuoteAiWarning] = []
    debris_units = _debris_units(project_id, user_id)
    if to_quote:
        # A carried project-wide line (debris, site costs) joins the new ones: appended as it
        # is, it would be quoted twice. The team's edits stay as they are.
        project_wide = load_rules().project_wide_skus
        joined = [i for i in carried.items if i.sku in project_wide and not i.manual_override]
        kept = [i for i in carried.items if i.sku not in project_wide or i.manual_override]
        # The team's lines of "Generale" replace the computed ones, like the ones of a room.
        home = [i for i in kept if i.room_id == DEFAULT_ROOM_ID and i.manual_override]
        kept = [i for i in kept if i not in home]
        labels = {r.room_id: r.label for r in rooms} | {LEGACY_SECTION_ID: LEGACY_SECTION_LABEL}
        items = aggregate_rooms([*quote.items, *joined], labels, debris_units=debris_units)
        items, superseded = _without_superseded(items, [*manual_overrides, *home], beside, labels)
        items = _apply_manual_overrides(items, [*manual_overrides, *home], beside)
        sections = room_sections(rooms, items)
        if not carried.empty:
            items = [*items, *kept]
            # "Generale" is there already when a carried project-wide line joined the new ones.
            present = {s.room_id for s in sections}
            carried_rooms = [r for r in carried.rooms if r.room_id not in present]
            sections = with_subtotals(_in_room_order([*sections, *carried_rooms], rooms), items)
        quote = quote.model_copy(update={
            "items": items,
            "rooms": sections,
            "financials": PricingService.calculate_financials(items),
        })
    else:
        carried = NOTHING_CARRIED
        items = merge_room_less_debris(quote.items, debris_units)
        if manual_overrides:
            items, superseded = _without_superseded(items, manual_overrides, beside, {})
            items = _apply_manual_overrides(items, manual_overrides, beside)
        quote = quote.model_copy(update={"items": items, "financials": PricingService.calculate_financials(items)})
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
        ai_warnings=[
            *_ai_warnings(units), *carried.warnings, *superseded,
            *_disposal_beside_windows(quote.items, {r.room_id: r.label for r in rooms}, carried.warnings),
        ],
        specs=[RevisionRoomSpec(room_id=u.section_id, spec=u.spec) for u in units if u.spec is not None],
    )


def _team_checks(
    current: CurrentQuote, items: Sequence[QuoteItem], section_id: str | None, label: str | None,
    said: Sequence[QuoteAiWarning] = (),
) -> list[QuoteAiWarning]:
    """The team's checks on the lines it edited in "Generale", or in a chat without rooms
    (`section_id` None), where no other step makes them (`team_line_checks`); `items`: the
    computed lines, before the team's replace them; `said`: the warnings the draft has."""
    computed = Expansion(
        lines=[
            ExpandedLine(sku=i.sku, qty=to_decimal(i.qty), reasoning="", origin="extra")
            for i in items if i.room_id == section_id
        ],
        warnings=[ExpansionWarning("admin_check", w.message) for w in said],
    )
    return [
        QuoteAiWarning(kind=w.kind, message=w.message, room_id=section_id, room_label=label, skus=list(w.skus))
        for w in team_line_checks(current, section_id, computed, computed)
    ]


def _keeping_without_rooms(
    project_id: str, user_id: str, units: Sequence[UnitBuild], rooms: Sequence[RoomSchema], current: CurrentQuote
) -> BuiltDraft:
    """The draft of a chat without rooms with the team's lines in the place of the computed ones.
    No unit (a full chat clear): it starts again, without them."""
    own = [i for i in current.items if i.room_id is None] if units else []
    computed = build_draft(project_id, user_id, units, rooms, to_quote=False)
    team = [i for i in own if i.manual_override]
    if not team:
        return computed
    beside = {(i.room_id, i.sku) for i in own if not i.manual_override}
    built = build_draft(
        project_id, user_id, units, rooms, to_quote=False, manual_overrides=team, beside=beside,
    )
    checks = _team_checks(current, computed.quote.items, None, None, computed.ai_warnings)
    return replace(built, ai_warnings=[*built.ai_warnings, *checks])


def _has_no_works(unit: UnitBuild) -> bool:
    """The analysis of the room chose no work at all. Not a package whose elements the client
    keeps as they are: that spec has its package, and its lines are gone by choice."""
    spec = unit.spec
    return not (unit.expansion.lines or unit.expansion.manual_work) and (
        spec is None or not (spec.packages or spec.extra_items or spec.unmapped_work_requests)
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
    stored_specs: Mapping[str, RoomInterventionSpec] | None = None,
    removed_room_ids: Collection[str] = (),
    team_lines: Sequence[QuoteItem] = (),
) -> tuple[BuiltDraft, CarriedSections]:
    """`build_draft` keeping the sections of `current` the units do not replace
    (src/services/quote_carry_over.py): the draft and what was carried. Shared by
    the quote tool and the card's recalculation.

    Untouched rooms with a spec in `stored_specs` are re-expanded deterministically
    BEFORE aggregation so `SMAL-001` shares, project singletons, and `PriceEstimate`
    are computed once over the whole home; team `manual_override` lines are overlaid
    post-aggregation. Sections without specs fall back to `sections_to_carry`.

    A quoted room whose unit has no works is untouched too: a section leaves the quote only
    when the client asked it (`removed_room_ids`), never because an analysis found nothing
    (24 Dec 2026: a priced kitchen dropped in silence next to a new room's works).
    `team_lines`: the lines the team edited in the rooms `units` replace, kept as they are
    (the ones of "Generale" are always carried by `sections_to_carry`: never added here)."""
    if current is None:
        return build_draft(project_id, user_id, units, rooms, to_quote=to_quote), NOTHING_CARRIED
    if not to_quote:
        return _keeping_without_rooms(project_id, user_id, units, rooms, current), NOTHING_CARRIED

    quoted_ids = {i.room_id for i in current.items} | {w.room_id for w in current.manual_work}
    units = [
        u for u in units
        if not (u.section_id in quoted_ids and u.section_id not in removed_room_ids and _has_no_works(u))
    ]
    reexpanded = _reexpand_carried_units(units, rooms, current, archived_room_ids, keep_archived, stored_specs)
    reexpanded_ids = {u.section_id for u in reexpanded if u.section_id}
    all_units = [*units, *reexpanded]
    unit_ids = {u.section_id for u in units}
    overrides = [
        *(i for i in current.items if i.room_id in reexpanded_ids and i.manual_override),
        *(i for i in team_lines if i.room_id in unit_ids and i.room_id != DEFAULT_ROOM_ID),
    ]

    beside = {(i.room_id, i.sku) for i in current.items if not i.manual_override}
    built = build_draft(project_id, user_id, all_units, rooms, to_quote=True, manual_overrides=overrides, beside=beside)
    live_room_ids = {room.room_id for room in rooms}
    replaced_ids = {room.room_id for room in built.quote.rooms} | {u.section_id for u in all_units if u.section_id}

    if stored_specs is not None and DEFAULT_ROOM_ID not in replaced_ids:
        # If every carried room was re-expanded from stored_specs (no non-spec fallback sections),
        # "Generale" is already fully recomputed by `all_units`: drop stale AI lines in Generale
        # while still preserving team manual_override lines via `sections_to_carry`.
        probe = sections_to_carry(
            current,
            replaced_ids | {DEFAULT_ROOM_ID},
            live_room_ids,
            archived_room_ids,
            keep_archived=keep_archived,
            rest_of_home_quoted=rest_of_home_quoted,
        )
        has_fallback_sections = (
            bool(probe.rooms)
            or bool(probe.manual_work)
            or any(i.room_id != DEFAULT_ROOM_ID for i in probe.items)
        )
        if not has_fallback_sections:
            replaced_ids = replaced_ids | {DEFAULT_ROOM_ID}

    fallback = sections_to_carry(
        current,
        replaced_ids,
        live_room_ids,
        archived_room_ids,
        keep_archived=keep_archived,
        rest_of_home_quoted=rest_of_home_quoted,
    )
    final_built = (
        built
        if fallback is NOTHING_CARRIED
        else build_draft(
            project_id, user_id, all_units, rooms, to_quote=True, carried=fallback, manual_overrides=overrides,
            beside=beside,
        )
    )

    checks = _team_checks(current, built.quote.items, DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL)
    final_built = replace(final_built, ai_warnings=[*final_built.ai_warnings, *checks])

    if not reexpanded_ids:
        carried = fallback
    else:
        carried = CarriedSections(
            items=[*(i for i in final_built.quote.items if i.room_id in reexpanded_ids), *fallback.items],
            rooms=[*(r for r in final_built.quote.rooms if r.room_id in reexpanded_ids), *fallback.rooms],
            manual_work=[*(m for m in final_built.manual_work if m.room_id in reexpanded_ids), *fallback.manual_work],
            warnings=[*(w for w in final_built.ai_warnings if w.room_id in reexpanded_ids), *fallback.warnings],
        )

    # A team line that took a computed one's place is one of the draft's works, not a carried one.
    computed = {i.sku for i in built.quote.items if i.room_id == DEFAULT_ROOM_ID}
    carried = replace(carried, items=[
        i for i in carried.items
        if not (i.room_id == DEFAULT_ROOM_ID and i.manual_override and i.sku in computed - {
            sku for room_id, sku in beside if room_id == DEFAULT_ROOM_ID
        })
    ])
    if carried.empty:
        return final_built, NOTHING_CARRIED
    logger.info(
        "[QuoteBuild] Sections carried over.",
        extra={"sections": [room.room_id for room in carried.rooms], "lines": len(carried.items)},
    )
    return final_built, carried
