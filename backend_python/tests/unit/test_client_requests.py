"""S4.2: what the client asked for in a room, or ruled out, stays in the room's spec.

The draft is checked against it (S4.3): works, measures and amounts never depend on it.
"""
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import get_args

import pytest
from src.schemas.admin_quote import QuoteProposal
from src.schemas.assembly_library import AssemblyLibrary, ElementAction
from src.schemas.confirmation import ChoiceConfirmation, ConfirmationUpdate, MeasureConfirmation
from src.schemas.intervention_spec import (
    CLIENT_REQUESTS_MAX,
    ClientRequest,
    RequestElement,
    RequestIntent,
    RoomInterventionSpec,
    StoredExtraItem,
    StoredMeasure,
    StoredPackage,
)
from src.schemas.quote import QuoteFinancials, QuoteItem, QuoteRevision, RevisionRoomSpec
from src.services import quote_build
from src.services.assembly_library import load_library, referenced_skus
from src.services.client_requests import (
    ELEMENT_CODES,
    merge_requests,
    request_warnings,
    with_constraints,
    without_forbidden,
)
from src.services.insight_engine import ElementChoice, InsightAnalysis, PackageChoice, SKUItemSuggestion
from src.services.intervention_expansion import ExpansionWarning, KeptItem, expand
from src.services.quote_build import _has_no_works, expand_checked, expand_stored_spec, price_book_units, section_skus
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import build_revision
from src.services.quote_proposal import proposal_payload
from src.services.spec_confirmation import confirm
from src.tools import quote_tools

T0 = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
_BARE_SPEC = {"library_version": "2.1.0", "generated_at": T0}


def _stored_with(requests: object) -> RoomInterventionSpec:
    return RoomInterventionSpec.from_stored({**_BARE_SPEC, "photo_net": True, "client_requests": requests})


def _entry(**fields: object) -> dict[str, object]:
    return {"intent": "do_not_touch", "element": "scarichi", "words": "non spostare gli scarichi", **fields}


def test_a_spec_without_requests_reads_and_dumps_as_before() -> None:
    spec = RoomInterventionSpec.model_validate(_BARE_SPEC)
    assert spec.client_requests == []
    # A backend rolled back past the field refuses an unknown key: an empty register is no key.
    assert "client_requests" not in spec.model_dump()
    assert "client_requests" not in spec.model_dump(mode="json")


def test_a_request_is_read_back_as_it_was_written() -> None:
    spec = _stored_with([_entry(words="x" * 199 + " y", covered_by=["BAG-001"])])
    assert spec.client_requests[0].intent == "do_not_touch"
    assert spec.client_requests[0].element == "scarichi"
    assert spec.client_requests[0].covered_by == ["BAG-001"]
    assert RoomInterventionSpec.from_stored(spec.model_dump()) == spec


def test_a_long_or_broken_request_never_fails_the_quote() -> None:
    assert len(_stored_with([_entry()] * 40).client_requests) == CLIENT_REQUESTS_MAX == 30

    long = _stored_with([_entry(words="a" * 5_000, covered_by=["b" * 5_000] * 40)]).client_requests[0]
    assert len(long.words) == 200
    assert [len(text) for text in long.covered_by] == [200] * 10

    kept = _stored_with([
        _entry(intent="forse"), _entry(words="  "), _entry(words=None), "x", None,
        _entry(element="caminetto"), _entry(element=["scarichi"], covered_by="BAG-001"),
        _entry(covered_by=[7, " ", "BAG-001"]),
    ]).client_requests
    assert [(r.element, r.covered_by) for r in kept] == [("altro", []), ("altro", []), ("scarichi", ["BAG-001"])]


@pytest.mark.parametrize("register", ["x", None, 7, {"intent": "do"}])
def test_an_unreadable_register_counts_as_empty(register: object) -> None:
    assert _stored_with(register).client_requests == []


def test_the_words_are_one_clean_line() -> None:
    words = _stored_with([_entry(words="non spostare\n  gli scarichi ###")]).client_requests[0].words
    assert "\n" not in words
    assert "###" not in words
    assert words.startswith("non spostare gli scarichi")


def test_a_field_of_a_newer_backend_is_ignored() -> None:
    request = _stored_with([_entry(outcome="covered")]).client_requests[0]
    assert request == ClientRequest(intent="do_not_touch", element="scarichi", words="non spostare gli scarichi")


def _request(
    intent: RequestIntent, element: RequestElement = "altro", words: str = "", covered_by: tuple[str, ...] = ()
) -> ClientRequest:
    return ClientRequest(intent=intent, element=element, words=words or f"{intent} {element}", covered_by=list(covered_by))


DRAINS = _request("do_not_touch", "scarichi")


def test_a_stored_constraint_survives_a_new_analysis() -> None:
    assert merge_requests([DRAINS], []) == [DRAINS]
    paint = _request("do", "pareti")
    assert merge_requests([DRAINS], [paint]) == [DRAINS, paint]


def test_the_works_are_those_of_the_new_analysis() -> None:
    assert merge_requests([_request("do", "porte")], [_request("do", "infissi")]) == [_request("do", "infissi")]
    assert merge_requests([_request("do", "porte")], []) == []


