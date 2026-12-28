"""The team hears of a change only with its proposal (29-30 Nov 2026).

The real case (29 Nov, 22:12): "Aggiungi di nuovo la cucina al preventivo" with the
kitchen already quoted. The analysis found no work, the client got a generic
question and the team an email without a proposal. Now a request that changes
nothing is answered in the chat, a removal ("togli la cucina") becomes a proposal
without that section, and a failure only asks to retry."""
import time
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.quote import ManualWorkItem, QuoteItem, QuoteRoom
from src.services.insight_engine import InsightAnalysis
from src.services.quote_carry_over import CurrentQuote, priced_labels
from src.services.quote_diff import only_drops
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult, _priced_sections
from src.services.reply_reading import asks_removal, names_taken_out, takes_removal_back, takes_this_room_out
from src.tools import quote_tools
from src.utils.datetime_utils import utc_now
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_room_quote import ANALYSES, ROOMS, _file, _project, _quote, _stored

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

GENERALE, BAGNO, CUCINA = ROOMS
NOTHING_NEW = InsightAnalysis(summary="Cucina già descritta", completeness_score=0.9)
NO_KITCHEN_WORK = {"Cucina": NOTHING_NEW, "Generale": ANALYSES["Generale"]}
KITCHEN_WORK = {"Cucina": ANALYSES["Cucina"], "Generale": ANALYSES["Generale"]}


def _kitchen_chat(words: str) -> dict:
    return {
        "rooms": [GENERALE, BAGNO, CUCINA],
        "files": [_file("f_cucina", "cucina1")],
        "history": [{"role": "user", "content": words, "room_id": "cucina1"}],
    }


AGAIN = _kitchen_chat("Aggiungi di nuovo la cucina al preventivo")
REMOVE = _kitchen_chat("Togli la cucina dal preventivo")


def _line(sku: str, room_id: str | None, qty: float = 1) -> QuoteItem:
    return QuoteItem(sku=sku, description=f"Voce {sku}", unit="cad", qty=qty, unit_price=100,
                     total=Decimal(100) * Decimal(str(qty)), room_id=room_id)


def _room(room_id: str, label: str) -> QuoteRoom:
    return QuoteRoom(room_id=room_id, room_label=label, room_type=label.lower())


HOME_QUOTED = CurrentQuote(
    items=[_line("BAG-SAN-001", "bagno1"), _line("CUC-TOP-002", "cucina1", 3)],
    rooms=[_room("bagno1", "Bagno"), _room("cucina1", "Cucina")],
    manual_work=[], version=5,
)
KITCHEN_ONLY_QUOTED = CurrentQuote(
    items=[_line("CUC-TOP-002", "cucina1", 3)], rooms=[_room("cucina1", "Cucina")], manual_work=[], version=5,
)


@contextmanager
def _with(current: CurrentQuote | None, *, relay: bool, **project):
    relay_mock = AsyncMock(return_value=RELAYED)
    with _project(**project) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM if relay else None)), \
         patch.object(quote_tools, "stage_proposal", relay_mock), \
         patch.object(quote_tools, "proposed_room_ids", AsyncMock(return_value=frozenset())):  # nothing prepared yet
        yield {**mocks, "relay": relay_mock}


