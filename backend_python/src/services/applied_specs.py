"""The rooms' stored specs follow the quote when the team applies a proposal, or goes back on it.

A change analysed while the team has the quote never writes a room's spec: it stays with the
proposal, and with the AI revision written when the team applies it. The specs become the
rooms' then, in the same transaction: a room computed again later (another room asked in the
chat, the card) gives the lines the team accepted. When the team restores another revision,
the specs of that revision come back, and the new revision keeps them: it may be restored too.

Only units with a room: a chat without rooms keeps its spec as it is. Reads first
(`read_applied`, `read_restored`), then `write_specs`: Firestore transactions."""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from src.repositories.spec_store import StoredRoomSpec, read_room_spec, write_room_spec
from src.schemas.confirmation import (
    ChoiceConfirmation,
    ConfirmationUpdate,
    MeasureConfirmation,
    PackageChoiceConfirmation,
)
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.quote import RevisionRoomSpec
from src.services.assembly_library import load_library
from src.services.client_requests import constraints, merge_requests
from src.services.package_choices import settled_choices
from src.services.quote_drafts import read_recent_revisions
from src.services.quote_proposal import PROPOSAL_APPLIED_REASON
from src.services.spec_confirmation import WINDOWS_CHECK, confirm
from src.services.window_measures import confirmed_group


@dataclass(frozen=True)
class SpecWrite:
    room: StoredRoomSpec
    spec: RoomInterventionSpec


@dataclass(frozen=True)
class RestoredSpecs:
    writes: list[SpecWrite]
    specs: list[RevisionRoomSpec]  # for the revision the restore writes


def write_specs(transaction: Any, writes: Sequence[SpecWrite]) -> None:
    for write in writes:
        write_room_spec(transaction, write.room, write.spec)


def _applied(room: StoredRoomSpec, spec: RoomInterventionSpec) -> RoomInterventionSpec | None:
    """The proposal's spec, unless the room has a newer one or was cleared since. It has the
    client's confirmations already (the card is closed while the team has the quote); their
    limits may have reached the stored spec after it."""
    if room.cleared_at is not None:
        return spec if room.cleared_at < spec.generated_at else None
    if room.spec is None:
        return spec
    if room.spec.generated_at >= spec.generated_at:
        return None
    requests = merge_requests(room.spec.client_requests, spec.client_requests)
    return spec.model_copy(update={"client_requests": requests})


async def read_applied(
    transaction: Any, db: Any, project_id: str, specs: Sequence[RevisionRoomSpec]
) -> list[SpecWrite]:
    """What to write when the team applies a proposal with `specs`."""
    writes: list[SpecWrite] = []
    for unit in specs:
        room = await read_room_spec(transaction, db, project_id, unit.room_id) if unit.room_id is not None else None
        if room is not None and (spec := _applied(room, unit.spec)) is not None:
            writes.append(SpecWrite(room, spec))
    return writes


def _revision_specs(revision: Mapping[str, Any]) -> dict[str, RoomInterventionSpec]:
    """The specs of a stored revision by room; none when they do not read (another release)."""
    try:
        return {
            s["room_id"]: RoomInterventionSpec.from_stored(s["spec"])
            for s in revision.get("specs") or [] if s["room_id"] is not None
        }
    except (ValidationError, KeyError, TypeError):
        return {}


