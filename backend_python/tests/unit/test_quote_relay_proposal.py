"""The team has the quote: a change asked in the chat is analysed like a first
quote, but becomes an AI revision proposal for the team (relay plan, PR 3).
Nothing is written on the quote, on the room specs or on the card."""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from src.core.money import line_total
from src.schemas.quote import QuoteItem
from src.services.insight_engine import InsightAnalysis, InsightEngineError, SpecMeasure
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import QuoteStatusView
from src.services.quote_followup import ProposalStaged
from src.services.quote_proposal import ProposalDraft
from src.services.quote_step import SEND_BUTTON
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_room_quote import _FLAT_HISTORY, ANALYSES, _bathroom, _project, _quote, _s, _stored

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

WITH_THE_TEAM = QuoteStatusView(
    status="in_review", delivery_status=None, quote_number="PRV-2026-0042", version=3, sent_before=False,
)
RELAYED = ProposalStaged("in_review", "PRV-2026-0042")


@contextmanager
def _relay(relayed=(RELAYED,), **project):
    """A project whose quote the team has; `relayed`, what each relay returns."""
    relay = AsyncMock(side_effect=list(relayed))
    with _project(**project) as mocks, \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM)), \
         patch.object(quote_tools, "stage_proposal", relay):
        yield {**mocks, "relay": relay}


def _proposal(relay: AsyncMock) -> ProposalDraft | None:
    return relay.await_args.kwargs.get("proposal")


async def test_the_change_is_analysed_and_relayed_as_a_proposal():
    with _relay() as mocks:
        reply = await _quote()

    assert mocks["analyze"].await_count == 2  # Bagno, Cucina (works go to rooms, no Generale analysis)
    proposal = _proposal(mocks["relay"])
    assert proposal is not None
    assert {item.room_id for item in proposal.built.quote.items} >= {"bagno1", "cucina1"}
    assert "Bagno" in proposal.summary and "Cucina" in proposal.summary
    assert "Ho preparato la modifica" in reply and "PRV-2026-0042" in reply
    assert "€" not in reply  # the client never sees prices


async def test_the_change_waits_for_the_client_s_button():
    """Decision of 2 Dec 2026: nothing reaches the admin until the client presses the
    card's button; the reply says so, and never that the change was sent."""
    with _relay() as mocks:
        reply = await _quote()

    mocks["relay"].assert_awaited_once()  # staged, not sent
    assert reply == quote_tools._staged_reply("PRV-2026-0042")
    assert f"«{SEND_BUTTON}»" in reply and "inviat" not in reply.lower()


async def test_the_proposal_writes_no_quote_and_no_spec():
    with _relay() as mocks:
        await _quote()

    mocks["saved"].assert_not_awaited()
    mocks["store"].update.assert_not_awaited()


async def test_an_analysis_failure_relays_nothing_and_asks_to_retry():
    """The team hears of a change only with its proposal: a failure tells the client to retry."""
    with _relay(engine=AsyncMock(side_effect=InsightEngineError("boom"))) as mocks:
        reply = await _quote()

    mocks["relay"].assert_not_awaited()
    assert reply == quote_tools.ANALYSIS_FAILED_REPLY
    assert "Riprova" in reply and "non è stato inviato niente" in reply
    mocks["saved"].assert_not_awaited()


_MISSING_TOP = {
    **ANALYSES,
    "Cucina": InsightAnalysis(summary="Cucina", completeness_score=0.4, missing_info=["Quanti metri di top?"],
                              suggestions=[_s("CUC-TOP-002", 1)]),
}


async def test_a_missing_measure_is_asked_and_the_team_hears_only_of_the_proposal():
    """29 Nov, 19:03: the paraschizzi m² was missing and the team got an email
    without a proposal. Now SYD asks, and the proposal follows the client's answer."""
    with _relay(analyses=_MISSING_TOP) as mocks:
        reply = await _quote()

    assert "**Cucina**: Quanti metri di top?" in reply
    mocks["relay"].assert_not_awaited()
    assert "segnalato" not in reply
    assert "Quando mi rispondi preparo la modifica: poi la invii tu" in reply
    assert "Conferma le misure" not in reply  # the card's measures cannot be confirmed while the admin has the quote
    mocks["saved"].assert_not_awaited()
    mocks["store"].update.assert_not_awaited()


async def test_works_outside_the_price_book_reach_the_team_in_the_proposal():
    """SKUs out of the price book: quoted by hand by the technician, inside the one proposal email."""
    unknown = {name: InsightAnalysis(summary=name, completeness_score=0.9, suggestions=[_s("XXX-999", 1)])
               for name in ("Bagno", "Cucina")}
    with _relay(analyses={**ANALYSES, **unknown}) as mocks:
        reply = await _quote()

    proposal = _proposal(mocks["relay"])
    assert proposal is not None
    assert {work.room_id for work in proposal.built.manual_work} == {"bagno1", "cucina1"}
    assert "consulente" not in reply and "Ho preparato la modifica" in reply


async def test_a_status_change_during_the_analysis_drafts_as_usual():
    with _relay(relayed=(None,)) as mocks:
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert mocks["store"].update.await_count >= 2  # the room specs are saved for the card
    assert "Ho registrato la tua richiesta di preventivo" in reply