# ── Nothing to change ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
async def test_a_room_already_quoted_with_nothing_new_changes_nothing(relay):
    with _with(HOME_QUOTED, relay=relay, analyses=NO_KITCHEN_WORK, **AGAIN) as mocks:
        reply = await _quote()

    mocks["relay"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()
    assert reply.startswith("**Cucina** è già nel preventivo")
    assert "non c'è nulla da modificare" in reply and "Dimmi cosa vuoi cambiare" in reply
    assert ("PRV-2026-0042" in reply) is relay  # the number read with the status
    assert "difficoltà" not in reply


async def test_a_room_the_quote_lacks_still_gets_the_generic_question():
    """Nothing proposed for a room the quote does not price: not "already quoted"."""
    bathroom_only = CurrentQuote(items=[_line("BAG-SAN-001", "bagno1")], rooms=[], manual_work=[])
    with _with(bathroom_only, relay=True, analyses=NO_KITCHEN_WORK, **AGAIN) as mocks:
        reply = await _quote()

    assert "Ho difficoltà a identificare" in reply
    mocks["relay"].assert_not_awaited()


async def test_a_chat_without_rooms_is_never_already_quoted():
    """No room section tells new work from quoted work: a vague request is asked about."""
    no_rooms = {"rooms": [], "files": [], "history": [{"role": "user", "content": "Vorrei rifare il giardino"}]}
    legacy = CurrentQuote(items=[_line("BAG-SAN-001", None)], rooms=[], manual_work=[])
    with _with(legacy, relay=True, analyses={"Chat": NOTHING_NEW}, **no_rooms) as mocks:
        reply = await _quote()

    assert "già nel preventivo" not in reply
    mocks["relay"].assert_not_awaited()


async def test_a_question_of_the_analysis_is_not_read_as_nothing_to_change():
    asks = InsightAnalysis(summary="Cucina", completeness_score=0.4, missing_info=["Che top vuoi?"])
    with _with(HOME_QUOTED, relay=True, analyses={**NO_KITCHEN_WORK, "Cucina": asks}, **AGAIN) as mocks:
        reply = await _quote()

    assert "Che top vuoi?" in reply and "già nel preventivo" not in reply
    mocks["relay"].assert_not_awaited()


async def test_a_proposal_adding_works_reaches_the_team():
    """New lines or quantities are the client's change: the proposal is relayed."""
    with _with(HOME_QUOTED, relay=True, analyses=KITCHEN_WORK, **AGAIN) as mocks:
        reply = await _quote()

    assert mocks["relay"].await_args.kwargs["proposal"] is not None
    assert "Ho preparato la modifica" in reply


# ── Removal ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("words", ["Togli la cucina dal preventivo", "la cucina non la voglio più",
                                   "elimina il bagno", "rimuovi tutto il secondo piano", "leva il paraschizzi",
                                   "la cucina senza paraschizzi", "il top non mi interessa",
                                   "la cucina non la facciamo più", "il bagno non lo faccio più"])
def test_a_removal_is_read(words):
    assert asks_removal(words)


@pytest.mark.parametrize("words", ["Aggiungi di nuovo la cucina", "non ho altro da aggiungere",
                                   "levigatura del parquet", "non serve più altro",
                                   "va bene così, non togliere la cucina", "non cancellare niente",
                                   "non voglio più cambiare nulla in cucina",
                                   "non facciamo più aspettare nessuno",
                                   "la cucina non la facciamo più in legno"])
def test_no_removal_is_read(words):
    assert not asks_removal(words)


CUCINA_OUT, BOTH_OUT, NONE_OUT = {"cucina1"}, {"cucina1", "bagno1"}, set[str]()


