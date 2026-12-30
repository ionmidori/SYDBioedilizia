"""The client's confirmation card (Phase 140, step 3): what it shows, and what a confirmation does.

A confirmed section is stored in its spec (`SpecStore.update`, transactional).
When no section misses a measure any more, the draft is recomputed by code from
the stored specs, read again after the write (the quote tool may have saved
another section meanwhile): no model call, the same pipeline as the quote tool
(`quote_build`), saved as an AI revision. Only a quote the client can still
change (none yet, or a draft): any other is the team's (409, nothing written),
checked again in the spec write's transaction. The draft is saved only while the
specs and the quote are still the ones it was computed from (checked in the save's transaction);
otherwise it is computed again, a few times at most: never older than the specs.

Ownership is the route's job. Never logs the project id: for guests it is an
access token (section key and quote number instead).
"""
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, get_args

from google.api_core.exceptions import NotFound

from src.core.exceptions import (
    ConfirmationInvalidError,
    ConfirmationSectionNotFoundError,
    QuoteNotEditableError,
    ServiceError,
    WindowsChangedError,
)
from src.core.logger import get_logger
from src.db.firebase_client import get_async_firestore_client
from src.repositories.room_repository import get_room_repository
from src.repositories.spec_store import (
    CHAT_SPEC_KEY,
    TransactionGuard,
    chat_on_card,
    get_spec_store,
    spec_fingerprint,
)
from src.schemas.assembly_library import MEASURE_LABELS, AssemblyElement, AssemblyLibrary, ElementAction
from src.schemas.confirmation import (
    ConfirmationResult,
    ConfirmationState,
    ConfirmationUpdate,
    ElementChoiceState,
    ElementOption,
    MeasureState,
    SectionState,
    WindowState,
)
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.quote import QuoteAiWarning, QuoteRequest
from src.schemas.room import DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, RoomSchema
from src.services.assembly_library import load_library, package_elements
from src.services.intervention_expansion import ACTION_LABELS, Expansion
from src.services.package_choices import choice_states, settled_choices
from src.services.photo_question_store import close_photo_questions, read_photo_questions
from src.services.pricing_service import PricingService
from src.services.quote_build import (
    BuiltDraft,
    UnitBuild,
    build_draft_keeping,
    expand_stored_spec,
    price_book_units,
    quoted_as_computed,
    section_skus,
    without_debris_of,
    without_removed,
)
from src.services.quote_carry_over import CarriedSections, CurrentQuote
from src.services.quote_dossier import gather_dossier_inputs
from src.services.quote_drafts import (
    DraftGuard,
    DraftSaveOutcome,
    QuoteStatusView,
    read_current_quote,
    read_quote_status,
    save_ai_draft,
)
from src.services.quote_followup import has_pending_proposal
from src.services.quote_state import ai_draft_action
from src.services.quoted_works import team_line_checks
from src.services.room_aggregation import load_rules
from src.services.site_details import with_site_checks
from src.services.spec_confirmation import confirm, measure_needs_answer
from src.services.window_measures import reserve_sentences, same_rows
from src.utils.datetime_utils import utc_now

logger = get_logger(__name__)

# What happens to an element nobody chose for: the package replaces it.
_DEFAULT_ACTION: ElementAction = "replace"
# The AI draft actions the card may take: create the first draft, or update it.
_EDITABLE_ACTIONS = frozenset({"create", "update"})
# Draft saves refused because a spec changed after it was read: then the next
# recalculation (a confirmation or an analysis) brings the draft up to date.
_RECALC_ATTEMPTS = 3


@dataclass(frozen=True)
class _Section:
    key: str
    label: str | None  # None: the whole chat of a project without rooms
    spec: RoomInterventionSpec
    room_type: str | None = None  # items of another room are quoted by hand (P0.3); None: no room

    @property
    def section_id(self) -> str | None:
        """Its section in the quote (None: a quote without sections)."""
        return None if self.key == CHAT_SPEC_KEY else self.key