def _back_to(spec: RoomInterventionSpec, stored: RoomInterventionSpec) -> RoomInterventionSpec:
    """An earlier spec of the room with what the client confirmed and ruled out in the `stored` one.
    Not a new analysis (`apply_confirmations`): its old values are no news to ask or to check."""
    measures = [MeasureConfirmation(name=m.name, value=m.value) for m in stored.measures if m.source == "confirmed"]
    choices = [ChoiceConfirmation(element=c.element, action=c.action) for c in stored.element_choices if c.confirmed]
    packaged = [
        PackageChoiceConfirmation(assembly_id=c.assembly_id, choice=c.choice, option=c.option)
        for c in stored.package_choices
    ]
    if measures or choices or packaged:
        spec = confirm(spec, ConfirmationUpdate(measures=measures, element_choices=choices, package_choices=packaged))
    # The rows saved on the card, as they are (`confirm` would settle their sources again).
    if (windows := confirmed_group(stored.windows)) and windows != spec.windows:
        # The earlier spec's check on its windows was about other rows.
        checks = [c for c in spec.admin_checks if c.measure != WINDOWS_CHECK]
        spec = spec.model_copy(update={"windows": windows, "admin_checks": checks})
    # The stored limits are all of them, but the ones the client lifted since.
    works = [r for r in spec.client_requests if r.intent == "do"]
    requests = merge_requests([], [*constraints(stored.client_requests), *works])
    spec = spec.model_copy(update={"client_requests": requests})
    # The earlier spec's conditions, set to the choices. Without the library (a deploy error,
    # logged by its loader) the restore still goes on.
    library = load_library()
    return spec if library is None else settled_choices(spec, library)


def _without_works(stored: RoomInterventionSpec) -> RoomInterventionSpec:
    """A room the restored revision does not quote: what the client confirmed and ruled out stays."""
    return stored.model_copy(update={
        "packages": [], "extra_items": [], "unmapped_work_requests": [], "prezzario_lines": [],
        "missing_measures": [], "conflicts": {}, "admin_checks": [],
        "windows": confirmed_group(stored.windows),
        "client_requests": constraints(stored.client_requests),
    })


def _has_works(spec: RoomInterventionSpec) -> bool:
    return bool(spec.packages or spec.extra_items or spec.unmapped_work_requests or spec.prezzario_lines)


def _put_by_team(revisions: Sequence[Mapping[str, Any]], version: int) -> dict[str, set[datetime]]:
    """By room, the analyses the team put there after `version`: of a proposal applied or a revision
    restored. Both hold every room of the quote: one as the revision before had it is not theirs."""
    put: dict[str, set[datetime]] = {}
    before: dict[str, tuple[datetime, bool]] = {}
    for revision in reversed(revisions):
        by_team = revision.get("actor_kind") == "admin" or revision.get("reason") == PROPOSAL_APPLIED_REASON
        for room_id, spec in _revision_specs(revision).items():
            # A restore may leave a room without works (`_without_works`): same analysis, another spec.
            now = (spec.generated_at, _has_works(spec))
            if by_team and revision["version"] > version and before.get(room_id) != now:
                put.setdefault(room_id, set()).add(spec.generated_at)
            before[room_id] = now
    return put


async def read_restored(
    transaction: Any, db: Any, project_id: str, quote_ref: Any, *, version: int, current: int
) -> RestoredSpecs:
    """What to write when the team restores the revision `version` of a quote now at `current`.

    A room goes back only from a spec the team put there after `version` (a proposal applied, a
    revision restored): one analysed again since is the client's. Like the lines taken out,
    it looks at the last revisions only (`read_recent_revisions`)."""
    revisions = await read_recent_revisions(transaction, quote_ref, current)
    source = next((r for r in revisions if r["version"] <= version and r.get("specs")), {})
    specs = _revision_specs(source)
    if not specs:
        return RestoredSpecs([], [])  # nobody knows what the rooms had
    writes: list[SpecWrite] = []
    for room_id, analysed_at in _put_by_team(revisions, version).items():
        room = await read_room_spec(transaction, db, project_id, room_id)
        if room is None or room.spec is None or room.spec.generated_at not in analysed_at:
            continue
        if room_id not in specs:
            specs[room_id] = _without_works(room.spec)
        spec = _back_to(specs[room_id], room.spec)
        if spec != room.spec:
            writes.append(SpecWrite(room, spec))
    return RestoredSpecs(writes, [RevisionRoomSpec(room_id=room_id, spec=spec) for room_id, spec in specs.items()])
