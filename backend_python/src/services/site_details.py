"""The floor and the lift of the building: what the chat said merged with what the house
holds, and the checks the team reads with the draft."""
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from google.api_core.exceptions import GoogleAPIError
from pydantic import ValidationError

from src.core.logger import get_logger
from src.db import transactions
from src.db.projects.constants import PROJECTS_COLLECTION
from src.db.projects.freeze import ensure_not_frozen
from src.schemas.quote import QuoteAiWarning
from src.schemas.site_details import SiteDetails
from src.services.quote_build import BuiltDraft

logger = get_logger(__name__)

SITE_DETAILS = "siteDetails"  # field of sessions/{id}
SITE_CHECK_KIND = "site_check"


def site_from_session(session: Mapping[str, object]) -> SiteDetails:
    raw = session.get(SITE_DETAILS)
    if raw is None:
        return SiteDetails()
    try:
        return SiteDetails.model_validate(raw)
    except ValidationError:
        logger.warning("site_details_unreadable")
        return SiteDetails()


def merged_site(stored: SiteDetails, said: Sequence[SiteDetails]) -> SiteDetails:
    """`stored` after one analysis; `said` has one entry per analysed room, in room order.
    What nobody said stays as stored."""
    floors, floors_to_check = _merged_floors(stored, said)
    has_elevator, lift_to_check = _merged_lift(stored, said, floors)
    return SiteDetails(
        floor_number=floors[0] if floors else None,
        second_floor=floors[1] if len(floors) > 1 else None,
        floors_to_check=floors_to_check,
        has_elevator=has_elevator,
        lift_to_check=lift_to_check,
    )


def _merged_floors(stored: SiteDetails, said: Sequence[SiteDetails]) -> tuple[tuple[int, ...], bool]:
    """The floors after what was said, and whether the team has to check them."""
    floors = list(dict.fromkeys(floor for site in said for floor in site.floors))
    if not floors:
        return stored.floors, stored.floors_to_check
    # One room saying the home has two floors is enough: a room on one of them agrees.
    two_floors_said = any(len(site.floors) == 2 for site in said)
    stored_two_floors = len(stored.floors) == 2 and not stored.floors_to_check
    if not two_floors_said and stored_two_floors and set(floors) <= set(stored.floors):
        return stored.floors, False
    return tuple(floors[:2]), len(floors) > (2 if two_floors_said else 1)


def _merged_lift(
    stored: SiteDetails, said: Sequence[SiteDetails], floors: Sequence[int]
) -> tuple[bool | None, bool]:
    """The lift after what was said, and whether the team has to check it."""
    answers = {site.has_elevator for site in said if site.has_elevator is not None}
    if len(answers) == 1:
        return answers.pop(), False
    if answers:  # opposite answers
        return stored.has_elevator, True
    # None of the stored floors is left: it may be another home, with another lift.
    another_home = bool(stored.floors) and not set(floors) & set(stored.floors)
    return (None, False) if another_home else (stored.has_elevator, stored.lift_to_check)


async def remember_site(db: Any, project_id: str, said: Sequence[SiteDetails]) -> SiteDetails:
    """Keep on the house what the chat said and give back what it now holds. Best-effort: on a
    Firestore error what was said serves this draft only. ChatFrozen when the chat is frozen."""
    async def save(transaction: Any) -> SiteDetails:
        await ensure_not_frozen(db, project_id, transaction=transaction)
        ref = db.collection(PROJECTS_COLLECTION).document(project_id)
        snap = await ref.get(transaction=transaction)
        if not snap.exists:
            return merged_site(SiteDetails(), said)
        stored = site_from_session(snap.to_dict() or {})
        merged = merged_site(stored, said)
        if merged != stored:
            # Field by field: what a later release added to the map stays.
            transaction.update(ref, {f"{SITE_DETAILS}.{name}": value for name, value in merged.model_dump().items()})
        return merged

    try:
        return await transactions.run_transaction(db, save)
    except GoogleAPIError as exc:
        logger.warning("site_details_not_saved", extra={"error": type(exc).__name__})
        return merged_site(SiteDetails(), said)


def _floor_name(floor: int) -> str:
    if floor == 0:
        return "piano terra"
    return f"piano {floor}" if floor < 0 else f"{floor}° piano"


def site_notes(site: SiteDetails, *, windows: bool) -> list[str]:
    """What the team checks: two floors or two lift answers nobody explained, and how
    windows get upstairs."""
    notes: list[str] = []
    floors = site.floors
    if site.floors_to_check:
        named = " e ".join(_floor_name(floor) for floor in floors)
        notes.append(f"Il cliente ha indicato {named}: casa su due piani o correzione, da verificare")
        floors = floors[:1]  # the first one said holds
    if site.lift_to_check:
        notes.append("Risposte diverse sull'ascensore: verificare")
    if windows and (access := _access_note(floors, site.has_elevator)):
        notes.append(access)
    return notes


def _access_note(floors: Sequence[int], has_elevator: bool | None) -> str | None:
    """The warning for windows carried up without a lift, or with one nobody named."""
    if has_elevator is True:
        return None
    check = "verificare trasporto e montaggio"
    if not floors:
        if has_elevator is None:
            return None
        return f"Infissi in un edificio senza ascensore, piano non indicato: {check}"
    if max(floors) < 1:
        return None
    lift = "senza ascensore" if has_elevator is False else "ascensore non indicato"
    if len(floors) == 2:
        named = " e ".join(_floor_name(floor) for floor in floors)
        return f"Infissi in un appartamento su due piani ({named}), {lift}: {check}"
    return f"Infissi al {_floor_name(floors[0])}, {lift}: {check}"


def with_site_checks(built: BuiltDraft, site: SiteDetails) -> BuiltDraft:
    """The draft with the checks of its building, computed again on every recalculation."""
    windows = any(room.spec.windows for room in built.specs)
    notes = site_notes(site, windows=windows)
    if not notes:
        return built
    checks = [QuoteAiWarning(kind=SITE_CHECK_KIND, message=note) for note in notes]
    return replace(built, ai_warnings=[*built.ai_warnings, *checks])