@dataclass(frozen=True)
class _Units:
    """What a draft is computed from: the sections, the rooms, and the fingerprint of
    every stored spec (`spec_fingerprint`), checked again where the draft is saved."""
    sections: list[_Section]
    rooms: list[RoomSchema]
    stamp: str


@dataclass(frozen=True)
class _Recalculation:
    computed: list[tuple[_Section, Expansion]]
    blocked: list[str]
    recalculated: bool
    precision: int | None


@dataclass(frozen=True)
class _Restarted:
    """The room the client restarted."""

    room_id: str
    label: str
    # What it gave the quote. None: nothing left of it there, or its spec does not tell it.
    expansion: Expansion | None
    # It still has works in the quote: once they are out, its share of "Generale" is too.
    quoted: bool


def _sections_of(specs: dict[str, RoomInterventionSpec], rooms: Sequence[RoomSchema]) -> list[_Section]:
    """The quote units with a spec, in the project's room order ("Generale" last).
    The whole chat is a unit only while no room has a spec."""
    if chat_on_card(specs):
        chat = specs.get(CHAT_SPEC_KEY)
        return [_Section(CHAT_SPEC_KEY, None, chat)] if chat is not None else []
    sections = [
        _Section(room.room_id, room.label, specs[room.room_id], room.room_type)
        for room in rooms
        if room.room_id != DEFAULT_ROOM_ID and room.room_id in specs
    ]
    if DEFAULT_ROOM_ID in specs:
        sections.append(_Section(DEFAULT_ROOM_ID, DEFAULT_ROOM_LABEL, specs[DEFAULT_ROOM_ID]))
    return sections


async def _units(project_id: str) -> _Units:
    specs, rooms = await asyncio.gather(
        get_spec_store().load_all(project_id), get_room_repository().list_rooms(project_id)
    )
    return _Units(_sections_of(specs, rooms), rooms, spec_fingerprint(specs))


def _library() -> AssemblyLibrary:
    library = load_library()
    if library is None:  # it ships with the code: a deploy error, logged by the loader
        raise ServiceError(message="The assembly library is not available.")
    return library


def _editable(status: QuoteStatusView | None) -> bool:
    if status is None:
        return True
    return ai_draft_action(status.status, status.delivery_status) in _EDITABLE_ACTIONS


def _still_editable(project_id: str) -> TransactionGuard:
    """The spec write's check, in its transaction: the team may have taken the quote
    after the first read (409, nothing written)."""

    async def guard(transaction: Any) -> None:
        status = await read_quote_status(get_async_firestore_client(), project_id, transaction=transaction)
        if not _editable(status):
            raise QuoteNotEditableError()

    return guard


def _same_sources(project_id: str, stamp: str, current: CurrentQuote | None) -> DraftGuard:
    """The draft save's check, in its transaction: the specs and the quote are still the ones
    the draft was computed from (another confirmation may have landed meanwhile, or the chat
    may have taken out a line of the team that this draft keeps)."""

    async def guard(transaction: Any) -> bool:
        if current is not None and current.version is not None:
            status = await read_quote_status(get_async_firestore_client(), project_id, transaction=transaction)
            if status is None or status.version != current.version:
                return False
        return spec_fingerprint(await get_spec_store().load_all(project_id, transaction=transaction)) == stamp

    return guard


def _computed(
    sections: Sequence[_Section], library: AssemblyLibrary, units: dict[str, str],
    current: CurrentQuote | None = None, *, has_quote: bool = True,
) -> list[tuple[_Section, Expansion]]:
    """The lines of each section. `current`: the quote they go into, whose lines are never taken
    out (`section_skus`), and the ones the team took out do not come back (`without_removed`);
    the card, which shows no line, does without it."""
    computed: list[tuple[_Section, Expansion]] = []
    for s in sections:
        expansion = expand_stored_spec(
            s.spec, library, units, room_type=s.room_type,
            quoted_skus=section_skus(current, s.section_id, has_quote=has_quote),
        )
        expansion = without_removed(expansion, s.spec, current, s.section_id)
        computed.append((s, _with_team_checks(s, expansion, library, units, current)))
    return computed


