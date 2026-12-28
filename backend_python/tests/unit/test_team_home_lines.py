"""A line of "Generale" the technician corrected, moved or took out is not counted again.

The debris container and the other lines of the whole home are computed again at each request:
a container repriced at 450 euros stayed beside the computed one of 380 (26 Dec 2026)."""
import re
from decimal import Decimal
from typing import Any

import pytest
from src.core.money import line_total
from src.schemas.intervention_spec import StoredExtraItem
from src.schemas.quote import QuoteItem
from src.schemas.room import DEFAULT_ROOM_ID
from src.services import admin_quotes as svc
from src.services.quote_build import build_draft, build_draft_keeping
from src.services.quote_drafts import read_current_quote
from src.services.quoted_works import team_line_note
from tests.unit import test_applied_specs as applied
from tests.unit import test_confirmation_service as card
from tests.unit import test_removed_lines_analysed as chat
from tests.unit.firestore_fakes import FakeTransaction
from tests.unit.test_quoted_works import _analysis
from tests.unit.test_room_quote import _quote, _s

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

CONTAINER, BOILER, PANEL = "SMAL-001", "TERM-CAL-001", "IMP-EL-002"
CHANGES: dict[str, dict[str, Any]] = {"qty": {"qty": 2}, "price": {"unit_price": 450.0},
                                      "both": {"qty": 2, "unit_price": 450.0}}


def _edited(item: QuoteItem, **changes: Any) -> QuoteItem:
    line = item.model_copy(update={**changes, "manual_override": True})
    return line.model_copy(update={"total": line_total(line.qty, line.unit_price)})


def _edit(items: list[QuoteItem], sku: str, how: str) -> list[QuoteItem]:
    """The quote after the technician changes, moves or takes out the `sku` line of "Generale"."""
    assert any(i.sku == sku and i.room_id == DEFAULT_ROOM_ID for i in items)
    out: list[QuoteItem] = []
    for item in items:
        if item.sku != sku or item.room_id != DEFAULT_ROOM_ID:
            out.append(item)
        elif how == "moved":
            out.append(_edited(item, room_id="bagno1"))
        elif how != "removed":
            out.append(_edited(item, **CHANGES[how]))
    return out


def _lines(items: list[QuoteItem], sku: str = CONTAINER) -> list[tuple[str | None, float, float, bool]]:
    return [(i.room_id, i.qty, i.unit_price, i.manual_override) for i in items if i.sku == sku]


def _home_checks(warnings: list[Any]) -> list[str]:
    return [w.message for w in warnings if w.room_id == DEFAULT_ROOM_ID and "riga modificata da SYD" in w.message]


async def _confirmed(items: list[QuoteItem], had: list[QuoteItem], mq: float = 6) -> tuple[Any, list[Any]]:
    """The draft and its warnings after the client confirms the bathroom."""
    current = card._edited_home(items, had)
    with card._project({"bagno1": card.BAGNO}, card._draft(), current=current) as mocks:
        assert (await card.confirm_section(card.PID, card.UID, "bagno1", card._measure("mq", mq))).recalculated
    _db, _pid, quote, request = mocks["saved"].await_args.args
    return quote, request.ai_warnings


@pytest.mark.parametrize(("how", "subtotal"), [("qty", "5650.10"), ("price", "5340.10"), ("both", "5790.10")])
async def test_the_card_keeps_one_container_the_team_corrected(how: str, subtotal: str) -> None:
    items = await card._quoted_bath()
    edited = _edit(items, CONTAINER, how)
    quote, _ = await _confirmed(edited, items)
    again, _ = await _confirmed(quote.items, items)

    assert _lines(quote.items) == _lines(edited) and _lines(again.items) == _lines(edited)
    assert quote.financials.subtotal == again.financials.subtotal == Decimal(subtotal)
    assert sum(r.room_subtotal for r in quote.rooms) == quote.financials.subtotal


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize(("how", "subtotal"), [("qty", "6490.10"), ("price", "6180.10"), ("both", "6630.10")])
async def test_the_chat_keeps_one_container_the_team_corrected(how: str, subtotal: str, relay: bool) -> None:
    items = chat._bath_lines()
    edited = _edit(items, CONTAINER, how)
    with chat._asked(edited, had=items, relay=relay) as mocks:
        await _quote()
    quote, _ = chat._outcome(mocks, relay=relay)

    assert _lines(quote.items) == _lines(edited)
    assert quote.financials.subtotal == Decimal(subtotal)


