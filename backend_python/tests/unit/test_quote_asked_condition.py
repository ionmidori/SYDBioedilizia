"""A condition that only takes lines out reaches the team when the client asked for it.

With the quote in the team's hands, "posatelo sopra quello esistente" and "le pareti sono
lisce, basta la pittura" only remove lines: they were read as the model's slip and the
client was told the work was already in the quote (28 Dic 2026). The package says which
lines a condition takes out (`unless`); the analysis ties the condition to the client's
own words (`client_requests`). Without both, the slip check holds (30 Nov 2026)."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.intervention_spec import ClientRequest
from src.services.assembly_library import load_library
from src.services.client_requests import request_warnings
from src.services.insight_engine import (
    ConditionSource,
    InsightAnalysis,
    PackageChoice,
    SKUItemSuggestion,
    SpecMeasure,
)
from src.services.intervention_expansion import expand
from src.services.quote_build import price_book_units
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult
from src.tools import quote_tools
from tests.unit.test_quote_no_change import _kitchen_chat, _with
from tests.unit.test_quote_relay_proposal import _proposal, _relay
from tests.unit.test_room_quote import _FLAT_HISTORY, ANALYSES, _quote

FLOOR_WORDS = "Il pavimento nuovo posatelo sopra quello esistente"
WALL_WORDS = "Le pareti sono lisce, basta la pittura"
_MEASURES = {
    "ASM-PAVIMENTO": {"mq": 14, "ml_perimetro": 15},
    "ASM-PARETI-BIANCHE": {"mq_pareti": 40},
    "ASM-SOFFITTO": {"mq": 14},
}
_FLOOR, _WALLS = "ASM-PAVIMENTO", "ASM-PARETI-BIANCHE"
_CEILING = "ASM-SOFFITTO"


def _request(condition: str, words: str, element: str = "altro") -> ClientRequest:
    return ClientRequest(intent="do", element=element, words=words, covered_by=[condition])


def _analysis(packages: dict[str, list[str]], *requests: ClientRequest) -> InsightAnalysis:
    return InsightAnalysis(
        summary="Lavori", completeness_score=0.9,
        packages=[PackageChoice(assembly_id=pid, conditions=conditions, reasoning="x")
                  for pid, conditions in packages.items()],
        measures=[SpecMeasure(name=name, value=value, source="declared")
                  for pid in packages for name, value in _MEASURES[pid].items()],
        client_requests=list(requests),
    )


def _rooms(analysis: InsightAnalysis) -> dict[str, InsightAnalysis]:
    return {"Cucina": analysis, "Generale": ANALYSES["Generale"]}


def _said(analysis: InsightAnalysis, words: str) -> InsightAnalysis:
    """Every condition of the analysis said by the client with `words`."""
    return analysis.model_copy(update={"packages": [
        p.model_copy(update={"condition_sources": [
            ConditionSource(condition=c, source="client", words=words) for c in p.conditions
        ]})
        for p in analysis.packages
    ]})


async def _drafted(packages: dict[str, list[str]]) -> tuple[CurrentQuote, dict]:
    """The quote the team has, as SYD drafted it, and the specs stored with it."""
    words = "Voglio i lavori"
    analyses = _rooms(_said(_analysis(packages), words))
    with _with(None, relay=False, analyses=analyses, **_kitchen_chat(words)) as mocks:
        await _quote()
    draft = mocks["saved"].await_args.args[2]
    current = CurrentQuote(items=draft.items, rooms=draft.rooms, manual_work=[], version=5)
    return current, dict(mocks["store"].written)


async def _asked_to_team(current: CurrentQuote, analysis: InsightAnalysis, words: str, specs: dict | None = None):
    with _with(current, relay=True, analyses=_rooms(analysis), specs=specs or {}, **_kitchen_chat(words)) as mocks:
        reply = await _quote()
    return reply, mocks["relay"]


def _engine_of(analysis: InsightAnalysis) -> AsyncMock:
    return AsyncMock(return_value=analysis)


def _quoting(current: CurrentQuote):
    return patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=current))


def _asked_checks(built) -> list[str]:
    """The codes the team is told the client asks out, though the draft keeps them."""
    return [w.message.split(":")[0] for w in built.ai_warnings if "il cliente chiede di non farla" in w.message]


def _skus(current) -> set[str]:
    return {item.sku for item in current.items}


CASES = [
    pytest.param(_FLOOR, "if_sopra_esistente", FLOOR_WORDS, {"DEM-002", "PAV-004", "SMAL-001"}, id="lay-over"),
    pytest.param(_WALLS, "if_solo_pittura", WALL_WORDS, {"MUR-005"}, id="paint-only"),
]


@pytest.mark.parametrize("package, condition, words, gone", CASES)
async def test_the_lines_the_client_takes_out_reach_the_team(package, condition, words, gone):
    current, specs = await _drafted({package: []})
    assert gone <= _skus(current)

    reply, relay = await _asked_to_team(current, _analysis({package: [condition]}, _request(condition, words)),
                                        words, specs)

    built = relay.await_args.kwargs["proposal"].built
    assert _skus(built.quote) == _skus(current) - gone
    assert "Ho preparato la modifica" in reply
    # The request is in the draft as the condition: no "not found" check for the team.
    assert "request_unplaced" not in {warning.kind for warning in built.ai_warnings}


async def test_the_client_s_words_count_whatever_the_case_and_punctuation():
    current, _ = await _drafted({_WALLS: []})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", "basta LA pittura!"))

    _, relay = await _asked_to_team(current, analysis, WALL_WORDS)

    relay.assert_awaited_once()


@pytest.mark.parametrize("requests", [
    pytest.param([], id="no-request"),
    pytest.param([_request("if_solo_pittura", "basta la pittura")], id="words-the-client-never-wrote"),
    pytest.param([ClientRequest(intent="do", words="cambiate il colore")], id="request-without-the-condition"),
])
async def test_a_condition_the_client_did_not_ask_reaches_nobody(requests):
    """The model gives it as said, with words that do not ask it: the team's quote stays."""
    current, _ = await _drafted({_WALLS: []})
    words = "Alle pareti cambiate il colore"

    reply, relay = await _asked_to_team(
        current, _said(_analysis({_WALLS: ["if_solo_pittura"]}, *requests), words), words,
    )

    relay.assert_not_awaited()
    assert reply.startswith("**Cucina** è già nel preventivo")