def _with_team_checks(
    section: _Section, expansion: Expansion, library: AssemblyLibrary, units: dict[str, str],
    current: CurrentQuote | None,
) -> Expansion:
    """The lines with the checks on the ones the team edited in this room (`team_line_checks`)."""
    if current is None or section.section_id == DEFAULT_ROOM_ID:
        return expansion
    all_replaced = section.spec.model_copy(update={"element_choices": []})
    unchosen = expand_stored_spec(all_replaced, library, units, room_type=section.room_type)
    checks = team_line_checks(current, section.section_id, expansion, unchosen)
    return replace(expansion, warnings=[*expansion.warnings, *checks])


async def _restarted(
    project_id: str, room_id: str, rooms: Sequence[RoomSchema], library: AssemblyLibrary,
    prices: dict[str, str], current: CurrentQuote | None,
) -> _Restarted:
    """The restarted room: its spec is hidden, not deleted, and tells what it gave."""
    room = next((r for r in rooms if r.room_id == room_id), None)
    label = room.label if room is not None else room_id
    quoted = room_id != DEFAULT_ROOM_ID and current is not None and room_id in (
        {i.room_id for i in current.items} | {w.room_id for w in current.manual_work}
    )
    if current is None or not quoted or room is None:
        return _Restarted(room_id, label, None, quoted)
    spec = (await get_spec_store().load_all(project_id, include_archived=True)).get(room_id)
    if spec is None:
        return _Restarted(room_id, label, None, quoted)
    [(_, expansion)] = _computed([_Section(room_id, label, spec, room.room_type)], library, prices, current)
    if not quoted_as_computed(current, room_id, expansion):
        return _Restarted(room_id, label, None, quoted)
    return _Restarted(room_id, label, expansion, quoted)


def _without_generale_works(current: CurrentQuote) -> CurrentQuote:
    """`current` without the works of "Generale"'s own chat: its site costs are the other
    rooms' and stay, as do the team's lines."""
    project_wide = load_rules().project_wide_skus
    return replace(
        current,
        items=[
            i for i in current.items
            if i.room_id != DEFAULT_ROOM_ID or i.manual_override or i.sku in project_wide
        ],
        manual_work=[w for w in current.manual_work if w.room_id != DEFAULT_ROOM_ID],
    )


def _restart_check(restarted: _Restarted, current: CurrentQuote, carried: CarriedSections) -> QuoteAiWarning | None:
    """The team's check on the lines of "Generale" that stayed and may be the restarted room's:
    a code the home has once, or debris nobody could compute again."""
    rules = load_rules()
    if restarted.expansion is None:
        maybe_its = rules.project_wide_skus
    else:
        maybe_its = {line.sku for line in restarted.expansion.lines} & rules.project_wide_skus
        if maybe_its & rules.debris_skus:
            corrected = any(
                i.manual_override and i.room_id == DEFAULT_ROOM_ID and i.sku in rules.debris_skus
                for i in current.items
            )
            maybe_its = maybe_its | rules.debris_skus if corrected else maybe_its - rules.debris_skus
    skus = sorted({i.sku for i in carried.items if i.room_id == DEFAULT_ROOM_ID and i.sku in maybe_its})
    if not skus:
        return None
    return QuoteAiWarning(
        kind="admin_check",
        message=(
            f"Il cliente ha ricominciato la stanza «{restarted.label}»: «{DEFAULT_ROOM_LABEL}» può "
            "contenere ancora costi suoi, verificare."
        ),
        room_id=DEFAULT_ROOM_ID,
        room_label=DEFAULT_ROOM_LABEL,
        skus=skus,
    )


