"""A line the technician took out or moved stays out when the chat analyses its room again.

Every room with talk of its own is analysed at each request, not only the one the client asks
about (26 Dec 2026: the bathroom's tiles taken out, a kitchen top asked, the tiles back in the
quote: 526.68 euros). The model cannot tell its own package from a new request of the client:
the technician is told, and decides."""
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.intervention_spec import RoomInterventionSpec, StoredExtraItem, StoredMeasure
from src.schemas.quote import QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.insight_engine import InsightAnalysis
from src.services.intervention_expansion import TAKEN_OUT_AGAIN_KIND
from src.services.quote_build import BuiltDraft, build_draft
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_quote_carry_over_specs import BATH, _edited_quote, _expanded, _moved
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_quoted_works import _analysis
from tests.unit.test_room_quote import ROOMS, _file, _project, _quote, _s

TILES, DRAINS, CONTAINER = "BAG-RIV-001", "IMP-ID-001", "SMAL-001"
KEPT_OUT = "erano state tolte o spostate da SYD Bioedilizia, quindi non le ho reinserite"
WHOLE_BATH = _analysis("ASM-BAGNO-FULL", measures={"mq": 6})
KITCHEN_TOP = _analysis(suggestions=(_s("CUC-TOP-002", 3),))
STORED = BATH.model_copy(update={"generated_at": utc_now() - timedelta(days=2)})


def _bath_draft(spec: RoomInterventionSpec = STORED) -> BuiltDraft:
    return build_draft("p", "u", [_expanded("bagno1", "Bagno", "bagno", spec)], ROOMS, to_quote=True)


def _bath_lines(spec: RoomInterventionSpec = STORED) -> list[QuoteItem]:
    return _bath_draft(spec).quote.items


def _without(sku: str) -> list[QuoteItem]:
    return [i for i in _bath_lines() if i.sku != sku]


@contextmanager
def _asked(
    items: list[QuoteItem], *, bath: InsightAnalysis = WHOLE_BATH, kitchen: InsightAnalysis = KITCHEN_TOP,
    relay: bool = True, had: list[QuoteItem] | None = None, spec: RoomInterventionSpec = STORED,
    cleared_at: datetime | None = None,
) -> Iterator[dict[str, Any]]:
    """The quote has `items` after the technician's edits of `had`; the client, who had asked for
    the whole bathroom, asks for a kitchen top."""
    current = replace(
        _edited_quote(items, _bath_lines() if had is None else had), manual_work=_bath_draft(spec).manual_work
    )
    now = utc_now()
    history = [
        {"id": "m1", "role": "user", "content": "Rifacciamo tutto il bagno", "room_id": "bagno1",
         "timestamp": now - timedelta(days=2) if cleared_at is None else now + timedelta(minutes=2)},
        {"id": "m2", "role": "user", "content": "In cucina voglio il top in quarzo", "room_id": "cucina1", "timestamp": now},
    ]
    staged = AsyncMock(return_value=RELAYED)
    rooms = [r.model_copy(update={"cleared_at": cleared_at}) if r.room_id == "bagno1" else r for r in ROOMS]
    with _project(rooms=rooms, files=[_file("f1", "bagno1"), _file("f2", "cucina1")],
                  analyses={"Bagno": bath, "Cucina": kitchen}, specs={"bagno1": spec}, history=history) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM if relay else None)), \
         patch.object(quote_tools, "stage_proposal", staged):
        yield {**mocks, "staged": staged}


def _outcome(mocks: dict[str, Any], *, relay: bool = True) -> tuple[Any, list[Any]]:
    """The draft, and its checks on the lines the technician took out."""
    if relay:
        built = mocks["staged"].await_args.kwargs["proposal"].built
        quote, warnings = built.quote, built.ai_warnings
    else:
        _db, _pid, quote, request = mocks["saved"].await_args.args
        warnings = request.ai_warnings
    return quote, [w for w in warnings if w.kind == TAKEN_OUT_AGAIN_KIND]