async def test_a_condition_without_a_source_takes_no_line_from_the_team_s_quote():
    """It is left out before the draft: what goes to the team for the colour keeps every line."""
    current, _ = await _drafted({_WALLS: []})

    _, relay = await _asked_to_team(current, _analysis({_WALLS: ["if_solo_pittura"]}),
                                    "Alle pareti cambiate il colore")

    assert _skus(relay.await_args.kwargs["proposal"].built.quote) == _skus(current)


async def test_a_line_nobody_asked_still_stops_the_change_next_to_an_asked_one():
    current, _ = await _drafted({_FLOOR: [], _WALLS: []})
    analysis = _analysis({_FLOOR: ["if_sopra_esistente"], _WALLS: ["if_solo_pittura"]},
                         _request("if_sopra_esistente", FLOOR_WORDS))

    _, relay = await _asked_to_team(current, _said(analysis, FLOOR_WORDS), FLOOR_WORDS)

    relay.assert_not_awaited()


async def test_words_of_another_room_s_chat_ask_nothing_here():
    """The kitchen's analysis never read what was said about the bathroom."""
    current, _ = await _drafted({_WALLS: []})
    analyses = {
        **_rooms(_said(
            _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS)),
            "Alle pareti cambiate il colore",
        )),
        "Bagno": InsightAnalysis(summary="Bagno", completeness_score=0.9),
    }
    chat = _kitchen_chat("Alle pareti cambiate il colore")
    chat["history"] = [{"role": "user", "content": WALL_WORDS, "room_id": "bagno1"}, *chat["history"]]

    with _with(current, relay=True, analyses=analyses, **chat) as mocks:
        await _quote()

    mocks["relay"].assert_not_awaited()