def _options(element: AssemblyElement) -> list[ElementAction]:
    """Reuse needs the rebuild work of the element (`reuse_work`)."""
    return [action for action in get_args(ElementAction) if action != "reuse" or element.reuse_work]


def _check_update(
    section: _Section, update: ConfirmationUpdate, library: AssemblyLibrary, prices: dict[str, str]
) -> None:
    """422 for what the section does not have: an element or action of no chosen package,
    a package choice or option the card does not offer, windows without the window package. 409 when the card was showing rows of a package
    removed since."""
    if update.windows is not None and not expand_stored_spec(
        section.spec, library, prices, room_type=section.room_type
    ).windows:
        if update.windows_before is not None:
            raise WindowsChangedError(section.key)
        raise ConfirmationInvalidError(section.key)
    elements = package_elements(section.spec, library, section.room_type)
    for choice in update.element_choices:
        element = elements.get(choice.element)
        if element is None or choice.action not in _options(element):
            raise ConfirmationInvalidError(section.key)
    offered = {
        (state.assembly_id, state.choice): {o.option for o in state.options}
        for state in choice_states(section.spec, library, section.room_type)
    }
    for chosen in update.package_choices:
        if chosen.option not in offered.get((chosen.assembly_id, chosen.choice), set()):
            raise ConfirmationInvalidError(section.key)


def _measure_states(spec: RoomInterventionSpec, missing: Sequence[str]) -> list[MeasureState]:
    """The stored measures, then the ones the lines need and nobody gave (`missing`,
    from the code: the stored list may be older than the last choices)."""
    given = {m.name for m in spec.measures}
    return [
        MeasureState(
            name=m.name, label=MEASURE_LABELS.get(m.name, m.name), value=m.value, source=m.source,
            proposed=m.proposed, candidates=list(spec.conflicts.get(m.name, [])),
        )
        for m in spec.measures
    ] + [
        MeasureState(
            name=name, label=MEASURE_LABELS.get(name, name), value=None, source=None,
            candidates=list(spec.conflicts.get(name, [])),
        )
        for name in missing
        if name not in given
    ]


def _choice_states(
    spec: RoomInterventionSpec, library: AssemblyLibrary, room_type: str | None = None
) -> list[ElementChoiceState]:
    chosen = {c.element: c for c in spec.element_choices}
    return [
        ElementChoiceState(
            element=element.element,
            label=element.label,
            action=chosen[element.element].action if element.element in chosen else _DEFAULT_ACTION,
            confirmed=element.element in chosen and chosen[element.element].confirmed,
            options=[ElementOption(action=action, label=ACTION_LABELS[action]) for action in _options(element)],
        )
        for element in package_elements(spec, library, room_type).values()
    ]


def _window_states(expansion: Expansion) -> list[WindowState]:
    """The rows the lines were computed from (none without the window package)."""
    return [
        WindowState(
            kind=row.kind, count=row.count, width_m=row.width_m, height_m=row.height_m,
            opening=row.opening, source=row.size_source,
        )
        for row in expansion.windows
    ]


def _section_state(section: _Section, expansion: Expansion, library: AssemblyLibrary) -> SectionState:
    measures = _measure_states(section.spec, expansion.missing_measures)
    choices = _choice_states(section.spec, library, section.room_type)
    # Only the measures to answer: the element choices are a summary with "Modifica" (U3).
    pending = any(measure_needs_answer(m, section.spec.conflicts) for m in measures)
    return SectionState(
        section_key=section.key, label=section.label, pending=pending, measures=measures, element_choices=choices,
        package_choices=choice_states(section.spec, library, section.room_type), windows=_window_states(expansion),
    )