@pytest.mark.parametrize("words, out", [
    ("Togli la cucina", CUCINA_OUT),
    ("Togli la cucina e rifai anche il pavimento", CUCINA_OUT),
    ("Per favore togliete anche la cucina dal preventivo", CUCINA_OUT),
    ("Togli tutti i lavori della cucina", CUCINA_OUT),
    ("Togli tutto dalla cucina", CUCINA_OUT),
    ("Togli la cucina e il bagno", BOTH_OUT),
    ("Togli la cucina, il bagno lascialo", CUCINA_OUT),
    ("Fai il preventivo senza la cucina e il bagno", BOTH_OUT),
    ("La cucina, toglila", CUCINA_OUT),
    ("La cucina, toglietela", CUCINA_OUT),
    ("La cucina, per favore toglila", CUCINA_OUT),
    ("La cucina puoi toglierla", CUCINA_OUT),
    ("La cucina e il bagno, toglili", BOTH_OUT),
    ("La cucina non la voglio più, grazie", CUCINA_OUT),
    ("La cucina non la facciamo più", CUCINA_OUT),
    ("La cucina non mi interessa", CUCINA_OUT),
    ("La cucina non ci serve più", CUCINA_OUT),
    ("La cucina la togliamo", CUCINA_OUT),
    ("La cucina va tolta", CUCINA_OUT),
    ("Togli la cucina per il momento", CUCINA_OUT),
    ("Togli la mia cucina", CUCINA_OUT),
    ("Togliete la cucina perché costa troppo", CUCINA_OUT),
    ("Puoi togliere la cucina dal preventivo?", CUCINA_OUT),
    ("Non mi convince, togli la cucina", CUCINA_OUT),
    ("Toglila dal preventivo, grazie", {"bagno1"}),  # typed in the Bagno chip
    ("Togli questa stanza", {"bagno1"}),
    ("Non voglio togliere la cucina", NONE_OUT),
    ("Non dovete togliere la cucina", NONE_OUT),
    ("Mai togliere la cucina", NONE_OUT),
    ("Se togli la cucina, quanto viene?", NONE_OUT),
    ("Non è che poi togliete la cucina?", NONE_OUT),
    ("Perché nel preventivo è senza la cucina?", NONE_OUT),
    ("Il bagno e la cucina, toglili? no", NONE_OUT),
    # Something of a room, something between two, another thing, or the opposite.
    ("Togli il paraschizzi dalla cucina", NONE_OUT),
    ("Togli il muro tra la cucina e il bagno", NONE_OUT),
    ("Togli la porta dalla cucina e bagno", NONE_OUT),
    ("Togli le piastrelle nella mia cucina", NONE_OUT),
    ("Togli la cucina vecchia e metti quella nuova", NONE_OUT),
    ("Togli la vasca, la cucina va bene", NONE_OUT),
    ("Togli la vasca e lascia la cucina com'è", NONE_OUT),
    ("Rifai il bagno senza toccare la cucina", NONE_OUT),
    ("La cucina non la facciamo più in legno", NONE_OUT),
    ("La cucina non la voglio più bianca", NONE_OUT),
    ("Non togliere la cucina", NONE_OUT),
    ("La cucina non toglierla", NONE_OUT),
    ("Toglila", NONE_OUT),  # the room, or the bathtub SYD just asked about?
])
def test_the_rooms_a_message_takes_out(words, out):
    history = [{"role": "user", "content": words, "room_id": "bagno1"}]
    assert quote_tools._rooms_taken_out(history, ROOMS) == out


@pytest.mark.parametrize("unit", ["la ", "la", "l'", "i", "cucina e ", "cucina,", "togli la ", "per favore ", " ",
                                  "togli cucina,", "togli cucina e ", "cucina toglila "])
def test_a_long_message_is_read_quickly(unit):
    """The text is the client's, up to 50,000 characters: an open repetition took minutes."""
    words = f"cucina {unit * (50_000 // len(unit))}x"
    start = time.perf_counter()
    names_taken_out(words, ["Cucina", "Bagno"])
    takes_this_room_out(words)
    takes_removal_back(words)
    assert asks_removal(words) in (True, False)
    assert time.perf_counter() - start < 2


def test_a_pending_removal_is_taken_back_without_naming_the_room():
    history = [{"role": "user", "content": words, "room_id": "cucina1"} for words in ("Togli la cucina", "Anzi no, lasciala")]
    assert quote_tools._rooms_taken_out(history, ROOMS) == set()


def _call_reply(text: str) -> list[dict]:
    return [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "suggest_quote_items"}]},
            {"role": "tool", "tool_call_id": "c1", "content": text}]


@pytest.mark.parametrize("reply, out", [
    (quote_tools._staged_reply("PRV-2026-0042"), NONE_OUT),  # done: the kitchen's chip speaks of new works
    ("Prima di prepararti un preventivo mi servono i mq", CUCINA_OUT),  # still to do: an answer
], ids=["done", "asked"])
def test_new_talk_in_the_chip_takes_back_a_removal_already_done(reply, out):
    history = [{"role": "user", "content": "Togli la cucina", "room_id": "cucina1"}, *_call_reply(reply),
               {"role": "user", "content": "Pavimento 8 mq in gres", "room_id": "cucina1"}]
    assert quote_tools._rooms_taken_out(history, ROOMS) == out


async def test_a_removal_with_the_team_is_a_proposal_without_the_section():
    with _with(HOME_QUOTED, relay=True, analyses=NO_KITCHEN_WORK, **REMOVE) as mocks:
        reply = await _quote()

    proposal = mocks["relay"].await_args.kwargs["proposal"]
    quote = proposal.built.quote
    assert {item.room_id for item in quote.items} == {"bagno1"}  # the bathroom carried, the kitchen gone
    assert "cucina1" not in {room.room_id for room in quote.rooms}
    assert proposal.summary == "Da togliere dal preventivo: Cucina"
    assert "Ho preparato la modifica" in reply
    mocks["saved"].assert_not_awaited()


