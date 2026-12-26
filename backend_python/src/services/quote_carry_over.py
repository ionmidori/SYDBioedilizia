"""The sections of the current quote that a new AI draft keeps.

`suggest_quote_items` analyses only the rooms the client talked about (plus the
rest of the home). The draft it builds replaces the stored quote, and the admin's
"Applica alla bozza" replaces it with the proposal: without this rule every
section the analysis did not touch — an untouched room, the "Generale" lines, a
quote made before the first room existed — would be lost.

Pure: no I/O. The carried lines stay as they are (prices, `manual_override`):
the team's edits are kept; `build_draft` recomputes subtotals and totals.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from src.schemas.quote import ManualWorkItem, QuoteAiWarning, QuoteItem, QuoteRoom, RevisionRoomSpec
from src.schemas.room import DEFAULT_ROOM_ID

# The section of the lines stored before the quote had rooms (room_id None).
LEGACY_SECTION_ID = "richiesta_precedente"
LEGACY_SECTION_LABEL = "Richiesta precedente"
LEGACY_CHECK = (
    "Righe della richiesta fatta prima delle stanze, riportate in «Richiesta precedente»: "
    "verifica che non siano doppioni delle stanze."
)



def priced_labels(work_room_ids: Iterable[object], rooms: Iterable[tuple[object, object]]) -> list[str]:
    """The labels of the rooms that carry a line or a hand-quoted work (`work_room_ids`),
    in the rooms' order, once each. Anything but a string id is skipped: the stored
    quote is read raw for the agent's session line, and must never fail there."""
    priced = {room_id for room_id in work_room_ids if isinstance(room_id, str)}
    return list(dict.fromkeys(
        str(label) for room_id, label in rooms if isinstance(room_id, str) and room_id in priced and label
    ))


@dataclass(frozen=True)
class CurrentQuote:
    """The stored quote, as far as the carry-over needs it."""

    items: list[QuoteItem]
    rooms: list[QuoteRoom]
    manual_work: list[ManualWorkItem]
    # The version read: a proposal carrying these lines is made on it (quote_followup.stage_proposal).
    version: int | None = None
    # Its recent revisions, to tell the lines the team took out (quote_build.without_removed): what
    # the AI drafts were computed from, newest first, and every (section, SKU) the quote has had.
    drafted_specs: Sequence[RevisionRoomSpec] = ()
    once_quoted: frozenset[tuple[str | None, str]] = frozenset()
    # The lines of "Generale" the client drops for a room, already off `items`: not the team's doing.
    home_drops: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CarriedSections:
    """Sections of the current quote to add to the new draft."""

    items: list[QuoteItem] = field(default_factory=list)
    rooms: list[QuoteRoom] = field(default_factory=list)
    manual_work: list[ManualWorkItem] = field(default_factory=list)
    warnings: list[QuoteAiWarning] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.items or self.rooms or self.manual_work)


NOTHING_CARRIED = CarriedSections()


def _legacy_section() -> QuoteRoom:
    return QuoteRoom(room_id=LEGACY_SECTION_ID, room_label=LEGACY_SECTION_LABEL, room_type="altro")


def sections_to_carry(
    current: CurrentQuote | None,
    new_section_ids: set[str],
    live_room_ids: set[str],
    archived_room_ids: set[str],
    *,
    keep_archived: bool,
    rest_of_home_quoted: bool,
) -> CarriedSections:
    """The current sections the new draft does not replace.

    A section is kept when the new draft has no section with its id, it still
    exists ("Generale", the legacy section or a room of the project) and it is
    not a room the client archived — unless the quote is with the team
    (`keep_archived`, D8). Lines without a section (a quote made before the
    rooms) go to "Richiesta precedente", unless the analysis quoted the rest of
    the home again (they would be duplicates): the same holds for a
    "Richiesta precedente" carried by an earlier request. The lines the team
    added to "Generale" (`manual_override`) stay beside a new "Generale".
    """
    if current is None:
        return NOTHING_CARRIED

    def kept(section_id: str | None) -> str | None:
        """The section the item goes to in the new draft, or None if dropped."""
        if section_id is None or section_id == LEGACY_SECTION_ID:
            return None if rest_of_home_quoted else LEGACY_SECTION_ID
        if section_id in new_section_ids:
            return None
        if section_id not in {DEFAULT_ROOM_ID, LEGACY_SECTION_ID} and section_id not in live_room_ids:
            return None
        if section_id in archived_room_ids and not keep_archived:
            return None
        return section_id

    def kept_item(item: QuoteItem) -> str | None:
        if item.room_id == DEFAULT_ROOM_ID and item.manual_override:
            return DEFAULT_ROOM_ID  # a line the team added: never dropped by the AI
        return kept(item.room_id)

    items = [
        item if item.room_id == target else item.model_copy(update={"room_id": target})
        for item in current.items
        if (target := kept_item(item)) is not None
    ]
    manual_work = [
        work if work.room_id == target else work.model_copy(
            update={"room_id": target, "room_label": work.room_label or LEGACY_SECTION_LABEL}
        )
        for work in current.manual_work
        if (target := kept(work.room_id)) is not None
    ]
    carried_ids = {i.room_id for i in items} | {w.room_id for w in manual_work}
    # A section the new draft has already (the team's "Generale" lines) is not added twice.
    rooms = [r for r in current.rooms if r.room_id in carried_ids and r.room_id not in new_section_ids]
    warnings: list[QuoteAiWarning] = []
    if LEGACY_SECTION_ID in carried_ids:
        if not any(r.room_id == LEGACY_SECTION_ID for r in rooms):
            rooms.append(_legacy_section())
        warnings.append(QuoteAiWarning(
            kind="admin_check",
            message=LEGACY_CHECK,
            room_id=LEGACY_SECTION_ID,
            room_label=LEGACY_SECTION_LABEL,
        ))
    if not (items or manual_work):
        return NOTHING_CARRIED
    return CarriedSections(items=items, rooms=rooms, manual_work=manual_work, warnings=warnings)
