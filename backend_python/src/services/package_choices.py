"""The choices of a package the client makes on the card (L5, PR 5): laying, material,
state of the walls, boiler, windows.

The library says which choices a package offers and the condition each option stands for.
A confirmed option is kept in `RoomInterventionSpec.package_choices` and written into the
package's conditions, so the expansion reads conditions only. A request of the client
for an option they then left stays in the register but is not checked. Pure: no I/O.
"""
from collections import Counter
from collections.abc import Iterator, Sequence

from src.schemas.assembly_library import Assembly, AssemblyChoice, AssemblyChoiceOption, AssemblyLibrary
from src.schemas.confirmation import PackageChoiceState, PackageOption
from src.schemas.intervention_spec import (
    ClientRequest,
    RoomInterventionSpec,
    StoredAdminCheck,
    StoredPackage,
    StoredPackageChoice,
)
from src.services.client_requests import without_left_options
from src.services.insight_engine import InsightAnalysis, PackageChoice
from src.services.intervention_expansion import chosen_items, merged_conditions, merged_photo
from src.services.room_sku_domain import assembly_allowed

_Confirmed = tuple[Assembly, AssemblyChoice, AssemblyChoiceOption]


def choice_key(assembly_id: str, choice: str) -> str:
    """One choice of one package, as the checks and the card name it."""
    return f"{assembly_id}:{choice}"


def _option(choice: AssemblyChoice, name: str | None) -> AssemblyChoiceOption | None:
    return next((option for option in choice.options if option.option == name), None)


def _holding(choice: AssemblyChoice, conditions: set[str]) -> list[AssemblyChoiceOption]:
    return [option for option in choice.options if option.conditional in conditions]


def _labels(choices: Sequence[tuple[Assembly, AssemblyChoice]]) -> list[str]:
    """The choices' labels; one that two packages share names its package."""
    count = Counter(choice.label for _, choice in choices)
    return [f"{c.label} ({a.name})" if count[c.label] > 1 else c.label for a, c in choices]


def _offered(confirmed: Sequence[StoredPackageChoice], library: AssemblyLibrary) -> Iterator[_Confirmed]:
    """The confirmed choices the library still offers."""
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    for stored in confirmed:
        if (assembly := by_id.get(stored.assembly_id)) is None:
            continue
        for choice in assembly.choices:
            if choice.choice == stored.choice and (option := _option(choice, stored.option)):
                yield assembly, choice, option


def _shown_option(
    assembly: Assembly, choice: AssemblyChoice, conditions: set[str], confirmed: str | None
) -> tuple[AssemblyChoiceOption, bool, bool] | None:
    """(option, confirmed, defaulted). None when several hold: showing one would lose the
    others, the team decides."""
    if option := _option(choice, confirmed):
        return option, True, False
    holding = _holding(choice, conditions)
    if len(holding) > 1:
        return None
    return (holding[0], False, False) if holding else (assembly.default_option(choice), False, True)


def choice_states(
    spec: RoomInterventionSpec, library: AssemblyLibrary, room_type: str | None = None
) -> list[PackageChoiceState]:
    """The choices of a section's packages as the card shows them."""
    confirmed = {choice_key(c.assembly_id, c.choice): c.option for c in spec.package_choices}
    actions = {c.element: c.action for c in reversed(spec.element_choices)}  # the first of an element wins
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    photo = merged_photo(spec.packages)
    shown: list[tuple[Assembly, AssemblyChoice, AssemblyChoiceOption, bool, bool]] = []
    for assembly_id, conditions in merged_conditions(spec.packages).items():
        assembly = by_id.get(assembly_id)
        if assembly is None or not assembly_allowed(assembly, room_type):
            continue
        for choice in assembly.choices:
            if choice.element and actions.get(choice.element, "replace") != "replace":
                continue
            if found := _shown_option(
                assembly, choice, conditions, confirmed.get(choice_key(assembly.id, choice.choice))
            ):
                shown.append((assembly, choice, *found))
    labels = _labels([(assembly, choice) for assembly, choice, *_ in shown])
    return [
        PackageChoiceState(
            assembly_id=assembly.id, choice=choice.choice, label=label, option=option.option,
            confirmed=is_confirmed, defaulted=defaulted,
            from_photo=not is_confirmed and option.conditional in photo.get(assembly.id, set()),
            options=[PackageOption(option=o.option, label=o.label) for o in choice.options],
        )
        for label, (assembly, choice, option, is_confirmed, defaulted) in zip(labels, shown, strict=True)
    ]