async def test_a_removal_on_the_client_draft_drops_the_section():
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK, **REMOVE) as mocks:
        reply = await _quote()

    quote = mocks["saved"].await_args.args[2]
    assert {item.room_id for item in quote.items} == {"bagno1"}
    assert reply.startswith("Ho tolto **Cucina** dalla richiesta di preventivo")
    mocks["relay"].assert_not_awaited()


BOTH_IDLE = {"Bagno": NOTHING_NEW, "Cucina": NOTHING_NEW, "Generale": ANALYSES["Generale"]}


def _both_rooms_chat(words: str) -> dict:
    return {
        "rooms": [GENERALE, BAGNO, CUCINA],
        "files": [_file("f_bagno", "bagno1"), _file("f_cucina", "cucina1")],
        "history": [
            {"role": "user", "content": "Il bagno va bene", "room_id": "bagno1"},
            {"role": "user", "content": words, "room_id": "cucina1"},
        ],
    }


async def test_a_removal_drops_only_the_room_it_names():
    with _with(HOME_QUOTED, relay=True, analyses=BOTH_IDLE, **_both_rooms_chat("togli il bagno")) as mocks:
        await _quote()

    quote = mocks["relay"].await_args.kwargs["proposal"].built.quote
    assert {item.room_id for item in quote.items} == {"cucina1"}  # the kitchen is carried, not dropped


async def test_something_of_the_only_room_is_no_removal_of_it():
    """"Togli il muro tra...": the analysis found nothing, so SYD asks; the kitchen stays."""
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK,
               **_kitchen_chat("Togli il muro tra la cucina e il soggiorno")) as mocks:
        reply = await _quote()

    assert "dimmi cosa vuoi cambiare in **Cucina**" in reply
    mocks["saved"].assert_not_awaited()


async def test_it_in_the_only_room_removes_the_room_from_quote_and_card():
    stored = _stored(extra_items=[{"sku": "CUC-TOP-002", "qty": 3}])
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK, specs={"cucina1": stored},
               **_kitchen_chat("Toglila")) as mocks:
        reply = await _quote()

    assert reply.startswith("Ho tolto **Cucina**")
    assert mocks["store"].written["cucina1"].extra_items == []


async def test_a_removal_asked_before_a_failed_call_is_still_done():
    chat = _kitchen_chat("Togli la cucina")
    chat["history"].append({"role": "user", "content": "Riprova", "room_id": "cucina1"})
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK, **chat):
        reply = await _quote()

    assert reply.startswith("Ho tolto **Cucina**")


async def test_a_removal_naming_no_room_asks_which():
    with _with(HOME_QUOTED, relay=True, analyses=BOTH_IDLE, **_both_rooms_chat("togli quella stanza")) as mocks:
        reply = await _quote()

    assert reply == "Quale vuoi togliere dal preventivo tra **Bagno** e **Cucina**?"
    mocks["relay"].assert_not_awaited()


async def test_a_section_quoted_only_by_hand_is_already_quoted():
    by_hand = CurrentQuote(
        items=[_line("BAG-SAN-001", "bagno1")], rooms=[_room("bagno1", "Bagno"), _room("cucina1", "Cucina")],
        manual_work=[ManualWorkItem(work="Nicchia (da valutare)", room_id="cucina1", origin="client_request")],
    )
    with _with(by_hand, relay=True, analyses=NO_KITCHEN_WORK, **AGAIN):
        reply = await _quote()

    assert reply.startswith("**Cucina** è già nel preventivo")


async def test_a_removal_on_a_sent_quote_is_a_revision_the_client_is_told_of():
    revised = DraftSaveResult(DraftSaveOutcome.REVISED, "draft", "PRV-2026-0042", 6, sent_before=True)
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK, **REMOVE) as mocks:
        mocks["saved"].return_value = revised
        reply = await _quote()

    assert reply.startswith("Ho preparato una nuova versione del preventivo (riferimento **PRV-2026-0042**) senza **Cucina**")
    assert "resta valido" in reply