def _state(
    computed: Sequence[tuple[_Section, Expansion]], library: AssemblyLibrary, *, editable: bool, precision: int | None,
    proposal_pending: bool = False, photo_questions: Sequence[str] = (),
) -> ConfirmationState:
    windows = [row for _, expansion in computed for row in expansion.windows]
    return ConfirmationState(
        sections=[_section_state(s, expansion, library) for s, expansion in computed],
        editable=editable,
        precision=precision,
        proposal_pending=proposal_pending,
        photo_questions=list(photo_questions),
        window_notice=reserve_sentences(windows) if editable else "",
    )


def _with_admin(status: QuoteStatusView | None) -> bool:
    return status is not None and ai_draft_action(status.status, status.delivery_status) == "relay"


async def confirmation_view(project_id: str) -> tuple[ConfirmationState, list[RoomSchema]]:
    """The card's state and the rooms it was built from (the room sheet reads both)."""
    db = get_async_firestore_client()
    units, status, asked = await asyncio.gather(
        _units(project_id), read_quote_status(db, project_id), read_photo_questions(db, project_id)
    )
    # Read only while the admin has the quote; a change left from an earlier round (another
    # version) or from before the admin sent the quote back is not offered (the button would 409).
    waiting = status is not None and _with_admin(status) and await has_pending_proposal(
        db, project_id, version=status.version
    )
    library = _library()
    editable = _editable(status)
    # A question left open waits only on a draft: none yet, or with the team, and nothing is held.
    questions = [q.text for q in asked.open] if status is not None and editable else []
    state = _state(
        _computed(units.sections, library, price_book_units()), library,
        editable=editable, precision=status.precision if status else None,
        proposal_pending=waiting, photo_questions=questions,
    )
    return state, units.rooms


async def confirmation_state(project_id: str) -> ConfirmationState:
    """What the card shows: every section, whether the client can still change the quote, its precision."""
    state, _rooms = await confirmation_view(project_id)
    return state


def _request(built: BuiltDraft, status: QuoteStatusView | None, project_id: str) -> QuoteRequest:
    """An update keeps the summary, channel and session of the draft (dotted paths);
    a first draft is the chat's (the chat session id is the project id)."""
    if status is None:
        return QuoteRequest(
            channel="chat", session_id=project_id, manual_work=built.manual_work, ai_warnings=built.ai_warnings
        )
    return QuoteRequest(manual_work=built.manual_work, ai_warnings=built.ai_warnings)


async def _recalculate(
    project_id: str,
    user_id: str,
    computed: Sequence[tuple[_Section, Expansion]],
    units: _Units,
    status: QuoteStatusView | None,
    current: CurrentQuote | None,
    restarted: _Restarted | None = None,
) -> tuple[DraftSaveOutcome, int | None]:
    """Save the draft computed from the sections, only if the specs and the quote are still
    the ones read (STALE otherwise, nothing written); the outcome and the draft's
    precision. 409 when the team took the quote since the spec write."""
    builds = [
        UnitBuild(
            section_id=section.section_id, label=section.label, expansion=expansion, spec=section.spec,
        )
        for section, expansion in computed
    ]
    # No section left after a full chat clear: a draft without lines. A room restart is not one:
    # the other rooms stay, with a spec or without.
    to_quote = restarted is not None or (bool(builds) and builds[0].section_id is not None)
    db = get_async_firestore_client()
    # Only the sections with a spec are recomputed: the others of the current draft
    # stay (a quote made before the rooms, a room without a spec), except the rooms the
    # client cleared (D7). The team's lines stay in the recomputed sections too.
    source = current
    archived = {r.room_id for r in units.rooms if r.cleared_at is not None}
    if restarted is not None:
        # "Generale" holds the site costs of the rooms that stay, restarted itself or not.
        archived.discard(DEFAULT_ROOM_ID)
        if current is not None and restarted.room_id == DEFAULT_ROOM_ID:
            source = _without_generale_works(current)
        elif current is not None and restarted.expansion is not None:
            source = without_debris_of(project_id, user_id, current, restarted.expansion)
    built, carried = build_draft_keeping(
        project_id, user_id, builds, units.rooms, to_quote=to_quote,
        current=source,
        archived_room_ids=archived,
        keep_archived=False,
        rest_of_home_quoted=any(b.section_id == DEFAULT_ROOM_ID and b.expansion.lines for b in builds),
        # As from the chat: once every other section has its spec, what "Generale" held and the
        # sections no longer give (debris, site costs) is not carried over; the team's lines are.
        stored_specs={section.key: section.spec for section, _ in computed},
        team_lines=[i for i in current.items if i.manual_override] if current is not None else (),
    )
    if restarted is not None and restarted.quoted and current is not None:
        check = _restart_check(restarted, current, carried)
        if check is not None:
            built = replace(built, ai_warnings=[*built.ai_warnings, check])
    now = utc_now()
    dossier = await gather_dossier_inputs(db, project_id, user_id, now)
    built = with_site_checks(built, dossier.site)
    saved = await save_ai_draft(
        db, project_id, built.quote, _request(built, status, project_id),
        now=now, dossier=dossier, specs=built.specs, editable_only=True,
        guard=_same_sources(project_id, units.stamp, current),
    )
    if saved.outcome is DraftSaveOutcome.NOT_EDITABLE:
        raise QuoteNotEditableError()
    if saved.outcome is not DraftSaveOutcome.STALE:
        logger.info(
            "[Confirmation] Draft recomputed without the model.",
            extra={"quote_number": saved.quote_number, "outcome": saved.outcome.value},
        )
    return saved.outcome, built.quote.estimate.precision if built.quote.estimate is not None else None