# 20 mq give 2 containers and a trip: the trip is never added to the team's line, the team is told.
TRIP_CHECK = (
    "SMAL-001: riga modificata da SYD, lasciata com'è. La voce nuova che la sostituisce (SMAL-003) "
    "non è aggiunta: verificare se resta qualcosa da quotare a mano"
)


@pytest.mark.parametrize(("how", "mq", "subtotal", "checks"), [
    ("price", 20, "8494.15", [TRIP_CHECK, team_line_note(CONTAINER)]),
    ("qty", 20, "8804.15", [TRIP_CHECK]),  # the team's 2 containers are the computed ones
    ("price", 6, "5340.10", []),
], ids=["more-debris-price", "more-debris-qty", "only-the-price"])
async def test_the_team_is_told_when_its_quantity_differs(
    how: str, mq: float, subtotal: str, checks: list[str]
) -> None:
    """The corrected container stays when the debris grows; a price alone is no news."""
    items = await card._quoted_bath()
    edited = _edit(items, CONTAINER, how)
    quote, warnings = await _confirmed(edited, items, mq)

    assert _lines(quote.items) == _lines(edited)
    assert quote.financials.subtotal == Decimal(subtotal)
    assert _home_checks(warnings) == checks


async def test_a_line_the_team_added_stays_beside_the_computed_one() -> None:
    """Two lines in the quote are two lines: also the quotes doubled before this fix."""
    items = await card._quoted_bath()
    container = next(i for i in items if i.sku == CONTAINER)
    quote, _ = await _confirmed([*items, _edited(container, unit_price=450.0)], items)

    assert [(q, p, team) for _, q, p, team in _lines(quote.items)] == [(1, 380.0, False), (1, 450.0, True)]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize("how", ["removed", "moved"])
async def test_a_container_taken_out_or_moved_does_not_come_back(how: str, relay: bool) -> None:
    items = chat._bath_lines()
    edited = _edit(items, CONTAINER, how)
    kitchen = _analysis(suggestions=(_s("CUC-TOP-002", 3), _s(CONTAINER, 1.4)))
    with chat._asked(edited, had=items, kitchen=kitchen, relay=relay) as mocks:
        await _quote()
    quote, checks = chat._outcome(mocks, relay=relay)

    assert _lines(quote.items) == _lines(edited)
    assert [CONTAINER] in [c.skus for c in checks]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_the_client_is_not_told_about_the_container(relay: bool) -> None:
    """The client never asked for it: the code computes it from the rooms' works."""
    items = chat._bath_lines()
    with chat._asked(_edit(items, CONTAINER, "removed"), had=items, kitchen=_analysis(), relay=relay):
        reply = await _quote()

    assert chat.KEPT_OUT not in reply


@pytest.mark.parametrize("how", ["price", "removed", "moved"])
@pytest.mark.parametrize("sku", [BOILER, PANEL])
async def test_the_other_lines_of_the_home_follow_the_same_rule(sku: str, how: str) -> None:
    spec = chat.STORED.model_copy(update={"extra_items": [StoredExtraItem(sku=sku, qty=1)]})
    items = build_draft(
        "p", "u", [applied._expanded("bagno1", "Bagno", "bagno", spec)], applied.ROOMS, to_quote=True
    ).quote.items
    edited = _edit(items, sku, how)
    bath = _analysis("ASM-BAGNO-FULL", suggestions=(_s(sku, 1),), measures={"mq": 6})
    with chat._asked(edited, had=items, bath=bath, spec=spec) as mocks:
        await _quote()
    quote, _ = chat._outcome(mocks)

    assert _lines(quote.items, sku) == _lines(edited, sku)