async def test_a_removal_that_empties_the_quote_changes_nothing():
    with _with(KITCHEN_ONLY_QUOTED, relay=True, analyses=NO_KITCHEN_WORK, **REMOVE) as mocks:
        reply = await _quote()

    assert "resterebbe senza lavorazioni" in reply
    mocks["relay"].assert_not_awaited()
    mocks["saved"].assert_not_awaited()


# ── A quoted room without new works, next to a room with works (24 Dec 2026) ──

KITCHEN_IDLE = {**ANALYSES, "Cucina": NOTHING_NEW}


def _bathroom_and(*messages: tuple[str, str]) -> dict:
    """Works for the bathroom, not quoted yet, then `messages` (words, room)."""
    return {
        "rooms": [GENERALE, BAGNO, CUCINA],
        "files": [_file("f_cucina", "cucina1"), _file("f_bagno", "bagno1")],
        "history": [{"role": "user", "content": "Rifai le piastrelle", "room_id": "bagno1"},
                    *({"role": "user", "content": words, "room_id": room} for words, room in messages)],
    }


def _drafted(mocks: dict, *, relay: bool):
    return mocks["relay"].await_args.kwargs["proposal"].built.quote if relay else mocks["saved"].await_args.args[2]


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize("words, room", [
    ("Non so le misure", "cucina1"),
    ("Togli la vasca e metti la doccia", "bagno1"),  # a removal, of something else
    ("Togli la vasca, la cucina va bene", "bagno1"),
    ("Togli il gradino come in cucina", "bagno1"),
])
async def test_a_quoted_room_without_new_works_stays_as_it_is(words, room, relay):
    with _with(KITCHEN_ONLY_QUOTED, relay=relay, analyses=KITCHEN_IDLE, **_bathroom_and((words, room))) as mocks:
        await _quote()

    quote = _drafted(mocks, relay=relay)
    assert [i for i in quote.items if i.room_id == "cucina1"] == KITCHEN_ONLY_QUOTED.items
    assert {"bagno1", "cucina1"} <= {r.room_id for r in quote.rooms}


async def test_the_proposal_brings_no_empty_spec_for_the_room_that_stays():
    """"Applica alla bozza" writes the proposal's specs: an empty one would wipe the room's."""
    with _with(KITCHEN_ONLY_QUOTED, relay=True, analyses=KITCHEN_IDLE,
               **_bathroom_and(("Non so le misure", "cucina1"))) as mocks:
        await _quote()

    assert "cucina1" not in {spec.room_id for spec in mocks["relay"].await_args.kwargs["proposal"].built.specs}


@pytest.mark.parametrize("relay", [True, False], ids=["with_the_team", "client_draft"])
@pytest.mark.parametrize("messages", [
    [("Togli la cucina e rifai anche il pavimento", "bagno1")],
    [("La cucina, toglila", "bagno1")],
    [("Togli tutti i lavori della cucina", "bagno1")],
    [("La cucina non la voglio più", "cucina1"), ("Il pavimento in gres", "bagno1")],  # asked, then another message
], ids=["named", "pronoun", "all_its_works", "earlier_message"])
async def test_a_room_the_client_takes_out_leaves_next_to_new_works(messages, relay):
    with _with(KITCHEN_ONLY_QUOTED, relay=relay, analyses=KITCHEN_IDLE, **_bathroom_and(*messages)) as mocks:
        await _quote()

    quote = _drafted(mocks, relay=relay)
    assert "cucina1" not in {i.room_id for i in quote.items} | {r.room_id for r in quote.rooms}
    assert "bagno1" in {i.room_id for i in quote.items}


async def test_a_removal_taken_back_keeps_the_room():
    messages = [("Togli la cucina", "cucina1"), ("Anzi no, la cucina lasciala", "cucina1")]
    with _with(KITCHEN_ONLY_QUOTED, relay=True, analyses=KITCHEN_IDLE, **_bathroom_and(*messages)) as mocks:
        await _quote()

    assert "cucina1" in {i.room_id for i in _drafted(mocks, relay=True).items}