async def _recalculate_latest(
    project_id: str,
    user_id: str,
    library: AssemblyLibrary,
    prices: dict[str, str],
    status: QuoteStatusView | None,
) -> _Recalculation:
    """Recompute the draft from the specs stored now, again when another writer
    changed one before the save (at most `_RECALC_ATTEMPTS` times): the draft is
    never older than the specs. Read after the write: the quote tool or another
    confirmation may have saved a section since the first read."""
    precision = status.precision if status is not None else None
    computed: list[tuple[_Section, Expansion]] = []
    for _attempt in range(_RECALC_ATTEMPTS):
        units, current = await asyncio.gather(
            _units(project_id), read_current_quote(get_async_firestore_client(), project_id)
        )
        computed = _computed(units.sections, library, prices, current, has_quote=status is not None)
        blocked = [s.key for s, expansion in computed if expansion.missing_measures]
        # The team may have replaced every computed line with its own.
        team_lines = current is not None and any(i.manual_override for i in current.items)
        works = any(expansion.lines or expansion.manual_work for _, expansion in computed)
        if blocked or not (team_lines or works):
            return _Recalculation(computed, blocked, recalculated=False, precision=precision)
        outcome, saved_precision = await _recalculate(project_id, user_id, computed, units, status, current)
        if outcome is not DraftSaveOutcome.STALE:
            return _Recalculation(computed, [], recalculated=True, precision=saved_precision)
    # The client's confirmation is stored: the next confirmation or analysis brings the draft up.
    logger.warning("[Confirmation] Draft left for the next recalculation.", extra={"attempts": _RECALC_ATTEMPTS})
    # The other writer may have saved its own draft meanwhile: the card shows that one's precision.
    latest = await read_quote_status(get_async_firestore_client(), project_id)
    return _Recalculation(computed, [], recalculated=False, precision=latest.precision if latest else None)


