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


def with_sourced_conditions(
    analysis: InsightAnalysis,
    library: AssemblyLibrary,
    *,
    said: Sequence[str],
    stored: RoomInterventionSpec | None,
    has_photo: bool,
) -> InsightAnalysis:
    """The analysis with only the choice conditions somebody can answer for: the client's
    words (`said`), their own request, the photo (the walls only) or the stored spec, when
    the model says them again. `condition_sources` keeps what the code accepted."""
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    requested = named_conditions(analysis.client_requests, said)
    before = {p.assembly_id: p for p in stored.packages} if stored is not None else {}

    def checked(package: PackageChoice) -> PackageChoice:
        if (assembly := by_id.get(package.assembly_id)) is None:
            return package
        choices = _conditions(assembly)
        visible = _conditions(assembly, _PHOTO_CHOICES) if has_photo else set()
        told = {s.condition for s in package.condition_sources if s.source == "client" and wrote(s.words, said)}
        seen = {s.condition for s in package.condition_sources if s.source == "photo"} & visible
        old = before.get(package.assembly_id)
        kept: list[str] = []
        sources: list[ConditionSource] = []
        for condition in package.conditions:
            if condition not in choices:
                kept.append(condition)
                continue
            if condition in told or condition in requested:
                source = "client"
            elif condition in seen or (old is not None and condition in old.from_photo):
                source = "photo"
            elif old is not None and condition in old.conditions:
                source = ""
            else:
                continue
            kept.append(condition)
            if source:
                sources.append(ConditionSource.model_validate({"condition": condition, "source": source}))
        if dropped := sorted(set(package.conditions) - set(kept)):
            logger.info(
                "[ConditionSources] Conditions without a source left to the default.",
                extra={"assembly_id": package.assembly_id, "conditions": dropped},
            )
        return package.model_copy(update={"conditions": kept, "condition_sources": sources})

    return analysis.model_copy(update={"packages": [checked(package) for package in analysis.packages]})