@pytest.mark.parametrize("words, room", [("Non so le misure", "cucina1"),
                                         ("Togli la vasca e metti la doccia", "bagno1"),
                                         ("Togli la vasca, la cucina va bene", "bagno1"),
                                         ("Rifai il bagno senza toccare la cucina", "bagno1")])
async def test_the_card_keeps_the_works_of_the_room_that_stays(words, room):
    """An analysis without works never replaces the works stored for the card, nor does a
    removal in another room."""
    stored = _stored(extra_items=[{"sku": "CUC-TOP-002", "qty": 3}])
    with _with(KITCHEN_ONLY_QUOTED, relay=False, analyses=KITCHEN_IDLE, specs={"cucina1": stored},
               **_bathroom_and((words, room))) as mocks:
        await _quote()

    assert set(mocks["store"].written) == {"bagno1"}
    assert "CUC-TOP-002" in {i.sku for i in _drafted(mocks, relay=False).items if i.room_id == "cucina1"}


async def test_the_room_that_stays_follows_a_card_confirmed_during_the_analysis():
    before = _stored(extra_items=[{"sku": "CUC-TOP-002", "qty": 3}])
    after = _stored(extra_items=[{"sku": "CUC-TOP-002", "qty": 4}])
    with _with(KITCHEN_ONLY_QUOTED, relay=False, analyses=KITCHEN_IDLE, specs={"cucina1": before},
               specs_at_draft={"cucina1": after}, **_bathroom_and(("Non so le misure", "cucina1"))) as mocks:
        await _quote()

    assert [i.qty for i in _drafted(mocks, relay=False).items if i.sku == "CUC-TOP-002"] == [4]


# ── The team taking the quote during the analysis ────────────────────────────

async def test_the_team_taking_the_quote_meanwhile_gets_a_proposal_for_its_quote():
    """save_ai_draft finds the quote with the team: the proposal keeps the archived
    rooms the team's quote has (D8), like any proposal for the team."""
    archived = CUCINA.model_copy(update={"cleared_at": utc_now() - timedelta(days=1)})
    chat = {
        "rooms": [GENERALE, BAGNO, archived],
        "files": [_file("f_bagno", "bagno1")],
        "history": [{"role": "user", "content": "Rifai il bagno", "room_id": "bagno1"}],
    }
    with _with(HOME_QUOTED, relay=False, analyses={"Bagno": ANALYSES["Bagno"], "Generale": ANALYSES["Generale"]},
               **chat) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 5)
        reply = await _quote()

    draft = mocks["saved"].await_args.args[2]
    assert "cucina1" not in {item.room_id for item in draft.items}  # the client's draft drops it (D7)
    proposal = mocks["relay"].await_args.kwargs["proposal"]
    assert "cucina1" in {item.room_id for item in proposal.built.quote.items}  # the team's keeps it
    assert "Ho preparato la modifica" in reply


# ── Errors ────────────────────────────────────────────────────────────────────

async def test_an_unexpected_error_claims_nothing():
    """It may come after a write: neither "registered" nor "nothing registered"."""
    with _with(HOME_QUOTED, relay=True, analyses=KITCHEN_WORK, **AGAIN) as mocks:
        mocks["relay"].side_effect = RuntimeError("boom")
        reply = await _quote()

    assert reply == quote_tools.UNEXPECTED_ERROR_REPLY
    assert "registrat" not in reply and "team" not in reply


# ── A proposal that only drops lines (30 Nov 2026, 14:37) ─────────────────────

async def _built_for(analyses: dict, **chat) -> CurrentQuote:
    """The proposal this chat yields, as the current quote it would equal."""
    with _with(None, relay=True, analyses=analyses, **chat) as mocks:
        await _quote()
    built = mocks["relay"].await_args.kwargs["proposal"].built
    return CurrentQuote(items=built.quote.items, rooms=built.quote.rooms, manual_work=built.manual_work, version=5)