async def recalculate_after_clear(project_id: str, user_id: str, *, restarted_room: str | None = None) -> bool:
    """After a chat clear (D7): the editable draft is computed again without the rooms the
    client cleared (the store leaves them out), without the model; with none left, a draft
    without lines. A section still missing a measure does not stop it, unlike a confirmation:
    the cleared room's lines must go. A quote the team has is never touched (D8). True when
    a draft was saved."""
    status = await read_quote_status(get_async_firestore_client(), project_id)
    if status is None or not _editable(status):
        return False
    library = _library()
    await PricingService.ensure_fresh()
    prices = price_book_units()
    for _attempt in range(_RECALC_ATTEMPTS):
        units, current = await asyncio.gather(
            _units(project_id), read_current_quote(get_async_firestore_client(), project_id)
        )
        if restarted_room is not None and current is None:
            # An unreadable quote is not an empty one: saving now would drop the other rooms.
            logger.warning("[Confirmation] Draft after a room restart left as it is: quote not readable.")
            return False
        computed = _computed(units.sections, library, prices, current, has_quote=status is not None)
        restarted = None if restarted_room is None else await _restarted(
            project_id, restarted_room, units.rooms, library, prices, current
        )
        try:
            outcome, _precision = await _recalculate(
                project_id, user_id, computed, units, status, current, restarted
            )
        except QuoteNotEditableError:
            return False  # the team took the quote meanwhile: theirs as it is
        if outcome is not DraftSaveOutcome.STALE:
            return True
    logger.warning("[Confirmation] Draft after a chat clear left for the next recalculation.",
                   extra={"attempts": _RECALC_ATTEMPTS})
    return False


async def confirm_section(
    project_id: str, user_id: str, section_key: str, update: ConfirmationUpdate
) -> ConfirmationResult:
    """Store what the client confirmed for one section; recompute the draft when
    no section misses a measure any more (`blocked_sections` otherwise)."""
    units, status = await asyncio.gather(
        _units(project_id), read_quote_status(get_async_firestore_client(), project_id)
    )
    target = next((s for s in units.sections if s.key == section_key), None)
    if target is None:
        raise ConfirmationSectionNotFoundError(section_key)
    library = _library()
    _check_update(target, update, library, price_book_units())
    if not _editable(status):  # early 409; the write checks again in its transaction
        raise QuoteNotEditableError()
    await PricingService.ensure_fresh()  # prices edited in the admin console
    prices = price_book_units()

    def change(current: RoomInterventionSpec | None) -> RoomInterventionSpec:
        if current is None:  # "Generale" or the chat lost its spec meanwhile
            raise ConfirmationSectionNotFoundError(section_key)
        # Checked in the transaction: the chat may have saved rows since the card read them.
        # Today's rows already being the ones sent is a repeated send, nothing is lost.
        if update.windows is not None and update.windows_before is not None:
            today = expand_stored_spec(current, library, prices, room_type=target.room_type).windows
            if not (same_rows(today, update.windows_before) or same_rows(today, update.windows)):
                raise WindowsChangedError(section_key)
        confirmed = settled_choices(confirm(current, update), library)
        # A choice may bring lines whose measure nobody gave: the card asks for it.
        expansion = expand_stored_spec(confirmed, library, prices, room_type=target.room_type)
        return confirmed.model_copy(update={"missing_measures": expansion.missing_measures})

    try:
        written = await get_spec_store().update(project_id, section_key, change, guard=_still_editable(project_id))
    except NotFound as exc:  # the room was deleted meanwhile
        raise ConfirmationSectionNotFoundError(section_key) from exc
    if written is None:  # the stored spec stopped reading (a newer format): never overwritten
        raise ConfirmationSectionNotFoundError(section_key)
    if update.windows is not None:  # the card answered the question about the photo
        await close_photo_questions(get_async_firestore_client(), project_id, section_key=section_key)
    result = await _recalculate_latest(project_id, user_id, library, prices, status)
    logger.info(
        "[Confirmation] Section confirmed.",
        extra={"section_key": section_key, "recalculated": result.recalculated, "blocked": len(result.blocked)},
    )
    return ConfirmationResult(
        recalculated=result.recalculated,
        blocked_sections=result.blocked,
        # Editable: the spec write checked it in its transaction.
        state=_state(result.computed, library, editable=True, precision=result.precision),
    )