def test_a_condition_places_only_the_request_that_names_it():
    """"pittura" is inside `if_solo_pittura`: it is no name of it."""
    library = load_library()
    analysis = _analysis({_WALLS: ["if_solo_pittura"]})
    expansion = expand(analysis, library, price_book_units(), {"mq_pareti": Decimal(40)})

    def warned(reference: str) -> list[str]:
        request = ClientRequest(intent="do", words="una richiesta", covered_by=[reference])
        return [w.kind for w in request_warnings([request], expansion, analysis, library, price_book_units())]

    assert warned("if_solo_pittura") == []
    assert warned("pittura") == ["request_unplaced"]


# ── The room that has the condition stored ────────────────────────────────────

async def test_a_stored_condition_alone_takes_nothing_out_of_the_team_s_quote():
    """The spec says paint only, the team's quote still has the smoothing: the analysis repeats
    the package, the code carries the stored condition over, and the client never said it now."""
    current, _ = await _drafted({_WALLS: []})
    _, painted_specs = await _drafted({_WALLS: ["if_solo_pittura"]})

    _, relay = await _asked_to_team(current, _analysis({_WALLS: []}), "Alle pareti cambiate il colore", painted_specs)

    relay.assert_not_awaited()


async def test_a_stored_condition_said_again_reaches_the_team():
    current, _ = await _drafted({_WALLS: []})
    _, painted_specs = await _drafted({_WALLS: ["if_solo_pittura"]})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    _, relay = await _asked_to_team(current, analysis, WALL_WORDS, painted_specs)

    built = relay.await_args.kwargs["proposal"].built
    assert _skus(built.quote) == _skus(current)  # no quantity is guessed
    assert _asked_checks(built) == ["MUR-005"]


async def test_without_a_stored_spec_the_screed_the_code_cannot_place_is_flagged():
    """Other packages give the screed too: with no spec it stays, and the team reads why."""
    current, _ = await _drafted({_FLOOR: []})
    analysis = _analysis({_FLOOR: ["if_sopra_esistente"]}, _request("if_sopra_esistente", FLOOR_WORDS))

    _, relay = await _asked_to_team(current, analysis, FLOOR_WORDS)

    built = relay.await_args.kwargs["proposal"].built
    assert "DEM-002" not in _skus(built.quote)
    assert _asked_checks(built) == ["PAV-004"]


async def test_a_line_shared_with_the_ceiling_still_reaches_the_team():
    """Walls stored as painted only, the quote's smoothing is walls and ceiling together."""
    current, _ = await _drafted({_WALLS: [], _CEILING: []})
    _, specs = await _drafted({_WALLS: ["if_solo_pittura"], _CEILING: []})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    _, relay = await _asked_to_team(current, analysis, WALL_WORDS, specs)

    assert _asked_checks(relay.await_args.kwargs["proposal"].built) == ["MUR-005"]


async def test_a_quote_already_without_the_lines_loses_and_doubles_nothing():
    current, specs = await _drafted({_WALLS: ["if_solo_pittura"]})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    _, relay = await _asked_to_team(current, analysis, WALL_WORDS, specs)

    built = relay.await_args.kwargs["proposal"].built
    assert sorted((i.sku, i.qty) for i in built.quote.items) == sorted((i.sku, i.qty) for i in current.items)


async def test_a_smoothing_asked_by_itself_stays_next_to_the_painted_walls():
    """The same code as the line the condition takes out, but a work of its own in the spec."""
    painted = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))
    patched = painted.model_copy(update={
        "suggestions": [SKUItemSuggestion(sku="MUR-005", qty=10, ai_reasoning="Lisciatura", phase="Opere Murarie")],
    })
    with _with(None, relay=False, analyses=_rooms(patched), **_kitchen_chat("Voglio i lavori")) as mocks:
        await _quote()
    draft = mocks["saved"].await_args.args[2]
    current = CurrentQuote(items=draft.items, rooms=draft.rooms, manual_work=[], version=5)

    _, relay = await _asked_to_team(current, painted, WALL_WORDS, dict(mocks["store"].written))

    lines = relay.await_args.kwargs["proposal"].built.quote.items if relay.await_count else current.items
    assert [i.qty for i in lines if i.sku == "MUR-005"] == [10]