def with_confirmed_choices[P: (StoredPackage, PackageChoice)](
    packages: Sequence[P], confirmed: Sequence[StoredPackageChoice], library: AssemblyLibrary
) -> list[P]:
    """The packages with the condition of each confirmed option in place of its group's."""
    offered = list(_offered(confirmed, library))

    def settled(package: P) -> P:
        conditions = list(package.conditions)
        chosen_groups: set[str] = set()  # what the client chose is no longer the photo's word
        for assembly, choice, option in offered:
            if assembly.id != package.assembly_id:
                continue
            group = {o.conditional for o in choice.options if o.conditional}
            chosen_groups |= group
            at = next((i for i, name in enumerate(conditions) if name in group), len(conditions))
            conditions = [name for name in conditions if name not in group]
            if option.conditional:
                conditions.insert(at, option.conditional)
        if isinstance(package, StoredPackage):
            marks = {"from_photo": [name for name in package.from_photo if name not in chosen_groups]}
        else:
            marks = {"condition_sources": [s for s in package.condition_sources if s.condition not in chosen_groups]}
        return package.model_copy(update={"conditions": conditions, **marks})

    return [settled(package) for package in packages]


def _left_references(
    packages: Sequence[StoredPackage] | Sequence[PackageChoice],
    confirmed: Sequence[StoredPackageChoice],
    library: AssemblyLibrary,
) -> set[str]:
    """The conditions and SKUs of the options the client left, unless a package of the
    section still has them. `packages`: already settled."""
    chosen = merged_conditions(packages)
    left: set[str] = set()
    for assembly, choice, option in _offered(confirmed, library):
        if assembly.id not in chosen:
            continue
        dropped = {o.conditional for o in choice.options if o.conditional and o.option != option.option}
        left |= dropped
        left |= {item.sku for phase in assembly.phases for item in phase.skus if item.conditional in dropped}
    for assembly in library.assemblies:
        if (conditions := chosen.get(assembly.id)) is not None:
            left -= conditions | {item.sku for item, _ in chosen_items(assembly, conditions)}
    return left


def settled_choices(spec: RoomInterventionSpec, library: AssemblyLibrary) -> RoomInterventionSpec:
    """The spec with its conditions as the confirmed choices say. Settling it again changes
    nothing. Its register stays whole (`live_requests`)."""
    if not spec.package_choices:
        return spec
    packages = with_confirmed_choices(spec.packages, spec.package_choices, library)
    return spec.model_copy(update={"packages": packages})


def live_requests(spec: RoomInterventionSpec, library: AssemblyLibrary) -> list[ClientRequest]:
    """The requests of a spec to check its lines against: without what the client left on the
    card. The stored register keeps them, so a work said again is no news to `merge_requests`
    and lifts no limit."""
    if not spec.package_choices:
        return list(spec.client_requests)
    packages = with_confirmed_choices(spec.packages, spec.package_choices, library)
    return without_left_options(spec.client_requests, _left_references(packages, spec.package_choices, library))


def settled_analysis(
    analysis: InsightAnalysis,
    requests: Sequence[ClientRequest],
    stored: RoomInterventionSpec | None,
    library: AssemblyLibrary,
) -> tuple[InsightAnalysis, list[ClientRequest]]:
    """`settled_choices` on a new analysis and the requests it is checked against."""
    if stored is None or not stored.package_choices:
        return analysis, list(requests)
    packages = with_confirmed_choices(analysis.packages, stored.package_choices, library)
    left = _left_references(packages, stored.package_choices, library)
    return analysis.model_copy(update={"packages": packages}), without_left_options(requests, left)


def package_choice_checks(
    analysis: InsightAnalysis, stored: RoomInterventionSpec | None, library: AssemblyLibrary
) -> list[StoredAdminCheck]:
    """The team's checks for the confirmed choices a new analysis contradicts. An option
    without a condition cannot be said by the model, so only the others contradict."""
    if stored is None:
        return []
    model = merged_conditions(analysis.packages)
    confirmed = list(_offered(stored.package_choices, library))
    labels = _labels([(assembly, choice) for assembly, choice, _ in confirmed])
    checks: list[StoredAdminCheck] = []
    for label, (assembly, choice, option) in zip(labels, confirmed, strict=True):
        others = [o.label for o in _holding(choice, model.get(assembly.id, set())) if o.option != option.option]
        if others:
            said = ", ".join(f'"{other}"' for other in others)
            checks.append(StoredAdminCheck(
                message=(
                    f'{label}: il cliente ha confermato "{option.label}", la nuova analisi indica {said}. '
                    "Usata la scelta confermata"
                ),
                element=choice_key(assembly.id, choice.choice),
            ))
    return checks


def choice_texts(confirmed: Sequence[StoredPackageChoice], library: AssemblyLibrary) -> list[str]:
    """"Posa del pavimento: Posare sopra", one for each confirmed choice, for the team."""
    offered = list(_offered(confirmed, library))
    labels = _labels([(assembly, choice) for assembly, choice, _ in offered])
    return [f"{label}: {option.label}" for label, (_, _, option) in zip(labels, offered, strict=True)]