def test_the_latest_word_on_an_element_wins() -> None:
    keep, replace = _request("keep", "pavimento"), _request("do", "pavimento")
    assert merge_requests([keep], [replace]) == [replace]
    assert merge_requests([replace], [keep]) == [keep]
    assert merge_requests([keep, DRAINS], [replace]) == [DRAINS, replace]


@pytest.mark.parametrize("element, one, other", [
    ("porte", "non toccare la porta d'ingresso", "la porta del bagno resta"),
    ("infissi", "non toccare la finestra grande", "la finestra piccola resta"),
])
def test_two_limits_on_one_element_both_stay(element: RequestElement, one: str, other: str) -> None:
    """A room may have two doors or two windows: a limit names the element, not which one."""
    first, second = _request("do_not_touch", element, one), _request("keep", element, other)
    assert merge_requests([first], [second]) == [second, first]
    # The same words are the same limit: the latest intent wins.
    again = _request("keep", element, one.upper())
    assert merge_requests([first, second], [again]) == [again, second]


def test_a_repeated_do_does_not_cancel_its_constraint() -> None:
    # "Dipingi le pareti, ma non quella in pietra": a later analysis lists the work alone.
    paint, stone = _request("do", "pareti"), _request("do_not_touch", "pareti", "non quella in pietra")
    first = merge_requests([], [paint, stone])
    assert merge_requests(first, [paint]) == first


def test_a_work_skipped_by_one_analysis_does_not_cancel_its_constraint() -> None:
    paint, stone = _request("do", "pareti"), _request("do_not_touch", "pareti", "non quella in pietra")
    doors = _request("do", "porte")
    register = merge_requests([stone, paint], [doors])  # this analysis forgets the painting
    assert register == [stone, doors, paint]
    assert merge_requests(register, [paint]) == [stone, paint]  # the next one repeats it: no news
    # The limit repeated without its work, in other words: the work is known all the same.
    again = _request("do_not_touch", "pareti", "la parete in pietra no")
    assert merge_requests([stone, paint], [again]) == [again, stone, paint]


def test_different_intents_of_one_analysis_all_stay() -> None:
    paint, stone = _request("do", "pareti"), _request("do_not_touch", "pareti", "non quella in pietra")
    assert merge_requests([], [paint, stone]) == [stone, paint]
    assert merge_requests([_request("keep", "pareti")], [paint, stone]) == [stone, paint]


def test_other_requests_stay_apart() -> None:
    fireplace = _request("keep", words="tenere il camino")
    beams = _request("keep", words="tenere le travi")
    assert merge_requests([fireplace], [beams]) == [beams, fireplace]
    same = _request("keep", words="Tenere il  CAMINO")
    assert merge_requests([fireplace], [same]) == [same]
    assert merge_requests([], [fireplace, same]) == [fireplace]


def test_past_thirty_the_works_go_first(caplog: pytest.LogCaptureFixture) -> None:
    fresh = [_request("do", words=f"lavoro {n}") for n in range(20)] + [_request("keep", words=f"nuovo {n}") for n in range(10)]
    stored = [_request("keep", words=f"vecchio {n}") for n in range(15)]
    with caplog.at_level(logging.INFO):
        merged = merge_requests(stored, fresh)
    assert merged == [*fresh[20:], *stored, *fresh[:5]]
    assert len(merged) == CLIENT_REQUESTS_MAX
    # The log counts what was cut, without the client's words.
    [record] = [r for r in caplog.records if r.name == "src.services.client_requests"]
    assert vars(record)["cut"] == 15
    assert not any(word in str(vars(record)) for word in ("lavoro", "nuovo", "vecchio"))


def _spec(*requests: ClientRequest, **fields: object) -> RoomInterventionSpec:
    return RoomInterventionSpec.model_validate({**_BARE_SPEC, "client_requests": list(requests), **fields})


def test_constraints_alone_leave_the_works_of_the_register() -> None:
    paint, floor = _request("do", "pareti"), _request("do", "pavimento")
    old, new = _request("keep", "porte"), _request("only_part", "porte", "solo la porta del bagno")
    stored = _spec(DRAINS, old, paint, unmapped_work_requests=["Vespaio"])
    changed = with_constraints(stored, [floor, new])  # the works of this analysis are not saved: nor is `floor`
    assert changed.client_requests == [new, DRAINS, old, paint]
    assert changed.model_copy(update={"client_requests": stored.client_requests}) == stored


def test_a_card_recalculation_keeps_the_requests() -> None:
    works = {
        "packages": [StoredPackage(assembly_id="ASM-PAVIMENTO")],
        "measures": [
            StoredMeasure(name="mq", value=6, source="declared"),
            StoredMeasure(name="mq_pareti", value=20, source="declared"),
        ],
    }
    update = ConfirmationUpdate(measures=[MeasureConfirmation(name="mq", value=8)])
    with_requests, without = confirm(_spec(DRAINS, **works), update), confirm(_spec(**works), update)
    assert with_requests.client_requests == [DRAINS]

    library = load_library()
    assert library is not None
    lines = expand_stored_spec(without, library, price_book_units())
    assert lines.lines, "the package gives lines, or the comparison proves nothing"
    assert expand_stored_spec(with_requests, library, price_book_units()) == lines


