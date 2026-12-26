"""S4.2: what the client asked for in a room, or ruled out, stays in the room's spec.

The register only records: works, measures and amounts never depend on it.
"""
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import get_args

import pytest
from src.schemas.admin_quote import QuoteProposal
from src.schemas.confirmation import ConfirmationUpdate, MeasureConfirmation
from src.schemas.intervention_spec import (
    CLIENT_REQUESTS_MAX,
    ClientRequest,
    RequestElement,
    RequestIntent,
    RoomInterventionSpec,
    StoredMeasure,
    StoredPackage,
)
from src.schemas.quote import QuoteFinancials, QuoteRevision, RevisionRoomSpec
from src.services.assembly_library import load_library
from src.services.client_requests import ELEMENT_CODES, merge_requests, with_constraints
from src.services.insight_engine import InsightAnalysis
from src.services.quote_build import _has_no_works, expand_stored_spec, price_book_units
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


def _request(intent: RequestIntent, element: RequestElement = "altro", words: str = "") -> ClientRequest:
    return ClientRequest(intent=intent, element=element, words=words or f"{intent} {element}")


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
    written = await quote_tools._save_spec("p1", "r1", _spec(paint), _spec(), _NO_WORKS)
    assert written is not None and written.client_requests == [DRAINS, paint]


async def test_a_cleared_room_starts_without_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cleared while the analysis was running: what was read before does not come back."""
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: _Store(None))
    confirmed = StoredMeasure(name="mq", value=8, source="confirmed")
    written = await quote_tools._save_spec("p1", "r1", _spec(), _spec(DRAINS, measures=[confirmed]), _NO_WORKS)
    assert written is not None and written.client_requests == []
    assert written.measures == [confirmed]  # as before: only the requests are left out


async def test_a_room_the_client_takes_out_leaves_no_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store(_spec(DRAINS))
    monkeypatch.setattr(quote_tools, "get_spec_store", lambda: store)
    leaving = SimpleNamespace(
        unit=SimpleNamespace(spec_key="r1", section_id="r1"), before=_spec(DRAINS),
        analysed=SimpleNamespace(fresh=_spec(_request("keep", "porte")), validated=_NO_WORKS),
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


def test_every_constraint_code_is_in_the_price_book() -> None:
    library, units = load_library(), price_book_units()
    assert library is not None
    assert set(ELEMENT_CODES) == set(get_args(RequestElement))
    for element, codes in ELEMENT_CODES.items():
        assert codes.anywhere | codes.single <= set(units), element
        assert codes.packages <= {assembly.id for assembly in library.assemblies}, element
        assert not codes.anywhere & codes.single, element
        # Only "altro" has no line the code can look for.
        assert bool(codes.anywhere or codes.single or codes.packages) == (element != "altro")
