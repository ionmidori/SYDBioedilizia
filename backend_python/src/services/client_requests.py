"""The register of what the client asked for in a room (`RoomInterventionSpec.client_requests`).

The model reads the latest messages, not the whole chat: a limit said long ago ("non
spostare gli scarichi") stays until the client says something else about it. Each draft
is checked against it (`request_warnings`): the technician reads what does not match. One
line alone is taken out, a drain the client does not want moved (`without_forbidden`).
The warnings quote the client: never log them. Pure: no I/O.
"""
import logging
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from src.core.money import sum_quantities, to_decimal
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.intervention_spec import (
    CLIENT_REQUESTS_MAX,
    ClientRequest,
    RequestElement,
    RoomInterventionSpec,
    work_key,
)
from src.services.insight_engine import InsightAnalysis
from src.services.intervention_expansion import ExpandedLine, Expansion, ExpansionWarning, requested_actions
from src.utils.data_sanitizer import sanitize_line

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ElementCodes:
    """The price-book lines that work on one element of the room."""
    label: str  # what the technician reads
    anywhere: frozenset[str] = frozenset()
    # Lines that a package also has for other reasons: they count only outside the packages.
    single: frozenset[str] = frozenset()
    packages: frozenset[str] = frozenset()  # every line of these packages
    # The two below touch the element but are not the work asked on it: they count against a
    # limit only (a smoothing is no painting, a hob socket no new wiring).
    limits_only: frozenset[str] = frozenset()
    # One line of one package, (package id, SKU): the same SKU in another package is not this element.
    package_lines: frozenset[tuple[str, str]] = frozenset()


def _codes(
    label: str, anywhere: str = "", *, single: str = "", packages: str = "",
    limits_only: str = "", package_lines: str = "",
) -> ElementCodes:
    pairs = (pair.split(":") for pair in package_lines.split())
    return ElementCodes(
        label, frozenset(anywhere.split()), frozenset(single.split()), frozenset(packages.split()),
        frozenset(limits_only.split()), frozenset((package, sku) for package, sku in pairs),
    )


ELEMENT_CODES: Mapping[RequestElement, ElementCodes] = {
    "scarichi": _codes("scarichi", "IMP-ID-002 IMP-ID-003", single="IMP-ID-001 CUC-ID-001 BAG-PIATTO-001"),
    "punti_acqua": _codes("punti acqua", "IMP-ID-001 CUC-ID-001"),
    "pavimento": _codes("pavimento", "DEM-002 PAV-001 PAV-002 PAV-003 PAV-004 PAV-005 PAV-006 TERM-PAV-001"),
    "rivestimento_pareti": _codes("rivestimento delle pareti", "DEM-003 BAG-RIV-001 CUC-RIV-001"),
    # MUR-005 smooths the walls of the kitchen package, the ceiling in the ceiling one.
    "pareti": _codes(
        "pareti", "PIT-002 PIT-003 CS-003", single="PIT-001 MUR-004 MUR-005 MUR-008",
        packages="ASM-PARETI-BIANCHE", limits_only="ISO-TERM-002", package_lines="ASM-CUCINA-FULL:MUR-005",
    ),
    "tramezzi": _codes("tramezzi", "DEM-001 MUR-001 MUR-002 MUR-003 MUR-006 MUR-007"),
    "soffitto": _codes("soffitto", "CS-001 CS-002", packages="ASM-SOFFITTO"),
    "sanitari": _codes("sanitari", "DEM-006 DEM-009 BAG-SAN-001 BAG-SAN-002 BAG-POSA-001"),
    "box_doccia": _codes("box doccia", "DEM-007 BAG-BOX-001 IMP-ID-002 BAG-PIATTO-001 BAG-POSA-001"),
    "rubinetteria": _codes("rubinetteria", "IMP-ID-004 BAG-POSA-001"),
    "infissi": _codes("infissi", "DEM-004 INF-FIN-001 INF-FIN-002 INF-FIN-003 INF-PFI-001 INF-CTR-001 PIT-004"),
    "porte": _codes("porte", "DEM-005 INF-POR-001 INF-POR-002 INF-POR-003 INF-POR-004 INF-SOG-001"),
    "impianto_elettrico": _codes(
        "impianto elettrico", "IMP-EL-001 IMP-EL-002 IMP-EL-003 IMP-EL-004 IMP-EL-005 IMP-EL-006",
        limits_only="CUC-EL-001",
    ),
    # TERM-PAV-001 is a floor work too: it breaks the floor.
    "riscaldamento": _codes(
        "riscaldamento",
        "TERM-RAD-001 TERM-RAD-002 TERM-PAV-001 TERM-CAL-001 TERM-CAL-002 TERM-CAL-003 TERM-FANCOIL-001",
    ),
    "altro": _codes("altro"),
}


