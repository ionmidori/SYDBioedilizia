"""Which conditions of the card's choices a new analysis may set. Pure: no I/O.

The model is told to set them only when the client said them or the photo shows them, and
says where each comes from; a condition without a source the code accepts is left out, so
the package's default applies and the team is told the client did not choose.
"""
from collections.abc import Sequence

from src.core.logger import get_logger
from src.schemas.assembly_library import Assembly, AssemblyLibrary
from src.schemas.intervention_spec import RoomInterventionSpec
from src.services.client_requests import named_conditions, wrote
from src.services.insight_engine import ConditionSource, InsightAnalysis, PackageChoice

logger = get_logger(__name__)

# A photo shows how the walls are; a laying or a new material is a decision nobody sees.
_PHOTO_CHOICES = frozenset({"stato_pareti"})


def _conditions(assembly: Assembly, choices: frozenset[str] | None = None) -> set[str]:
    """The conditions of the card's choices of a package (`choices`: only those)."""
    return {
        option.conditional
        for choice in assembly.choices if choices is None or choice.choice in choices
        for option in choice.options if option.conditional
    }


def _hold_stored(assembly: Assembly, dropped: Sequence[str], kept: list[str], stored: Sequence[str]) -> list[str]:
    """After a condition was dropped: every choice left without one takes back the stored one
    (added to `kept`), as nothing the analysis says of it can be answered for. The team's
    checks for what was left out and no "non indicato dal cliente" line would report."""
    notes: list[str] = []
    for choice in assembly.choices:
        names = {option.conditional for option in choice.options if option.conditional}
        if names.intersection(kept):
            continue
        held = [name for name in stored if name in names]
        kept.extend(held)
        lost = ", ".join(f"«{o.label}»" for o in choice.options if o.conditional in dropped)
        if lost and (held or assembly.default_option(choice).conditional is None):
            stays = ", ".join(f"«{o.label}»" for o in choice.options if o.conditional in held)
            notes.append(
                f"{choice.label}: la nuova analisi indica {lost} senza le parole del cliente: non applicato"
                f"{f', resta {stays}' if stays else ''}. Verificare con il cliente"
            )
    return notes


def with_sourced_conditions(
    analysis: InsightAnalysis,
    library: AssemblyLibrary,
    *,
    said: Sequence[str],
    stored: RoomInterventionSpec | None,
    has_photo: bool,
) -> tuple[InsightAnalysis, list[str]]:
    """The analysis with only the choice conditions somebody can answer for: the client's
    words (`said`), their own request, the photo (the walls only) or the stored spec, when
    the model says them again. `condition_sources` keeps what the code accepted. With the
    team's checks for the changes left out (`_hold_stored`)."""
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    requested = named_conditions(analysis.client_requests, said)
    before = {p.assembly_id: p for p in stored.packages} if stored is not None else {}
    notes: list[str] = []

    def checked(package: PackageChoice) -> PackageChoice:
        if (assembly := by_id.get(package.assembly_id)) is None:
            return package
        choices = _conditions(assembly)
        visible = _conditions(assembly, _PHOTO_CHOICES) if has_photo else set()
        told = {s.condition for s in package.condition_sources if s.source == "client" and wrote(s.words, said)}
        seen = {s.condition for s in package.condition_sources if s.source == "photo"} & visible
        old = before.get(package.assembly_id)
        held = old.conditions if old is not None else []
        photo = set(old.from_photo) if old is not None else set()
        kept: list[str] = []
        for condition in package.conditions:
            said_now = condition in told or condition in requested
            if condition not in choices or said_now or condition in seen or condition in held:
                kept.append(condition)
        if dropped := sorted(set(package.conditions) - set(kept)):
            notes.extend(_hold_stored(assembly, dropped, kept, held))
            logger.info(
                "[ConditionSources] Conditions without a source left out.",
                extra={"assembly_id": package.assembly_id, "conditions": dropped},
            )
        sources: list[ConditionSource] = []
        for condition in (c for c in kept if c in choices):
            if condition in told or condition in requested:
                source = "client"
            elif condition in photo or (condition in seen and condition not in held):
                source = "photo"  # what was stored as said stays said
            else:
                continue
            sources.append(ConditionSource.model_validate({"condition": condition, "source": source}))
        return package.model_copy(update={"conditions": kept, "condition_sources": sources})

    packages = [checked(package) for package in analysis.packages]
    return analysis.model_copy(update={"packages": packages}), notes