async def test_a_card_confirmation_during_the_run_still_reaches_the_draft():
    """The client confirms 8 mq on the card while SYD analyses and the team hands
    the quote back meanwhile: the draft uses the 8, not the model's 6."""
    confirmed = _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])
    with _relay(relayed=(None,), analyses={**ANALYSES, "Bagno": _bathroom()},
                specs_at_save={"bagno1": confirmed}) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    bagno = {i.sku: i.qty for i in quote.items if i.room_id == "bagno1"}
    assert bagno["BAG-RIV-001"] == bagno["MUR-004"] == 23.75  # 4 × √8 m of walls, tiles up to 2.10 m


async def test_a_proposal_of_a_chat_without_rooms_keeps_the_team_s_line_when_more_is_asked():
    """The team's 3 sqm stay; the 21 the client's words give reach the team as a check."""
    bathroom = _bathroom(measures=[  # every measure of the walls given: no estimate for the team to check
        SpecMeasure(name=name, value=value, source="declared")
        for name, value in (("mq", 6), ("ml_perimetro", 10), ("h_rivestimento", 2.1))
    ])
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=AsyncMock(return_value=bathroom), specs={}) as mocks:
        await _quote()
        built = _proposal(mocks["relay"]).built.quote
    edited = [
        i.model_copy(update={"qty": 3, "total": line_total(3, i.unit_price), "manual_override": True})
        if i.sku == "BAG-RIV-001" else i for i in built.items
    ]
    current = CurrentQuote(items=edited, rooms=[], manual_work=[], version=3)
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=AsyncMock(return_value=bathroom), specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        reply = await _quote()

    proposal = _proposal(mocks["relay"])
    assert proposal is not None and reply == quote_tools._staged_reply("PRV-2026-0042")
    assert next(i.qty for i in proposal.built.quote.items if i.sku == "BAG-RIV-001") == 3
    assert [w.skus for w in proposal.built.ai_warnings if w.kind == "admin_check"] == [["BAG-RIV-001"]]


async def test_a_line_removed_from_a_chat_without_rooms_stays_out_of_the_proposal_and_the_client_is_told():
    engine = AsyncMock(return_value=_bathroom())
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=engine, specs={}) as mocks:
        await _quote()
        first = _proposal(mocks["relay"]).built
    built = first.quote
    items = [i for i in built.items if i.sku != "BAG-RIV-001"]
    current = CurrentQuote(items=items, rooms=[], manual_work=first.manual_work, version=3,
                           taken_out={(None, "BAG-RIV-001"): utc_now() - timedelta(days=1)})
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=engine, specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        reply = await _quote()

    proposal = _proposal(mocks["relay"])
    assert proposal is not None and reply == quote_tools._kept_out_reply()
    assert "BAG-RIV-001" not in {i.sku for i in proposal.built.quote.items}
    assert not any(word in reply.lower() for word in ("tecnico", "team", "revisione"))


def _asked(*suggestions: tuple[str, float]) -> AsyncMock:
    return AsyncMock(return_value=InsightAnalysis(
        summary="Lavori", completeness_score=0.9, suggestions=[_s(sku, qty) for sku, qty in suggestions],
    ))


def _team_line(item: QuoteItem, qty: float) -> QuoteItem:
    return item.model_copy(update={"qty": qty, "total": line_total(qty, item.unit_price), "manual_override": True})


async def _flat_proposal(engine: AsyncMock) -> list[QuoteItem]:
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=engine, specs={}) as mocks:
        await _quote()
        return _proposal(mocks["relay"]).built.quote.items


async def test_a_removal_asked_in_a_chat_without_rooms_keeps_the_team_s_line_with_a_check():
    """The analysis of a chat without rooms cannot name the quoted work it takes out."""
    riv, san = await _flat_proposal(_asked(("BAG-RIV-001", 10), ("BAG-SAN-001", 1)))
    current = CurrentQuote(items=[_team_line(riv, 3), san], rooms=[], manual_work=[], version=3)
    history = [*_FLAT_HISTORY, {"role": "user", "content": "Togli il rivestimento"}]
    with _relay(rooms=[], files=[], history=history, engine=_asked(("BAG-SAN-001", 1)), specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        await _quote()

    built = _proposal(mocks["relay"]).built
    assert next(i.qty for i in built.quote.items if i.sku == "BAG-RIV-001") == 3
    assert [w.skus for w in built.ai_warnings if w.kind == "admin_check"] == [["BAG-RIV-001"]]


async def test_a_team_line_beside_a_computed_one_does_not_hide_a_model_slip():
    """The computed line shows any new quantity itself: nothing more is asked."""
    riv, san = await _flat_proposal(_asked(("BAG-RIV-001", 10), ("BAG-SAN-001", 1)))
    current = CurrentQuote(items=[riv, san, _team_line(riv, 2)], rooms=[], manual_work=[], version=3)
    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=_asked(("BAG-RIV-001", 10)), specs={}) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)):
        await _quote()

    mocks["relay"].assert_not_awaited()