def _subject(request: ClientRequest) -> tuple[str, str]:
    """What a request is about: its element or, for "altro", its own words."""
    return request.element, request.words.casefold() if request.element == "altro" else ""


def _wording(request: ClientRequest) -> tuple[str, str]:
    return request.element, request.words.casefold()


def _distinct(requests: Iterable[ClientRequest]) -> list[ClientRequest]:
    unique: dict[tuple[str, ...], ClientRequest] = {}
    for request in requests:
        unique.setdefault((request.intent, *_wording(request)), request)
    return list(unique.values())


def constraints(requests: Iterable[ClientRequest]) -> list[ClientRequest]:
    """The limits among the requests: what to keep, not to touch, or to do only in part."""
    return [r for r in requests if r.intent != "do"]


def merge_requests(stored: Sequence[ClientRequest], fresh: Sequence[ClientRequest]) -> list[ClientRequest]:
    """The register after a new analysis: its works, its limits, and the stored limits
    the client did not lift: a new work on their element does, another limit does not
    (it may be about another door of the room), unless it says the same words.

    A work already in the register is no news: repeated without its limit ("dipingi
    le pareti", once "ma non quella in pietra"), it does not cancel it. So the work of
    a stored limit stays too when the analysis skips it: repeated later, it is no news."""
    known_works = {_subject(r) for r in stored if r.intent == "do"}
    limited = {_subject(r) for r in constraints(stored)}
    works = {_subject(r) for r in fresh if r.intent == "do"}
    restated = {_wording(r) for r in constraints(fresh)}
    merged = _distinct([
        *constraints(fresh),
        *(r for r in constraints(stored) if _subject(r) not in works - known_works and _wording(r) not in restated),
        *(r for r in fresh if r.intent == "do"),
        *(r for r in stored if r.intent == "do" and _subject(r) in limited - works),
    ])
    if len(merged) > CLIENT_REQUESTS_MAX:
        logger.warning(
            "[ClientRequests] Register over its bound: the last entries are cut.",
            extra={"cut": len(merged) - CLIENT_REQUESTS_MAX},
        )
    return merged[:CLIENT_REQUESTS_MAX]


_CONDITION = re.compile(r"\bif_\w+")


def _plain(text: str) -> str:
    """Words as they are compared: no case, no punctuation."""
    return " ".join(re.sub(r"\W+", " ", sanitize_line(text).casefold()).split())


def wrote(words: str, said: Iterable[str]) -> bool:
    """Whether the client wrote these words, whole, in one of their messages (`said`)."""
    found = _plain(words)
    return bool(found) and any(f" {found} " in f" {_plain(message)} " for message in said)


def named_conditions(requests: Iterable[ClientRequest], said: Sequence[str]) -> set[str]:
    """The conditions a request names (`covered_by`) with words the client wrote."""
    return {
        condition
        for request in requests if wrote(request.words, said)
        for reference in request.covered_by
        for condition in _CONDITION.findall(reference)
    }


def asked_out(analysis: InsightAnalysis, library: AssemblyLibrary, said: Sequence[str]) -> set[str]:
    """The SKUs the client asked to leave out through a condition. All three hold: the package
    says the condition takes the line out (`unless`), the analysis chose it for that package,
    and a request names it (`covered_by`) with words the client wrote (`said`). A condition
    read from a photo, or one only the stored spec has, asks nothing."""
    named = named_conditions(analysis.client_requests, said)
    by_id = {assembly.id: assembly for assembly in library.assemblies}
    return {
        item.sku
        for choice in analysis.packages if choice.assembly_id in by_id
        for phase in by_id[choice.assembly_id].phases
        for item in phase.skus if named.intersection(choice.conditions, item.unless)
    }


def with_constraints(spec: RoomInterventionSpec, fresh: Sequence[ClientRequest]) -> RoomInterventionSpec:
    """The spec with the new limits alone, when the works of their analysis are not saved
    on it: its works, in the register too, stay as they are."""
    works = [r for r in spec.client_requests if r.intent == "do"]
    return spec.model_copy(update={
        "client_requests": merge_requests(spec.client_requests, [*constraints(fresh), *works]),
    })


def without_lifted_limits(requests: Iterable[ClientRequest], replaced: Collection[str]) -> list[ClientRequest]:
    """The register after the client chose on the card to replace some elements: they are no
    longer ones to keep. A limit said later comes back with the next analysis."""
    return [r for r in requests if r.intent not in ("keep", "do_not_touch") or r.element not in replaced]


def _names_one(reference: str, references: Collection[str]) -> bool:
    return any(found in references for found in (*_CONDITION.findall(reference), *_codes_in(reference)))