def _places(quote: Any, sku: str) -> list[tuple[str | None, float]]:
    return [(i.room_id, i.qty) for i in quote.items if i.sku == sku]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_a_line_the_team_took_out_stays_out_and_the_team_is_told(relay: bool) -> None:
    with _asked(_without(TILES), relay=relay) as mocks:
        await _quote()
    quote, [check] = _outcome(mocks, relay=relay)

    assert _places(quote, TILES) == [] and _places(quote, "CUC-TOP-002") == [("cucina1", 3)]
    assert quote.financials.subtotal == Decimal("5081.10")
    assert (check.room_id, check.skus) == ("bagno1", [TILES])
    assert "riga tolta o spostata da SYD" in check.message and TILES in check.message


@pytest.mark.parametrize("target", ["cucina1", DEFAULT_ROOM_ID])
async def test_a_line_the_team_moved_is_counted_once(target: str) -> None:
    with _asked([_moved(i, target) if i.sku == DRAINS else i for i in _bath_lines()]) as mocks:
        await _quote()
    quote, checks = _outcome(mocks)

    assert _places(quote, DRAINS) == [(target, 4)]
    assert quote.financials.subtotal == Decimal("6110.10") and len(checks) == 1


async def test_nothing_to_tell_when_the_model_does_not_give_it_again() -> None:
    with _asked(_without(TILES), bath=_analysis()) as mocks:
        await _quote()
    quote, checks = _outcome(mocks)

    assert _places(quote, TILES) == [] and checks == []


async def test_an_untouched_quote_is_the_same() -> None:
    with _asked(_bath_lines()) as mocks:
        await _quote()
    quote, checks = _outcome(mocks)

    assert quote.financials.subtotal == Decimal("6110.10") and checks == []
    assert [i for i in quote.items if i.room_id == "bagno1"] and _places(quote, TILES) == [("bagno1", 20.58)]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize("bath", [WHOLE_BATH, _analysis(suggestions=(_s(TILES, 13.86),))], ids=["package", "line"])
async def test_a_request_for_that_line_alone_reaches_the_team(bath: InsightAnalysis, relay: bool) -> None:
    """Nothing changes in the quote, but "nothing to change" would hide the client's request, and
    "Ho preparato la modifica" would promise a work that is not there."""
    with _asked(_without(TILES), bath=bath, kitchen=_analysis(), relay=relay) as mocks:
        reply = await _quote()
    quote, checks = _outcome(mocks, relay=relay)

    assert KEPT_OUT in reply and "premi «Invia richiesta»" in reply
    assert "Ho preparato" not in reply and "Ho registrato" not in reply
    assert _places(quote, TILES) == [] and len(checks) == 1


async def test_that_line_asked_while_the_team_takes_the_quote() -> None:
    with _asked(_without(TILES), kitchen=_analysis(), relay=False) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 5)
        reply = await _quote()

    assert KEPT_OUT in reply and mocks["staged"].await_count == 1


async def test_a_sent_quote_stays_valid_when_that_line_is_asked() -> None:
    with _asked(_without(TILES), kitchen=_analysis(), relay=False) as mocks:
        mocks["saved"].return_value = DraftSaveResult(
            DraftSaveOutcome.REVISED, "draft", "PRV-2026-0042", 5, sent_before=True)
        reply = await _quote()

    assert KEPT_OUT in reply and "resta valido" in reply


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_a_new_work_is_confirmed_as_before(relay: bool) -> None:
    """The bathroom is analysed at each request: who asks for a kitchen top hears of the top."""
    with _asked(_without(TILES), relay=relay) as mocks:
        reply = await _quote()

    assert KEPT_OUT not in reply and ("Ho preparato la modifica" if relay else "Ho registrato") in reply
    assert len(_outcome(mocks, relay=relay)[1]) == 1


async def test_a_new_measure_is_told_before_that_line() -> None:
    """The lines stay on the confirmed 6 m² and the 8 wait on the card: the client must hear it."""
    confirmed = STORED.model_copy(update={"measures": [StoredMeasure(name="mq", value=6, source="confirmed")]})
    bath = _analysis("ASM-BAGNO-FULL", measures={"mq": 8})
    items = [i for i in _bath_lines(confirmed) if i.sku != TILES]
    with _asked(items, bath=bath, kitchen=_analysis(), relay=False, spec=confirmed):
        reply = await _quote()

    assert reply.startswith(quote_tools.MEASURES_TO_REPORT) and "calcolato su 6" in reply and KEPT_OUT in reply


