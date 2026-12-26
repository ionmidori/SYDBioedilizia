"""The register of what the client asked for in a room (`RoomInterventionSpec.client_requests`).

It only records: no line, quantity or amount is computed from it. The model reads
the latest messages, not the whole chat: a limit said long ago ("non spostare gli
scarichi") stays until the client says something else about it. Pure: no I/O.
"""
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from src.schemas.intervention_spec import CLIENT_REQUESTS_MAX, ClientRequest, RequestElement, RoomInterventionSpec

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ElementCodes:
    """The price-book lines that work on one element of the room."""
    label: str  # what the technician reads
    anywhere: frozenset[str] = frozenset()
    # Lines that a package also has for other reasons: they count only outside the packages.
    single: frozenset[str] = frozenset()
    packages: frozenset[str] = frozenset()  # every line of these packages


def _codes(label: str, anywhere: str = "", *, single: str = "", packages: str = "") -> ElementCodes:
    return ElementCodes(label, frozenset(anywhere.split()), frozenset(single.split()), frozenset(packages.split()))


ELEMENT_CODES: Mapping[RequestElement, ElementCodes] = {
    "scarichi": _codes("scarichi", "IMP-ID-002 IMP-ID-003", single="IMP-ID-001"),
    "punti_acqua": _codes("punti acqua", "IMP-ID-001"),
    "pavimento": _codes("pavimento", "DEM-002 PAV-001 PAV-002 PAV-003 PAV-004 PAV-005 TERM-PAV-001"),
    "rivestimento_pareti": _codes("rivestimento delle pareti", "DEM-003 BAG-RIV-001"),
    "pareti": _codes(
        "pareti", "PIT-002 PIT-003 CS-003", single="PIT-001 MUR-004 MUR-005", packages="ASM-PARETI-BIANCHE",
    ),
    "tramezzi": _codes("tramezzi", "DEM-001 MUR-001 MUR-002 MUR-003"),
    "soffitto": _codes("soffitto", "CS-001 CS-002", packages="ASM-SOFFITTO"),
    "sanitari": _codes("sanitari", "DEM-006 BAG-SAN-001 BAG-SAN-002"),
    "box_doccia": _codes("box doccia", "DEM-007 BAG-BOX-001 IMP-ID-002"),
    "rubinetteria": _codes("rubinetteria", "IMP-ID-004"),
    "infissi": _codes("infissi", "DEM-004 INF-FIN-001 INF-FIN-002 PIT-004"),
    "porte": _codes("porte", "DEM-005 INF-POR-001 INF-POR-002 INF-POR-003"),
    "impianto_elettrico": _codes(
        "impianto elettrico", "IMP-EL-001 IMP-EL-002 IMP-EL-003 IMP-EL-004 IMP-EL-005 IMP-EL-006",
    ),
    # TERM-PAV-001 is a floor work too: it breaks the floor.
    "riscaldamento": _codes("riscaldamento", "TERM-RAD-001 TERM-PAV-001 TERM-CAL-001 TERM-FANCOIL-001"),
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


def with_constraints(spec: RoomInterventionSpec, fresh: Sequence[ClientRequest]) -> RoomInterventionSpec:
    """The spec with the new limits alone, when the works of their analysis are not saved
    on it: its works, in the register too, stay as they are."""
    works = [r for r in spec.client_requests if r.intent == "do"]
    return spec.model_copy(update={
        "client_requests": merge_requests(spec.client_requests, [*constraints(fresh), *works]),
    })


def without_requests(spec: RoomInterventionSpec) -> RoomInterventionSpec:
    """The spec with an empty register."""
    return spec.model_copy(update={"client_requests": []})