def without_left_options(requests: Iterable[ClientRequest], references: Collection[str]) -> list[ClientRequest]:
    """The register after the client left some options on the card (`references`: their
    conditions and SKUs). A work loses them and goes with its last one; a limit that names
    one goes."""
    kept: list[ClientRequest] = []
    for request in requests:
        covered_by = [r for r in request.covered_by if not _names_one(r, references)]
        if len(covered_by) == len(request.covered_by):
            kept.append(request)
        elif request.intent == "do" and covered_by:
            kept.append(request.model_copy(update={"covered_by": covered_by}))
    return kept


def without_requests(spec: RoomInterventionSpec) -> RoomInterventionSpec:
    """The spec with an empty register."""
    return spec.model_copy(update={"client_requests": []})


# ── The draft against the register ────────────────────────────────────────────


def _lines_on(element: RequestElement, expansion: Expansion, *, limit: bool = False) -> list[ExpandedLine]:
    """The lines of the draft that work on the element; with `limit`, also those that only
    touch it."""
    codes = ELEMENT_CODES[element]
    return [
        line for line in expansion.lines
        if line.sku in codes.anywhere
        or (line.assembly_id is None and line.sku in codes.single)
        or line.assembly_id in codes.packages
        or (limit and (line.sku in codes.limits_only or (line.assembly_id, line.sku) in codes.package_lines))
    ]


def _lines_against(
    limit: ClientRequest, expansion: Expansion, analysis: InsightAnalysis, library: AssemblyLibrary
) -> list[ExpandedLine]:
    """The lines that work on what the client limits. Not those of a package that already does
    as they say (`element_choices`): what is left of its lines is how the element is kept.
    Taking it off to put it back keeps it, but touches it."""
    lines = _lines_on(limit.element, expansion, limit=True)
    respected = {"keep": ("keep", "reuse"), "do_not_touch": ("keep",)}.get(limit.intent, ())
    if requested_actions(analysis).get(limit.element) not in respected:
        return lines
    keeping = {a.id for a in library.assemblies if any(e.element == limit.element for e in a.elements)}
    return [line for line in lines if line.assembly_id not in keeping]


def _by_hand_against(
    limit: ClientRequest, expansion: Expansion, analysis: InsightAnalysis, library: AssemblyLibrary
) -> list[str]:
    """The works on what the client limits that no price-book line prices: the supplies of a
    package, the codes quoted by hand and, on what is not to be touched, taking it off to put
    it back."""
    elements = [e for a in library.assemblies for e in a.elements if e.element == limit.element]
    against = {("package", work) for e in elements for work in e.supply_manual}
    if limit.intent == "do_not_touch" and requested_actions(analysis).get(limit.element) == "reuse":
        against |= {("reuse", e.reuse_work) for e in elements if e.reuse_work}
    codes = ELEMENT_CODES[limit.element]
    return [
        m.work for m in expansion.manual_work
        if (m.origin, m.work) in against or m.sku in codes.anywhere | codes.single
    ]


def _with_quantity(sku: str, qty: Decimal, units: Mapping[str, str]) -> str:
    shown = f"{qty.normalize():f}".replace(".", ",")
    return f"{sku} ({shown} {units[sku]})" if sku in units else f"{sku} ({shown})"


def _against(
    limit: ClientRequest, lines: Sequence[ExpandedLine], by_hand: Sequence[str], units: Mapping[str, str]
) -> ExpansionWarning:
    works = [*(_with_quantity(line.sku, line.qty, units) for line in lines), *(f"«{work}» da quotare a mano" for work in by_hand)]
    found = ", ".join(works)
    if limit.intent == "only_part":
        message = f"Il cliente chiede solo una parte («{limit.words}»): controlla {found or 'le quantità'}."
    else:
        verb = "tenere" if limit.intent == "keep" else "non toccare"
        label = ELEMENT_CODES[limit.element].label
        message = f"Il cliente chiede di {verb}: {label} («{limit.words}»), ma la bozza ha {found}: verificare."
    return ExpansionWarning("constraint_violated", message, tuple(dict.fromkeys(line.sku for line in lines)))


# A price-book or package code inside a text: "PAV-001", "ASM-BAGNO-FULL".
_CODE = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")
_WORDS_SHOWN = 5


def _quoted_words(requests: Sequence[ClientRequest]) -> str:
    words = [f"«{request.words}»" for request in requests]
    more = len(words) - _WORDS_SHOWN
    return ", ".join(words[:_WORDS_SHOWN]) + (f" e altre {more}" if more > 0 else "")


def _codes_in(reference: str) -> list[str]:
    return _CODE.findall(reference.upper())


# Moving a drain: a line of its own, in no package. The only one the check takes out.
_MOVED_DRAIN = "IMP-ID-003"