async def _team_edits(how: str) -> Any:
    db = applied._home()
    items = [QuoteItem.model_validate(i) for i in db.get_data(*applied.QUOTE)["items"]]
    await svc.edit_tx(FakeTransaction(db), db, applied.PID, applied.ADMIN, 1, applied._hours(2),
                      items=_edit(items, CONTAINER, how))
    return db


@pytest.mark.parametrize(("how", "subtotal"), [("qty", "6630.10"), ("price", "6320.10")])
async def test_an_applied_proposal_keeps_one_container(how: str, subtotal: str) -> None:
    db = await _team_edits(how)
    spec = applied.WITH_POINTS
    proposed, _ = build_draft_keeping(
        applied.PID, applied.UID, [applied._expanded("bagno1", "Bagno", "bagno", spec)], applied.ROOMS,
        to_quote=True, current=await read_current_quote(db, applied.PID), archived_room_ids=set(),
        keep_archived=True, rest_of_home_quoted=False, stored_specs={},
    )
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(applied, "_draft", lambda _spec: proposed)
        await applied._apply(db, spec, based_on=2)
    built = await applied._with_the_kitchen(db)

    assert len(_lines(built.quote.items)) == 1
    assert built.quote.financials.subtotal == Decimal(subtotal)


@pytest.mark.parametrize(("how", "subtotal"), [("qty", "6490.10"), ("price", "6180.10")])
async def test_a_restored_revision_keeps_one_container(how: str, subtotal: str) -> None:
    db = await _team_edits(how)
    items = [QuoteItem.model_validate(i) for i in db.get_data(*applied.QUOTE)["items"]]
    await svc.edit_tx(FakeTransaction(db), db, applied.PID, applied.ADMIN, 2, applied._hours(5), items=items[1:])
    await applied._restore(db, 2, expected=3)
    built = await applied._with_the_kitchen(db)

    assert len(_lines(built.quote.items)) == 1
    assert built.quote.financials.subtotal == Decimal(subtotal)


async def test_more_of_a_line_the_team_corrected_reaches_the_team() -> None:
    """The team's line stays as it is, so the draft is unchanged: the second boiler asked is still news."""
    spec = chat.STORED.model_copy(update={"extra_items": [StoredExtraItem(sku=BOILER, qty=1)]})
    items = build_draft(
        "p", "u", [applied._expanded("bagno1", "Bagno", "bagno", spec)], applied.ROOMS, to_quote=True
    ).quote.items
    bath = _analysis(suggestions=(_s(BOILER, 2),))  # the room's other works are not repeated
    with chat._asked(_edit(items, BOILER, "price"), had=items, bath=bath, kitchen=_analysis(), spec=spec) as mocks:
        await _quote()

    assert mocks["staged"].await_count == 1


async def test_debris_the_analysis_itself_asks_for_is_told() -> None:
    """A container the model suggests comes from the client's words, not from a package."""
    items = chat._bath_lines()
    bath = _analysis("ASM-BAGNO-FULL", suggestions=(_s(CONTAINER, 0.4),), measures={"mq": 6})
    with chat._asked(_edit(items, CONTAINER, "removed"), had=items, bath=bath, kitchen=_analysis()) as mocks:
        reply = await _quote()

    assert chat.KEPT_OUT in reply and mocks["staged"].await_count == 1


async def test_the_client_hears_the_same_number_of_works() -> None:
    """The team's container takes the computed one's place: still one of the works."""
    items = chat._bath_lines()
    replies: list[str] = []
    for quote_items in (items, _edit(items, CONTAINER, "price")):
        with chat._asked(quote_items, had=items, relay=False):
            replies.append(await _quote())
    counted = [re.findall(r"(\d+) lavorazioni", reply) for reply in replies]

    assert counted[0] and counted[0] == counted[1]
