"""S4.2: what the client asked for in a room, or ruled out, stays in the room's spec.

The register only records: works, measures and amounts never depend on it.
"""
import logging
from datetime import UTC, datetime

import pytest
from src.schemas.intervention_spec import (
    CLIENT_REQUESTS_MAX,
    ClientRequest,
    RequestElement,
    RequestIntent,
    RoomInterventionSpec,
)
from src.services.client_requests import merge_requests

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
    part = _request("only_part", "pavimento")
    assert merge_requests([keep, DRAINS], [part]) == [part, DRAINS]


def test_a_repeated_do_does_not_cancel_its_constraint() -> None:
    # "Dipingi le pareti, ma non quella in pietra": a later analysis lists the work alone.
    paint, stone = _request("do", "pareti"), _request("do_not_touch", "pareti", "non quella in pietra")
    first = merge_requests([], [paint, stone])
    assert merge_requests(first, [paint]) == first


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
