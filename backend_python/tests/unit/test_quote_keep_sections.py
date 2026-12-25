"""A new AI draft or proposal keeps the sections of the current quote the analysis
did not touch (src/services/quote_carry_over.py).

The real case (29 Nov 2026): a bathroom quoted from a chat without rooms (12 lines
without a section), then the client asks for the kitchen and SYD creates the first
room. The proposal for the team had only the kitchen, and "Applica alla bozza"
wiped the bathroom."""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from src.schemas.quote import QuoteItem, QuoteRoom
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.insight_engine import InsightAnalysis
from src.services.quote_carry_over import LEGACY_CHECK, LEGACY_SECTION_ID, CurrentQuote
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_room_quote import ANALYSES, HISTORY, ROOMS, _file, _project, _quote, _stored

GENERALE, BAGNO, CUCINA = ROOMS
KITCHEN_ONLY = {
    "files": [_file("f_cucina", "cucina1")],
    "history": [
        {"role": "user", "content": "Ora vorrei anche la cucina."},
        {"role": "user", "content": "In cucina un top in quarzo", "room_id": "cucina1"},
    ],
    "analyses": {"Cucina": ANALYSES["Cucina"], "Generale": ANALYSES["Generale"]},
}


def _line(sku: str, room_id: str | None, price: int = 100) -> QuoteItem:
    return QuoteItem(sku=sku, description=f"Voce {sku}", unit="cad", qty=1, unit_price=price,
                     total=Decimal(price), room_id=room_id)


@contextmanager
def _with_current(current: CurrentQuote, *, relay: bool, **project):
    relay_mock = AsyncMock(return_value=RELAYED)
    with _project(**project) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM if relay else None)), \
         patch.object(quote_tools, "stage_proposal", relay_mock):
        yield {**mocks, "relay": relay_mock}


async def test_relay_proposal_keeps_the_legacy_bathroom():
    bathroom = [_line(f"BAG-{n:03}", None) for n in range(12)]
    with _with_current(CurrentQuote(items=bathroom, rooms=[], manual_work=[]), relay=True,
                       rooms=[GENERALE, CUCINA], **KITCHEN_ONLY) as mocks:
        await _quote()

    proposal = mocks["relay"].await_args.kwargs["proposal"]
    quote = proposal.built.quote
    legacy = [i for i in quote.items if i.room_id == LEGACY_SECTION_ID]
    assert [i.sku for i in legacy] == [i.sku for i in bathroom]
    assert any(i.room_id == "cucina1" for i in quote.items)
    assert {r.room_id for r in quote.rooms} >= {"cucina1", LEGACY_SECTION_ID}
    assert quote.financials.subtotal == sum(i.total for i in quote.items)
    assert any(w.message == LEGACY_CHECK for w in proposal.built.ai_warnings)
    mocks["saved"].assert_not_awaited()


async def test_client_draft_keeps_an_untouched_room():
    current = CurrentQuote(
        items=[_line("BAG-OLD", "bagno1", 250), _line("CUC-OLD", "cucina1")],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno"),
               QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
        manual_work=[],
    )
    with _with_current(current, relay=False, **KITCHEN_ONLY) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [(i.sku, i.unit_price) for i in quote.items if i.room_id == "bagno1"] == [("BAG-OLD", 250)]
    assert "CUC-OLD" not in {i.sku for i in quote.items}  # the kitchen was analysed again
    assert {r.room_id for r in quote.rooms} >= {"bagno1", "cucina1"}


async def test_client_draft_drops_an_archived_room():
    cleared = BAGNO.model_copy(update={"cleared_at": utc_now() + timedelta(days=1)})
    current = CurrentQuote(
        items=[_line("BAG-OLD", "bagno1", 250)],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")],
        manual_work=[],
    )
    with _with_current(current, relay=False, rooms=[GENERALE, cleared, CUCINA], **KITCHEN_ONLY) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert "BAG-OLD" not in {i.sku for i in quote.items}
    assert "bagno1" not in {r.room_id for r in quote.rooms}


