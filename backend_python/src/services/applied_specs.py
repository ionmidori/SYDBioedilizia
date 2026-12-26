"""The rooms' stored specs follow the quote when the team applies a proposal, or goes back on it.

A change analysed while the team has the quote never writes a room's spec: it stays with the
proposal, and with the AI revision written when the team applies it. The specs become the
rooms' then, in the same transaction: a room computed again later (another room asked in the
chat, the card) gives the lines the team accepted. When the team restores a revision older
than the proposal, the specs of that revision come back.

Only units with a room: a chat without rooms keeps its spec as it is. Reads first
(`read_applied`, `read_restored`), then `write_specs`: Firestore transactions."""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from src.repositories.spec_store import StoredRoomSpec, read_room_spec, write_room_spec
from src.schemas.intervention_spec import RoomInterventionSpec
from src.schemas.quote import RevisionRoomSpec
from src.services.client_requests import merge_requests
from src.services.quote_drafts import read_recent_revisions
from src.services.quote_proposal import PROPOSAL_APPLIED_REASON
from src.services.spec_confirmation import apply_confirmations


@dataclass(frozen=True)
class SpecWrite:
    room: StoredRoomSpec
    spec: RoomInterventionSpec | None  # None: the room had no spec before the proposal


def write_specs(transaction: Any, writes: Sequence[SpecWrite]) -> None:
    for write in writes:
        write_room_spec(transaction, write.room, write.spec)


def _by_room(specs: Sequence[RevisionRoomSpec]) -> dict[str, RoomInterventionSpec]:
    return {s.room_id: s.spec for s in specs if s.room_id is not None}


def _revision_specs(revision: Mapping[str, Any]) -> dict[str, RoomInterventionSpec]:
    """The specs of a stored revision by room; none when they do not read (another release)."""
    try:
        return _by_room([RevisionRoomSpec.model_validate(s) for s in revision.get("specs") or []])
    except ValidationError:
        return {}


def _applied(room: StoredRoomSpec, spec: RoomInterventionSpec) -> SpecWrite | None:
    """The proposal's spec, unless the room has a newer one or was cleared since. It has the
    client's confirmations already (the card is closed while the team has the quote); their
    limits may have reached the stored spec after it."""
    if room.cleared_at is not None:
        return SpecWrite(room, spec) if room.cleared_at < spec.generated_at else None
    if room.spec is None:
        return SpecWrite(room, spec)
    if room.spec.generated_at >= spec.generated_at:
        return None
    requests = merge_requests(room.spec.client_requests, spec.client_requests)
    return SpecWrite(room, spec.model_copy(update={"client_requests": requests}))


async def read_applied(
    transaction: Any, db: Any, project_id: str, specs: Sequence[RevisionRoomSpec]
) -> list[SpecWrite]:
    """What to write when the team applies a proposal with `specs`."""
    writes: list[SpecWrite] = []
    for room_id, spec in _by_room(specs).items():
        room = await read_room_spec(transaction, db, project_id, room_id)
        if room is not None and (write := _applied(room, spec)) is not None:
            writes.append(write)
    return writes


async def read_restored(
    transaction: Any, db: Any, project_id: str, quote_ref: Any, *, version: int, current: int
) -> list[SpecWrite]:
    """What to write when the team restores the revision `version` of a quote now at `current`.

    A room goes back only from the spec of a proposal applied after `version`: one analysed
    again since is the client's. It keeps what the client confirmed or ruled out meanwhile."""
    revisions = await read_recent_revisions(transaction, quote_ref, current)
    source = next((r for r in revisions if r["version"] <= version and r.get("actor_kind") == "ai"), {})
    before = _revision_specs(source)
    if not before:
        return []  # nobody knows what the rooms had
    undone: dict[str, set[datetime]] = {}
    for revision in revisions:
        if revision["version"] > version and revision.get("reason") == PROPOSAL_APPLIED_REASON:
            for room_id, spec in _revision_specs(revision).items():
                undone.setdefault(room_id, set()).add(spec.generated_at)
    applied_again = source.get("reason") == PROPOSAL_APPLIED_REASON
    writes: list[SpecWrite] = []
    for room_id in before.keys() | undone.keys() if applied_again else undone:
        room = await read_room_spec(transaction, db, project_id, room_id)
        if room is None:
            continue
        spec = before.get(room_id)
        if applied_again and spec is not None and (write := _applied(room, spec)) is not None:
            writes.append(write)
        elif room.spec is not None and room.spec.generated_at in undone.get(room_id, ()):
            if spec is None:
                writes.append(SpecWrite(room, None))
            elif spec.generated_at != room.spec.generated_at:
                writes.append(SpecWrite(room, apply_confirmations(spec, room.spec)[0]))
    return writes