async def test_works_that_leave_are_not_hidden_by_that_line() -> None:
    """The client keeps the floor: its lines leave the quote, so something did change."""
    bath = _analysis("ASM-BAGNO-FULL", measures={"mq": 6}, choices={"pavimento": "keep"})
    with _asked(_without(TILES), bath=bath, kitchen=_analysis()) as mocks:
        reply = await _quote()
    quote, checks = _outcome(mocks)

    assert len(quote.items) < len(_without(TILES)) and len(checks) == 1
    assert KEPT_OUT not in reply and "Ho preparato la modifica" in reply


def test_that_reply_answers_an_earlier_removal() -> None:
    """New talk in the room's chip, after it, asks for the room again."""
    history = [
        {"role": "user", "content": "Togli il bagno dal preventivo"},
        {"role": "tool", "content": quote_tools._kept_out_reply()},
        {"role": "user", "content": "Vorrei ritinteggiare", "room_id": "bagno1"},
    ]
    assert quote_tools._rooms_taken_out(history, ROOMS) == set()


async def test_an_old_check_of_another_room_does_not_make_a_change() -> None:
    """Only the kitchen is analysed, and the model repeats what its quote has: nothing to send,
    though the bathroom, computed again, still carries its check."""
    line = next(i for i in _bath_lines() if i.sku == TILES)
    kitchen = [line.model_copy(update={"sku": sku, "room_id": "cucina1", "qty": 3}) for sku in ("CUC-TOP-002", "PIT-001")]
    given_again = STORED.model_copy(update={"generated_at": utc_now() + timedelta(minutes=5)})
    with _asked([*_without(TILES), *kitchen], had=[*_bath_lines(), *kitchen], spec=given_again) as mocks, \
         patch.object(quote_tools, "_rooms_to_quote", AsyncMock(return_value=([ROOMS[2]], ROOMS, {}))):
        reply = await _quote()

    assert mocks["analyze"].await_count == 1
    assert "Ho preparato" not in reply and mocks["staged"].await_count == 0


async def test_a_room_left_without_lines_does_not_stop_the_quote() -> None:
    drains = STORED.model_copy(update={"packages": [], "extra_items": [StoredExtraItem(sku=DRAINS, qty=2)]})
    with _asked([], bath=_analysis(suggestions=(_s(DRAINS, 2),)), had=_bath_lines(drains), spec=drains) as mocks:
        await _quote()
    quote, checks = _outcome(mocks)

    assert [i.sku for i in quote.items] == ["CUC-TOP-002"] and len(checks) == 1


@pytest.mark.parametrize(("relay", "cleared", "back"), [
    (False, timedelta(minutes=1), True), (False, timedelta(minutes=-1), False), (True, timedelta(minutes=1), False),
], ids=["cleared-after-the-edit", "edited-after-the-clear", "with-the-team"])
async def test_a_room_cleared_by_the_client_starts_again(relay: bool, cleared: timedelta, back: bool) -> None:
    """The client cleared the bathroom of a quote already sent (no revision tells it), then asked
    for all of it again. While the team has the quote, it keeps what they did (D8)."""
    with _asked(_without(TILES), relay=relay, cleared_at=utc_now() + cleared) as mocks, \
         patch.object(quote_tools, "_stored_specs", AsyncMock(return_value={"bagno1": STORED})):
        await _quote()
    quote, checks = _outcome(mocks, relay=relay)

    assert _places(quote, TILES) == ([("bagno1", 20.58)] if back else [])
    assert len(checks) == (0 if back else 1)


async def test_the_container_the_team_took_out_stays_out() -> None:
    """A line of the whole home follows the rule of the rooms' lines."""
    with _asked(_without(CONTAINER)) as mocks:
        await _quote()
    quote, [check] = _outcome(mocks)

    assert _places(quote, CONTAINER) == [] and check.skus == [CONTAINER]


async def test_a_request_that_leaves_no_line_writes_nothing() -> None:
    """An empty proposal, once applied, would wipe the quote: the client is told who took the work out."""
    drains = STORED.model_copy(update={"packages": [], "extra_items": [StoredExtraItem(sku=DRAINS, qty=2)]})
    with _asked([], bath=_analysis(suggestions=(_s(DRAINS, 2),)), kitchen=_analysis(),
                had=_bath_lines(drains), spec=drains) as mocks:
        reply = await _quote()

    assert "tolto da SYD Bioedilizia" in reply
    assert mocks["staged"].await_count == 0 and mocks["saved"].await_count == 0