async def test_relay_proposal_keeps_an_archived_room_for_the_team():
    """D8: the quote is with the team, so a room the client archived stays in the proposal."""
    cleared = BAGNO.model_copy(update={"cleared_at": utc_now() + timedelta(days=1)})
    current = CurrentQuote(
        items=[_line("BAG-OLD", "bagno1", 250)],
        rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")],
        manual_work=[],
    )
    with _with_current(current, relay=True, rooms=[GENERALE, cleared, CUCINA], **KITCHEN_ONLY) as mocks:
        await _quote()

    quote = mocks["relay"].await_args.kwargs["proposal"].built.quote
    assert "BAG-OLD" in {i.sku for i in quote.items if i.room_id == "bagno1"}


async def test_old_generale_lines_are_not_doubled_by_new_project_wide_lines():
    """The new draft has its own "Generale" (lines shared by the rooms): the old one is replaced."""
    current = CurrentQuote(
        items=[_line("OLD-GEN", DEFAULT_ROOM_ID)],
        rooms=[QuoteRoom(room_id=DEFAULT_ROOM_ID, room_label="Generale", room_type="altro")],
        manual_work=[],
    )
    with _with_current(current, relay=False) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert "OLD-GEN" not in {i.sku for i in quote.items}
    assert [r.room_id for r in quote.rooms].count(DEFAULT_ROOM_ID) == 1


OLD_KITCHEN = CurrentQuote(
    items=[_line("CUC-OLD", "cucina1")],
    rooms=[QuoteRoom(room_id="cucina1", room_label="Cucina", room_type="cucina")],
    manual_work=[],
)
NO_KITCHEN = {**ANALYSES, "Cucina": InsightAnalysis(summary="Niente cucina", completeness_score=0.9, suggestions=[])}


async def test_a_room_the_client_takes_out_is_not_carried_back():
    """"La cucina non la facciamo più": the kitchen analysed with no lines stays out."""
    history = [*HISTORY, {"role": "user", "content": "La cucina non la facciamo più", "room_id": "cucina1"}]
    with _with_current(OLD_KITCHEN, relay=False, analyses=NO_KITCHEN, history=history) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert "cucina1" not in {i.room_id for i in quote.items}


async def test_a_room_the_analysis_empties_by_itself_stays():
    """Nobody asked to remove the kitchen: its lines are the ones of the quote (24 Dec 2026)."""
    with _with_current(OLD_KITCHEN, relay=False, analyses=NO_KITCHEN) as mocks:
        await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert [i.sku for i in quote.items if i.room_id == "cucina1"] == ["CUC-OLD"]


def test_an_idle_room_with_a_carried_section_is_not_called_left_out():
    built_labels = {"Bagno", "Cucina"}
    assert quote_tools._still_left_out(["Bagno", "Soggiorno"], built_labels) == ["Soggiorno"]


async def test_the_proposal_keeps_the_version_its_carried_lines_were_read_at():
    current = CurrentQuote(items=[_line("BAG-OLD", "bagno1", 250)],
                           rooms=[QuoteRoom(room_id="bagno1", room_label="Bagno", room_type="bagno")],
                           manual_work=[], version=2)
    with _with_current(current, relay=True, **KITCHEN_ONLY) as mocks:
        await _quote()

    assert mocks["relay"].await_args.kwargs["proposal"].based_on_version == 2


async def test_the_client_reply_counts_only_the_lines_of_this_request():
    """The carried lines are the team's business: the reply names what was analysed now."""
    bathroom = [_line(f"BAG-{n:03}", None) for n in range(12)]
    with _with_current(CurrentQuote(items=bathroom, rooms=[], manual_work=[]), relay=False,
                       rooms=[GENERALE, CUCINA], **KITCHEN_ONLY) as mocks:
        reply = await _quote()

    quote = mocks["saved"].await_args.args[2]
    analysed = [i for i in quote.items if i.room_id != LEGACY_SECTION_ID]
    assert len(analysed) < len(quote.items)
    assert f"{len(analysed)} lavorazioni" in reply
    assert "Richiesta precedente" not in reply


async def test_unassigned_chat_confirmations_reach_the_team_proposal():
    confirmed = {"chat": _stored(measures=[{"name": "mq", "value": 8, "source": "confirmed"}])}
    with _with_current(CurrentQuote(items=[], rooms=[], manual_work=[]), relay=True,
                       specs=confirmed, **KITCHEN_ONLY) as mocks:
        await _quote()

    warnings = mocks["relay"].await_args.kwargs["proposal"].built.ai_warnings
    assert any(w.kind == "admin_check" and "non assegnate" in w.message for w in warnings)