async def test_the_ceiling_s_smoothing_stays_when_the_walls_are_only_painted():
    """Its quantity changed in the quote, so it is kept line by line: still another package's."""
    current, specs = await _drafted({_WALLS: ["if_solo_pittura"], _CEILING: []})
    changed = replace(current, items=[
        i.model_copy(update={"qty": 12}) if i.sku == "MUR-005" else i for i in current.items
    ])
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    _, relay = await _asked_to_team(changed, analysis, WALL_WORDS, specs)

    lines = relay.await_args.kwargs["proposal"].built.quote.items if relay.await_count else changed.items
    assert [i.qty for i in lines if i.sku == "MUR-005"] == [12]


@pytest.mark.parametrize("walls", [[], ["if_solo_pittura"]], ids=["stored-smoothed", "stored-painted"])
async def test_a_smoothing_the_spec_does_not_know_is_never_guessed_away(walls: list[str]):
    """The quote has a ceiling the walls' spec knows nothing of (an applied proposal)."""
    current, _ = await _drafted({_WALLS: walls, _CEILING: []})
    _, walls_specs = await _drafted({_WALLS: walls})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    _, relay = await _asked_to_team(current, analysis, WALL_WORDS, walls_specs)

    built = relay.await_args.kwargs["proposal"].built
    assert sum(i.qty for i in built.quote.items if i.sku == "MUR-005") >= 14


# ── The other ways to the team ────────────────────────────────────────────────

async def test_words_said_before_answering_a_question_still_count():
    current, _ = await _drafted({_WALLS: []})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))
    chat = _kitchen_chat("40 mq")
    chat["history"] = [
        {"role": "user", "content": WALL_WORDS, "room_id": "cucina1"},
        {"role": "assistant", "content": "Quanti mq di pareti?", "room_id": "cucina1"},
        *chat["history"],
    ]

    with _with(current, relay=True, analyses=_rooms(analysis), **chat) as mocks:
        await _quote()

    mocks["relay"].assert_awaited_once()


async def test_the_team_taking_the_quote_meanwhile_gets_the_asked_change():
    current, _ = await _drafted({_WALLS: []})
    analysis = _analysis({_WALLS: ["if_solo_pittura"]}, _request("if_solo_pittura", WALL_WORDS))

    with _with(current, relay=False, analyses=_rooms(analysis), **_kitchen_chat(WALL_WORDS)) as mocks:
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 5)
        reply = await _quote()

    mocks["relay"].assert_awaited_once()
    assert "Ho preparato la modifica" in reply


async def test_a_chat_without_rooms_lays_over_the_floor_too():
    """There the debris has no "Generale": the condition takes it out with its lines."""
    def flat(conditions: list[str], *requests: ClientRequest):
        return _analysis({_FLOOR: conditions}, *requests)

    with _relay(rooms=[], files=[], history=_FLAT_HISTORY, engine=_engine_of(flat([])), specs={}) as mocks:
        await _quote()
    built = _proposal(mocks["relay"]).built
    current = CurrentQuote(items=built.quote.items, rooms=[], manual_work=built.manual_work, version=3)
    history = [*_FLAT_HISTORY, {"role": "user", "content": FLOOR_WORDS}]
    engine = _engine_of(flat(["if_sopra_esistente"], _request("if_sopra_esistente", FLOOR_WORDS)))

    with _relay(rooms=[], files=[], history=history, engine=engine, specs={}) as mocks, _quoting(current):
        await _quote()

    assert _skus(_proposal(mocks["relay"]).built.quote) == _skus(current) - {"DEM-002", "PAV-004", "SMAL-001"}