class _Store:
    """A spec store whose transaction finds `current` (None: the room was cleared)."""

    def __init__(self, current: RoomInterventionSpec | None) -> None:
        self.current = current

    async def update(
        self, _project_id: str, _key: str, change: Callable[[RoomInterventionSpec | None], RoomInterventionSpec]
    ) -> RoomInterventionSpec:
        self.current = change(self.current)
        return self.current


_NO_WORKS = InsightAnalysis(summary="")


async def test_a_constraint_written_meanwhile_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    paint = _request("do", "pareti")
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: _Store(_spec(DRAINS)))
    written = await quote_tools._save_spec("p1", "r1", _spec(paint), _spec(), _NO_WORKS, load_library())
    assert written is not None and written.client_requests == [DRAINS, paint]


async def test_a_cleared_room_starts_without_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cleared while the analysis was running: what was read before does not come back."""
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: _Store(None))
    confirmed = StoredMeasure(name="mq", value=8, source="confirmed")
    written = await quote_tools._save_spec(
        "p1", "r1", _spec(), _spec(DRAINS, measures=[confirmed]), _NO_WORKS, load_library()
    )
    assert written is not None and written.client_requests == []
    assert written.measures == [confirmed]  # as before: only the requests are left out


async def test_a_room_the_client_takes_out_leaves_no_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store(_spec(DRAINS))
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: store)
    leaving = SimpleNamespace(
        unit=SimpleNamespace(spec_key="r1", section_id="r1"), before=_spec(DRAINS),
        analysed=SimpleNamespace(fresh=_spec(_request("keep", "porte")), validated=_NO_WORKS, library=load_library()),
    )
    await quote_tools._empty_the_card([leaving], "p1", {"r1"})
    assert store.current is not None and store.current.client_requests == []


def test_requests_are_not_works() -> None:
    works = _spec(unmapped_work_requests=["Vespaio"])
    for empty in (_spec(), _spec(DRAINS, _request("do", "pareti"))):
        assert quote_tools._loses_the_works(empty, works)
        assert not quote_tools._loses_the_works(empty, empty)
        assert not quote_tools._loses_the_works(works, empty)
        unit = SimpleNamespace(spec=empty, expansion=SimpleNamespace(lines=[], manual_work=[]))
        assert _has_no_works(unit)


def test_a_proposal_and_a_revision_keep_the_requests() -> None:
    specs = [RevisionRoomSpec(room_id="r1", spec=_spec(DRAINS))]
    revision = build_revision(1, [], QuoteFinancials(), None, "ai", None, T0, specs=specs)
    assert QuoteRevision.model_validate(revision).specs == specs

    proposal = QuoteProposal(based_on_version=1, created_at=T0, financials=QuoteFinancials(), specs=specs)
    assert QuoteProposal.model_validate(proposal_payload(proposal)).specs == specs


@pytest.mark.usefixtures("price_book_with_old_codes")
def test_every_constraint_code_is_in_the_price_book() -> None:
    library, units = load_library(), price_book_units()
    assert library is not None
    assert set(ELEMENT_CODES) == set(get_args(RequestElement))
    for element, codes in ELEMENT_CODES.items():
        assert codes.anywhere | codes.single | codes.limits_only <= set(units), element
        assert not codes.limits_only & (codes.anywhere | codes.single), element
        assert codes.packages <= {assembly.id for assembly in library.assemblies}, element
        assert not codes.anywhere & codes.single, element
        for package, sku in codes.package_lines:
            assert package in referenced_skus(library)[sku][1], (element, sku)
        # Only "altro" has no line the code can look for.
        assert bool(codes.anywhere or codes.single or codes.packages) == (element != "altro")


MEASURES = {name: Decimal(value) for name, value in {
    "mq": 6, "mq_pareti": 30, "mq_parete": 8, "ml_pensili": 3, "n_finestre": 1, "n_porte": 2, "n_radiatori": 1,
}.items()}


def _library() -> AssemblyLibrary:
    library = load_library()
    assert library is not None
    return library


def _works(
    *packages: str, items: Mapping[str, float] | None = None, choices: Mapping[str, ElementAction] | None = None,
    by_hand: tuple[str, ...] = (), asked: tuple[ClientRequest, ...] = (),
) -> InsightAnalysis:
    return InsightAnalysis(
        summary="",
        packages=[PackageChoice(assembly_id=package) for package in packages],
        suggestions=[SKUItemSuggestion(sku=s, qty=q, ai_reasoning="", phase="Lavori") for s, q in (items or {}).items()],
        element_choices=[ElementChoice(element=e, action=a) for e, a in (choices or {}).items()],
        unmapped_work_requests=list(by_hand), client_requests=list(asked),
    )


def _warned(
    analysis: InsightAnalysis, *requests: ClientRequest, measures: dict[str, Decimal] = MEASURES
) -> list[ExpansionWarning]:
    """What the check of the draft tells the technician, with the real library and price book."""
    library, units = _library(), price_book_units()
    return request_warnings(requests, expand(analysis, library, units, measures), analysis, library, units)


BATHROOM = "ASM-BAGNO-FULL"
WALLS = "ASM-PARETI-BIANCHE"


def test_a_package_line_against_a_constraint_only_warns() -> None:
    floor = _request("keep", "pavimento", "il pavimento resta")
    [warning] = _warned(_works(BATHROOM), floor, measures={**MEASURES, "mq": Decimal("6.3")})
    assert warning.kind == "constraint_violated"
    assert "DEM-002" in warning.skus
    assert warning.message.startswith("Il cliente chiede di tenere: pavimento («il pavimento resta»), ma la bozza ha DEM-002 (6,3 mq)")
    assert "PAV-001 (6,3 mq)" in warning.message
    assert warning.message.endswith(": verificare.")
    [untouched] = _warned(_works(BATHROOM), _request("do_not_touch", "pavimento", "il pavimento no"))
    assert untouched.message.startswith("Il cliente chiede di non toccare: pavimento («il pavimento no»)")


def test_drains_left_alone_do_not_warn_on_a_whole_bathroom() -> None:
    # The bathroom's new water points are no moved drain; asked for alone, they are.
    assert _warned(_works(BATHROOM), DRAINS) == []
    [warning] = _warned(_works(items={"IMP-ID-001": 1}), DRAINS)
    assert warning.skus == ("IMP-ID-001",)


def test_a_moved_drain_against_the_limit_warns() -> None:
    [warning] = _warned(_works(BATHROOM, items={"IMP-ID-003": 1}), DRAINS)
    assert (warning.kind, warning.skus) == ("constraint_violated", ("IMP-ID-003",))
    assert "IMP-ID-003 (1 cad)" in warning.message


def test_a_wall_limit_ignores_ceiling_windows_and_doors() -> None:
    walls = _request("do_not_touch", "pareti")
    assert _warned(_works("ASM-SOFFITTO", "ASM-INFISSI", "ASM-PORTE-INTERNE"), walls) == []


def test_the_induction_socket_warns_on_the_electrical_system() -> None:
    wiring = _request("do_not_touch", "impianto_elettrico")
    [warning] = _warned(_works(items={"CUC-EL-001": 1}), wiring)
    assert (warning.kind, warning.skus) == ("constraint_violated", ("CUC-EL-001",))


def test_the_inner_insulation_warns_on_the_walls() -> None:
    [warning] = _warned(_works(items={"ISO-TERM-002": 12}), _request("do_not_touch", "pareti"))
    assert (warning.kind, warning.skus) == ("constraint_violated", ("ISO-TERM-002",))


def test_the_kitchen_smoothing_warns_on_the_walls() -> None:
    [warning] = _warned(_works("ASM-CUCINA-FULL"), _request("do_not_touch", "pareti"))
    assert (warning.kind, warning.skus) == ("constraint_violated", ("MUR-005",))


def test_the_ceiling_smoothing_never_warns_on_the_walls() -> None:
    # The same line (MUR-005) is in the ceiling package.
    assert _warned(_works("ASM-SOFFITTO"), _request("do_not_touch", "pareti")) == []


@pytest.mark.parametrize(("element", "analysis"), [
    ("pareti", _works("ASM-CUCINA-FULL")),
    ("pareti", _works(items={"ISO-TERM-002": 12})),
    ("impianto_elettrico", _works(items={"CUC-EL-001": 1})),
])
def test_a_line_that_only_warns_is_not_the_work_the_client_asked(
    element: RequestElement, analysis: InsightAnalysis
) -> None:
    # A smoothing is no painting, a hob socket no new wiring: the request is still to be placed.
    [warning] = _warned(analysis, _request("do", element))
    assert warning.kind == "request_unplaced"


def test_only_one_wall_warns_with_the_quantity() -> None:
    wall = _request("only_part", "pareti", "solo la parete del divano")
    [warning] = _warned(_works(WALLS), wall)
    assert warning.kind == "constraint_violated"
    assert warning.message.startswith("Il cliente chiede solo una parte («solo la parete del divano»): controlla ")
    assert "PIT-001 (30 mq)" in warning.message
    assert set(warning.skus) == {"MUR-005", "PIT-001"}


def test_two_limits_on_one_element_warn_once_each() -> None:
    entrance = _request("keep", "porte", "la porta d'ingresso resta")
    kitchen = _request("do_not_touch", "porte", "non toccare quella della cucina")
    warnings = _warned(_works("ASM-PORTE-INTERNE"), entrance, kitchen)
    assert [w.kind for w in warnings] == ["constraint_violated"] * 2
    assert "d'ingresso" in warnings[0].message and "della cucina" in warnings[1].message


@pytest.mark.parametrize("action", ["keep", "reuse"])
def test_an_element_chosen_on_the_card_does_not_warn_twice(action: ElementAction) -> None:
    fixtures = _request("keep", "sanitari", "i sanitari li teniamo")
    assert _warned(_works(BATHROOM, choices={"sanitari": action}), fixtures) == []
    # Replacing them is what the limit rules out, not a way of keeping it.
    assert len(_warned(_works(BATHROOM, choices={"sanitari": "replace"}), fixtures)) == 1
    # The choice is about the package's lines: a single one beside them is another work.
    [warning] = _warned(_works(BATHROOM, items={"BAG-SAN-002": 1}, choices={"sanitari": action}), fixtures)
    assert "(BAG-SAN-002)" in warning.message and "da quotare a mano" in warning.message


@pytest.mark.parametrize("covered_by", [
    "BAG-RIV-001",  # a line of the draft
    "ASM-BAGNO-FULL",
    "ristrutturazione bagno  COMPLETA",  # the package by its name
    "Gres alle pareti (BAG-RIV-001)",
    "Nicchia nella doccia (da valutare)",  # a work quoted by hand
    "nicchia",
    "Nicchia nella doccia, su misura",
    "TERM-PAV-001",  # out of the draft, but a warning already names it
])
def test_covered_by_reads_a_code_a_package_or_a_text(covered_by: str) -> None:
    works = _works(BATHROOM, items={"TERM-PAV-001": 20_000}, by_hand=("Nicchia nella doccia",))
    assert _warned(works, _request("do", words="una richiesta", covered_by=(covered_by,))) == []


def test_an_unknown_covered_by_falls_back_to_the_element() -> None:
    floor = _request("do", "pavimento", "rifare il pavimento", covered_by=("PAV-999", "ASM-SCONOSCIUTO"))
    assert _warned(_works(BATHROOM), floor) == []
    assert _warned(_works(BATHROOM), _request("do", "pavimento")) == []
    [warning] = _warned(_works(WALLS), floor)
    assert (warning.kind, warning.skus) == ("request_unplaced", ())
    # A package the library does not have gives no line, chosen or not.
    [unknown] = _warned(_works(WALLS, "ASM-SCONOSCIUTO"), floor)
    assert unknown.kind == "request_unplaced"


def test_unplaced_requests_share_one_warning() -> None:
    analysis = _works(BATHROOM, by_hand=("Vespaio",))
    asked = [_request("do", words=f"richiesta {n}") for n in range(7)]
    [warning] = _warned(analysis, *asked[:2])
    assert warning.kind == "request_unplaced"
    assert warning.message == (
        "Richieste del cliente non trovate nella bozza, verificare: «richiesta 0», «richiesta 1»."
    )
    [many] = _warned(analysis, *asked)
    assert many.message.endswith("«richiesta 4» e altre 2.")


def test_a_limit_the_check_cannot_read_is_told_apart() -> None:
    mirror = _request("keep", words="lo specchio antico resta")
    [warning] = _warned(_works(BATHROOM), mirror)
    assert warning.kind == "request_unplaced"
    assert warning.message == "Limiti del cliente che il controllo non copre, verificare: «lo specchio antico resta»."


def test_a_room_without_works_is_not_checked() -> None:
    assert _warned(_works(), _request("do", "pavimento"), _request("keep", words="lo specchio resta")) == []


@pytest.mark.parametrize(("element", "sku"), [
    ("sanitari", "DEM-009"), ("sanitari", "BAG-POSA-001"),
    ("box_doccia", "BAG-PIATTO-001"), ("box_doccia", "BAG-POSA-001"), ("rubinetteria", "BAG-POSA-001"),
    ("scarichi", "BAG-PIATTO-001"), ("scarichi", "CUC-ID-001"), ("punti_acqua", "CUC-ID-001"),
    ("pavimento", "PAV-006"), ("rivestimento_pareti", "CUC-RIV-001"), ("pareti", "MUR-008"),
    ("tramezzi", "MUR-006"), ("tramezzi", "MUR-007"), ("infissi", "INF-CTR-001"),
    ("porte", "INF-POR-004"), ("porte", "INF-SOG-001"),
    ("riscaldamento", "TERM-RAD-002"), ("riscaldamento", "TERM-CAL-002"), ("riscaldamento", "TERM-CAL-003"),
])
def test_a_limit_on_the_fixtures_sees_the_new_codes(element: RequestElement, sku: str) -> None:
    [warning] = _warned(_works(items={sku: 1}), _request("keep", element))
    assert (warning.kind, warning.skus) == ("constraint_violated", (sku,))


def test_a_limit_on_the_windows_sees_the_french_window_line() -> None:
    [warning] = _warned(_works(items={"INF-PFI-001": 1}), _request("keep", "infissi"))
    assert warning.kind == "constraint_violated" and "INF-PFI-001" in warning.skus


def test_a_limit_sees_a_code_quoted_by_hand() -> None:
    [warning] = _warned(_works(items={"INF-POR-002": 1}), _request("keep", "porte"))
    assert warning.kind == "constraint_violated"
    assert "(INF-POR-002)" in warning.message and "da quotare a mano" in warning.message


def test_every_request_has_an_outcome() -> None:
    """Nothing the client asked is lost in silence, but a limit the draft respects."""
    everything = _works(items={sku: 1 for codes in ELEMENT_CODES.values() for sku in codes.anywhere | codes.single})
    for element in get_args(RequestElement):
        limits = [_request(intent, element) for intent in get_args(RequestIntent) if intent != "do"]
        expected = "request_unplaced" if element == "altro" else "constraint_violated"
        assert {w.kind for limit in limits for w in _warned(everything, limit)} == {expected}
        assert all(_warned(everything, limit) for limit in limits)
        assert bool(_warned(everything, _request("do", element))) == (element == "altro")
        # A draft with nothing on the element: a work or a part of it is missing, a limit is respected.
        other = _works(items={"CLIM-001": 1})
        assert [w.kind for w in _warned(other, _request("do", element))] == ["request_unplaced"]
        assert [w.kind for w in _warned(other, _request("only_part", element))] == ["request_unplaced"]
        for intent in ("keep", "do_not_touch"):
            assert bool(_warned(other, _request(intent, element))) == (element == "altro")


@pytest.mark.parametrize("stored, fresh", [
    ([DRAINS, _request("keep", "pareti")], [_request("do", "pareti"), _request("do", "porte")]),
    ([_request("do", "pareti"), _request("keep", "pareti")], [_request("do", "pareti"), _request("keep", "porte")]),
    ([_request("keep", "pavimento")], [_request("do", "pavimento"), _request("keep", "pavimento", "solo la soglia")]),
])
def test_merging_the_register_twice_changes_nothing(stored: list[ClientRequest], fresh: list[ClientRequest]) -> None:
    """The lines are computed again after the spec is stored: with the same register."""
    once = merge_requests(stored, fresh)
    assert merge_requests(once, fresh) == once


FLOOR_STAYS = _request("keep", "pavimento", "il pavimento resta")


@pytest.mark.parametrize("package", [BATHROOM, WALLS, "ASM-CUCINA-FULL"])
def test_without_limits_lines_and_amounts_are_the_same(package: str) -> None:
    analysis, library, units = _works(package), _library(), price_book_units()
    today = expand(analysis, library, units, MEASURES)
    assert today.lines
    assert expand_checked(analysis, library, units, MEASURES, []) == today
    checked = expand_checked(analysis, library, units, MEASURES, [DRAINS, FLOOR_STAYS, _request("do", words="altro")])
    assert (checked.lines, checked.manual_work) == (today.lines, today.manual_work)
    assert checked.warnings[:len(today.warnings)] == today.warnings
    assert len(checked.warnings) > len(today.warnings)


def test_a_failing_check_never_fails_the_quote(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_args: object) -> list[ExpansionWarning]:
        raise ValueError(FLOOR_STAYS.words)

    monkeypatch.setattr(quote_build, "request_warnings", broken)
    analysis, library, units = _works(BATHROOM), _library(), price_book_units()
    with caplog.at_level(logging.INFO):
        checked = expand_checked(analysis, library, units, MEASURES, [FLOOR_STAYS])
    today = expand(analysis, library, units, MEASURES)
    assert checked.lines == today.lines
    assert checked.warnings == [*today.warnings, ExpansionWarning(
        "admin_check", "Controllo delle richieste del cliente non riuscito: verificare in chat.",
    )]
    [record] = [r for r in caplog.records if r.name == "src.services.quote_build"]
    assert vars(record)["error_type"] == "ValueError"
    assert FLOOR_STAYS.words not in str(vars(record))


def test_a_part_quoted_by_hand_is_not_called_missing() -> None:
    paper = _request("only_part", "pareti", "carta da parati solo dietro il divano", covered_by=("Carta da parati",))
    [warning] = _warned(_works(by_hand=("Carta da parati (da valutare)",)), paper)
    assert warning == ExpansionWarning(
        "constraint_violated",
        "Il cliente chiede solo una parte («carta da parati solo dietro il divano»): controlla le quantità.",
    )


def test_a_package_work_quoted_by_hand_goes_against_a_limit_too() -> None:
    taps = _request("keep", "rubinetteria", "i rubinetti li teniamo")
    [warning] = _warned(_works("ASM-BAGNO-LIGHT"), taps)
    assert warning.kind == "constraint_violated"
    assert "ma la bozza ha «Posa della rubinetteria» da quotare a mano: verificare." in warning.message
    assert _warned(_works("ASM-BAGNO-LIGHT", choices={"rubinetteria": "keep"}), taps) == []


def test_what_is_not_to_be_touched_is_not_taken_off_and_put_back() -> None:
    fixtures = _request("do_not_touch", "sanitari", "i sanitari non si toccano")
    [warning] = _warned(_works(BATHROOM, choices={"sanitari": "reuse"}), fixtures)
    assert warning.skus == ("DEM-009",)
    assert _warned(_works(BATHROOM, choices={"sanitari": "keep"}), fixtures) == []


@pytest.mark.parametrize("element, work", [
    ("rubinetteria", "Rimontaggio della rubinetteria esistente"),
    ("box_doccia", "Smontaggio e rimontaggio del box doccia esistente"),
])
def test_a_refit_quoted_only_by_hand_touches_the_element_too(element: RequestElement, work: str) -> None:
    refit = _works(BATHROOM, choices={element: "reuse"})
    [warning] = _warned(refit, _request("do_not_touch", element))
    assert f"«{work}» da quotare a mano" in warning.message
    assert _warned(refit, _request("keep", element)) == []


def _replace_on_card(spec: RoomInterventionSpec, element: str = "sanitari") -> RoomInterventionSpec:
    return confirm(spec, ConfirmationUpdate(element_choices=[ChoiceConfirmation(element=element, action="replace")]))


def test_replacing_an_element_on_the_card_lifts_its_older_limits() -> None:
    keep, part = _request("keep", "sanitari"), _request("only_part", "sanitari")
    floor = _request("do_not_touch", "pavimento")
    confirmed = _replace_on_card(_spec(keep, part, floor, _request("do_not_touch", "sanitari")))
    # The other limits hold, and so does a part: "sostituisci" does not say how much.
    assert confirmed.client_requests == [part, floor]


def test_a_limit_said_after_the_card_choice_still_warns() -> None:
    keep = _request("keep", "sanitari", "no, i sanitari li teniamo")
    replaced = _replace_on_card(_spec(
        packages=[StoredPackage(assembly_id=BATHROOM)],
        measures=[StoredMeasure(name=n, value=float(v), source="declared") for n, v in MEASURES.items()],
    ))
    later = with_constraints(replaced, [keep])
    for spec in (later, _replace_on_card(later)):  # the same choice sent again is no new answer
        [warning] = [
            w for w in expand_stored_spec(spec, _library(), price_book_units()).warnings if w.kind == "constraint_violated"
        ]
        assert keep.words in warning.message


# ── The one line the check takes out (S4.3, second part) ──────────────────────

MOVED_DRAIN = "IMP-ID-003"
DRAINS_STAY = _request("keep", "scarichi", "gli scarichi restano dove sono")


@pytest.mark.parametrize("limit", [DRAINS, DRAINS_STAY], ids=lambda r: r.intent)
def test_a_moved_drain_is_taken_out_when_the_client_forbids_it(limit: ClientRequest) -> None:
    library, units = _library(), price_book_units()
    works = _works(BATHROOM, items={MOVED_DRAIN: 1, "CLIM-001": 1})
    without = expand(_works(BATHROOM, items={"CLIM-001": 1}), library, units, MEASURES)
    checked = expand_checked(works, library, units, MEASURES, [limit], quoted_skus=frozenset())
    assert (checked.lines, checked.manual_work) == (without.lines, without.manual_work)
    assert checked.warnings == [*without.warnings, ExpansionWarning(
        "constraint_applied",
        f"Il cliente chiede di non spostare gli scarichi («{limit.words}»): tolta IMP-ID-003 (1 cad). "
        "Se serve, aggiungila a mano.",
        (MOVED_DRAIN,),
    )]


def test_two_limits_on_the_drains_take_the_line_out_once() -> None:
    works = _works(items={MOVED_DRAIN: 2})
    allowed, [warning] = without_forbidden(works, [DRAINS, DRAINS_STAY], frozenset(), price_book_units())
    assert allowed.suggestions == []
    assert works.suggestions  # the analysis the spec is built from keeps it
    assert f"(«{DRAINS.words}», «{DRAINS_STAY.words}»): tolta IMP-ID-003 (2 cad)" in warning.message


@pytest.mark.parametrize("requests", [
    [], [_request("only_part", "scarichi")], [_request("keep", "sanitari")], [_request("do", "scarichi")],
], ids=["none", "only_part", "another_element", "do"])
def test_without_a_limit_on_the_drains_nothing_is_taken_out(requests: list[ClientRequest]) -> None:
    works = _works(BATHROOM, items={MOVED_DRAIN: 1})
    assert without_forbidden(works, requests, frozenset(), price_book_units()) == (works, [])


def test_only_the_moved_drain_is_ever_taken_out() -> None:
    works = _works(BATHROOM, items={"IMP-ID-001": 1, "IMP-ID-002": 1})
    assert without_forbidden(works, [DRAINS], frozenset(), price_book_units()) == (works, [])


def test_the_removable_code_is_in_no_package() -> None:
    assert MOVED_DRAIN not in {
        item.sku for assembly in _library().assemblies for phase in assembly.phases for item in phase.skus
    }
    assert MOVED_DRAIN in ELEMENT_CODES["scarichi"].anywhere


# ── What keeps it in ──────────────────────────────────────────────────────────


def _quote_line(sku: str, room_id: str | None = "r1", *, manual_override: bool = False) -> QuoteItem:
    return QuoteItem(
        sku=sku, description=sku, unit="cad", qty=1, unit_price=100, total=100, room_id=room_id,
        manual_override=manual_override,
    )


def _current(*items: QuoteItem) -> CurrentQuote:
    return CurrentQuote(items=list(items), rooms=[], manual_work=[])


_NEW_DRAIN = SKUItemSuggestion(sku=MOVED_DRAIN, qty=1, ai_reasoning="", phase="Lavori")
_KEPT_DRAIN = KeptItem(sku=MOVED_DRAIN, qty=1, ai_reasoning="", phase="Lavori")


@pytest.mark.parametrize("item, edited", [
    (_KEPT_DRAIN, False), (_NEW_DRAIN, False), (_NEW_DRAIN, True),
], ids=["kept", "repeated_by_the_model", "edited_by_the_team"])
def test_a_quoted_or_edited_line_is_never_taken_out(item: SKUItemSuggestion, edited: bool) -> None:
    quoted = section_skus(_current(_quote_line(MOVED_DRAIN, manual_override=edited)), "r1", has_quote=True)
    works = _works().model_copy(update={"suggestions": [item]})
    checked = expand_checked(works, _library(), price_book_units(), MEASURES, [DRAINS], quoted_skus=quoted)
    assert [line.sku for line in checked.lines] == [MOVED_DRAIN]
    assert [w.kind for w in checked.warnings] == ["constraint_violated"]


@pytest.mark.parametrize("do", [
    _request("do", "scarichi", "spostate pure lo scarico"),
    _request("do", "sanitari", "il wc sull'altra parete", covered_by=("Spostamento scarico (imp-id-003)",)),
    _request("only_part", "scarichi", "spostate solo lo scarico del lavandino"),
], ids=["on_the_drains", "naming_the_code", "only_one_drain"])
def test_a_do_on_the_drains_or_naming_the_code_blocks_the_removal(do: ClientRequest) -> None:
    works = _works(items={MOVED_DRAIN: 1})
    checked = expand_checked(works, _library(), price_book_units(), MEASURES, [DRAINS, do], quoted_skus=frozenset())
    assert [line.sku for line in checked.lines] == [MOVED_DRAIN]
    assert "constraint_violated" in {w.kind for w in checked.warnings}


def test_an_unreadable_quote_takes_nothing_out() -> None:
    unknown = section_skus(None, "r1", has_quote=True)
    assert unknown is None
    works = _works(items={MOVED_DRAIN: 1})
    for checked in (
        expand_checked(works, _library(), price_book_units(), MEASURES, [DRAINS], quoted_skus=unknown),
        expand_checked(works, _library(), price_book_units(), MEASURES, [DRAINS]),  # a caller that does not say
    ):
        assert [line.sku for line in checked.lines] == [MOVED_DRAIN]
        assert [w.kind for w in checked.warnings] == ["constraint_violated"]


def test_the_quoted_codes_are_those_of_the_section() -> None:
    current = _current(_quote_line("A-1"), _quote_line("B-1", "r2"), _quote_line("C-1", None))
    assert section_skus(current, "r1", has_quote=True) == {"A-1"}
    assert section_skus(current, None, has_quote=True) == {"C-1"}  # a chat without rooms
    assert section_skus(current, "r3", has_quote=True) == frozenset()
    assert section_skus(None, "r1", has_quote=False) == frozenset()


def test_a_failing_removal_never_fails_the_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> object:
        raise ValueError(DRAINS.words)

    monkeypatch.setattr(quote_build, "without_forbidden", broken)
    checked = expand_checked(
        _works(items={MOVED_DRAIN: 1}), _library(), price_book_units(), MEASURES, [DRAINS], quoted_skus=frozenset(),
    )
    assert [line.sku for line in checked.lines] == [MOVED_DRAIN]
    assert [w.kind for w in checked.warnings] == ["admin_check", "constraint_violated"]
    assert DRAINS.words not in checked.warnings[0].message


def test_the_drain_comes_back_when_the_client_changes_idea() -> None:
    """Taken out of the lines, not of the spec: a later "do" brings it back."""
    def lines(spec: RoomInterventionSpec) -> list[str]:
        expansion = expand_stored_spec(spec, _library(), price_book_units(), quoted_skus=frozenset())
        return [line.sku for line in expansion.lines]

    limited = _spec(DRAINS, extra_items=[StoredExtraItem(sku=MOVED_DRAIN, qty=1)])
    assert lines(limited) == []
    changed = merge_requests(limited.client_requests, [_request("do", "scarichi", "spostateli pure")])
    assert lines(limited.model_copy(update={"client_requests": changed})) == [MOVED_DRAIN]


def test_a_code_quoted_by_hand_goes_against_a_limit_too() -> None:
    library = AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "assemblies": [],
        "dependency_rules": [{"rule": "mano", "triggers_sku": ["INF-POR-002"], "by_hand": True}],
    })
    units = {"INF-POR-002": "cad"}
    analysis = InsightAnalysis(
        summary="s", suggestions=[SKUItemSuggestion(sku="INF-POR-002", qty=1, ai_reasoning="r", phase="Lavori")],
    )
    limit = _request("do_not_touch", "porte", "non toccate le porte")

    [warning] = request_warnings([limit], expand(analysis, library, units, {}), analysis, library, units)

    assert warning.kind == "constraint_violated"
    assert "(INF-POR-002) (da valutare)» da quotare a mano" in warning.message