def without_forbidden(
    analysis: InsightAnalysis,
    requests: Sequence[ClientRequest],
    quoted_skus: Collection[str] | None,
    units: Mapping[str, str],
) -> tuple[InsightAnalysis, list[ExpansionWarning]]:
    """The analysis without the moved drain the client rules out, and what to tell the
    technician. It stays when the room's quote already has it (`quoted_skus`; None: not
    known) or the client asked for it too, for one drain at least: then `request_warnings` tells. The spec keeps
    it: each recalculation takes it out again, or not, from the register of that moment."""
    limits = [r for r in requests if r.element == "scarichi" and r.intent in ("keep", "do_not_touch")]
    moved = [s for s in analysis.suggestions if s.sku == _MOVED_DRAIN]
    if not (limits and moved) or quoted_skus is None or _MOVED_DRAIN in quoted_skus:
        return analysis, []
    if any(
        r.element == "scarichi" or any(_MOVED_DRAIN in _codes_in(reference) for reference in r.covered_by)
        for r in requests if r.intent in ("do", "only_part")
    ):
        return analysis, []
    line = _with_quantity(_MOVED_DRAIN, sum_quantities(to_decimal(s.qty) for s in moved), units)
    message = (
        f"Il cliente chiede di non spostare gli scarichi ({_quoted_words(limits)}): tolta {line}. "
        "Se serve, aggiungila a mano."
    )
    allowed = analysis.model_copy(update={
        "suggestions": [s for s in analysis.suggestions if s.sku != _MOVED_DRAIN],
    })
    return allowed, [ExpansionWarning("constraint_applied", message, (_MOVED_DRAIN,))]


@dataclass(frozen=True)
class _Placed:
    """What the draft holds, as `ClientRequest.covered_by` may name it."""
    codes: frozenset[str]
    texts: frozenset[str]
    conditions: frozenset[str]

    @classmethod
    def of(cls, expansion: Expansion, analysis: InsightAnalysis, library: AssemblyLibrary) -> "_Placed":
        chosen = {choice.assembly_id for choice in analysis.packages}
        packages = {a.id: a.name for a in library.assemblies if a.id in chosen}
        works = [*(m.work for m in expansion.manual_work), *analysis.unmapped_work_requests, *packages.values()]
        return cls(
            codes=frozenset({
                *packages, *(line.sku for line in expansion.lines),
                *(sku for warning in expansion.warnings for sku in warning.skus),
            }),
            texts=frozenset(work_key(work) for work in works) - {""},
            conditions=frozenset(condition for choice in analysis.packages for condition in choice.conditions),
        )

    def names(self, covered_by: Iterable[str]) -> bool:
        """Whether one of the references is in the draft."""
        return any(self._has(reference) for reference in covered_by)

    def _has(self, reference: str) -> bool:
        if not self.codes.isdisjoint(_codes_in(reference)):
            return True
        if not self.conditions.isdisjoint(_CONDITION.findall(reference)):
            return True
        named = work_key(reference)
        return bool(named) and any(named in text or text in named for text in self.texts)


def request_warnings(
    requests: Sequence[ClientRequest],
    expansion: Expansion,
    analysis: InsightAnalysis,
    library: AssemblyLibrary,
    units: Mapping[str, str],
) -> list[ExpansionWarning]:
    """What the technician should check in the draft of a room: the lines that go against a
    limit of the client, the requests found nowhere, the limits no line can tell about.
    Nothing for a room without works: it leaves the quote, or was never in it."""
    if not (expansion.lines or expansion.manual_work):
        return []
    placed = _Placed.of(expansion, analysis, library)
    warnings: list[ExpansionWarning] = []
    unplaced: list[ClientRequest] = []
    unreadable: list[ClientRequest] = []
    for request in requests:
        if request.intent != "do" and request.element == "altro":
            unreadable.append(request)  # no line works on "altro": the code cannot tell
        elif request.intent in ("keep", "do_not_touch"):
            lines = _lines_against(request, expansion, analysis, library)
            by_hand = _by_hand_against(request, expansion, analysis, library)
            if lines or by_hand:
                warnings.append(_against(request, lines, by_hand, units))
        elif not (lines := _lines_on(request.element, expansion)) and not placed.names(request.covered_by):
            unplaced.append(request)
        elif request.intent == "only_part":
            warnings.append(_against(request, lines, (), units))
    if unplaced:
        warnings.append(ExpansionWarning(
            "request_unplaced", f"Richieste del cliente non trovate nella bozza, verificare: {_quoted_words(unplaced)}.",
        ))
    if unreadable:
        warnings.append(ExpansionWarning(
            "request_unplaced",
            f"Limiti del cliente che il controllo non copre, verificare: {_quoted_words(unreadable)}.",
        ))
    return list(dict.fromkeys(warnings))