async def test_a_proposal_that_only_drops_a_line_reaches_nobody():
    """"Aggiungi di nuovo la cucina": the kitchen analysed again lost MUR-004 (the 2 m²
    of splashback) and the team got an email. Dropping lines nobody asked is no change."""
    same = await _built_for(KITCHEN_WORK, **AGAIN)
    current = CurrentQuote(items=[*same.items, _line("MUR-004", "cucina1", 2)], rooms=same.rooms,
                           manual_work=same.manual_work, version=5)
    with _with(current, relay=True, analyses=KITCHEN_WORK, **AGAIN) as mocks:
        reply = await _quote()

    mocks["relay"].assert_not_awaited()
    assert reply.startswith("**Cucina** è già nel preventivo")


async def test_a_line_dropped_on_request_reaches_the_team():
    """"Togli il top": the same dropped line, asked by the client, is a change."""
    current = await _built_for(KITCHEN_WORK, **AGAIN)
    without_top = {**KITCHEN_WORK, "Cucina": ANALYSES["Cucina"].model_copy(update={
        "suggestions": [s for s in ANALYSES["Cucina"].suggestions if s.sku != "CUC-TOP-002"],
        "dropped_works": ["CUC-TOP-002"]})}
    with _with(current, relay=True, analyses=without_top, **_kitchen_chat("togli il top dalla cucina")) as mocks:
        await _quote()

    proposal = mocks["relay"].await_args.kwargs["proposal"]
    assert "CUC-TOP-002" not in {item.sku for item in proposal.built.quote.items}


def test_only_drops_is_a_drop_without_any_addition():
    kitchen = [_line("CUC-TOP-002", "cucina1", 3), _line("MUR-004", "cucina1", 2)]
    top = [_line("CUC-TOP-002", "cucina1", 3)]
    assert only_drops(kitchen, top)  # MUR-004 lost
    assert not only_drops(kitchen, kitchen)  # identical: a finish may have changed
    assert not only_drops(top, kitchen)  # a line added
    assert not only_drops(kitchen, [_line("CUC-TOP-002", "cucina1", 4)])  # dropped one, changed another
    assert not only_drops(top, [_line("CUC-TOP-002", "cucina1", 2.999999)])  # same work to the cent
    assert only_drops(top, [_line("CUC-TOP-002", "cucina1", 3).model_copy(update={"unit_price": 999})], [], []) is False
    nicchia = ManualWorkItem(work="Nicchia (da valutare)", room_id="cucina1", origin="client_request")
    assert only_drops(top, top, [nicchia], []) and not only_drops(top, top, [], [nicchia])


async def test_an_identical_proposal_still_reaches_the_team():
    """"Il top in quarzo invece che laminato": same SKU and quantity, a real change."""
    same = await _built_for(KITCHEN_WORK, **AGAIN)
    with _with(same, relay=True, analyses=KITCHEN_WORK, **_kitchen_chat("il top lo voglio in quarzo")) as mocks:
        await _quote()
    assert mocks["relay"].await_args.kwargs["proposal"] is not None


async def test_the_slip_check_holds_when_the_team_takes_the_quote_meanwhile():
    same = await _built_for(KITCHEN_WORK, **AGAIN)
    current = CurrentQuote(items=[*same.items, _line("MUR-004", "cucina1", 2)], rooms=same.rooms,
                           manual_work=same.manual_work, version=5)
    with _with(current, relay=False, analyses=KITCHEN_WORK, **AGAIN) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 5)
        reply = await _quote()

    mocks["relay"].assert_not_awaited()
    assert "già nel preventivo" in reply



def test_the_tool_and_the_session_line_agree_on_the_priced_rooms():
    """One rule for "priced rooms": the quote tool's typed read and the raw read of the session line."""
    raw = {
        "items": [line.model_dump(mode="json") for line in HOME_QUOTED.items],
        "rooms": [room.model_dump(mode="json") for room in HOME_QUOTED.rooms],
        "request": {"manual_work": [work.model_dump(mode="json") for work in HOME_QUOTED.manual_work]},
    }
    assert list(_priced_sections(raw)) == quote_tools._priced_labels(HOME_QUOTED) != []


def test_priced_labels_keeps_the_rooms_order_once_each():
    rooms = [("b", "Bagno"), ("s", "Studio"), ("c", "Cucina"), ("c", "Cucina"), (None, "Senza id")]
    assert priced_labels(["c", "b", None, ["x"]], rooms) == ["Bagno", "Cucina"]
