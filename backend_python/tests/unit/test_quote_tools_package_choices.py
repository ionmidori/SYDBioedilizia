"""L5, PR 5: a new analysis of the chat keeps the package choices the client made on the card."""
from datetime import UTC, datetime
from typing import Any

import pytest
from src.repositories.spec_store import CHAT_SPEC_KEY
from src.schemas.intervention_spec import (
    RoomInterventionSpec,
    StoredMeasure,
    StoredPackage,
    StoredPackageChoice,
)
from src.services.insight_engine import ConditionSource, InsightAnalysis, PackageChoice, SpecMeasure
from tests.unit.test_room_quote import FILES, HISTORY, ROOMS, _project, _quote

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

NOW = datetime(2026, 12, 29, tzinfo=UTC)
_CONDITIONS = {"togliere": "if_demolizione", "sopra": "if_sopra_esistente"}


def _stored(option: str | None = None) -> RoomInterventionSpec:
    """The bathroom floor as last analysed, with the laying the client chose on the card (None: none)."""
    chosen = [StoredPackageChoice(assembly_id="ASM-PAVIMENTO", choice="posa_pavimento", option=option)] if option else []
    return RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=10, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-PAVIMENTO", conditions=[_CONDITIONS[option or "togliere"]])],
        package_choices=chosen, library_version="3.2.0", generated_at=NOW,
    )


_LAYING_SAID = "Il pavimento lo rifacciamo: posatelo pure sopra, o togliete il vecchio"


async def _draft(*conditions: str, words: str = "", **specs: Any) -> tuple[dict[str, float], list[Any], dict[str, Any]]:
    """The quote tool on a bathroom floor the model reads with `conditions`, giving as their
    source the client's `words` (none: no source): the draft's lines, its warnings, the specs written."""
    sources = [ConditionSource(condition=c, source="client", words=words) for c in conditions if words]
    analysis = InsightAnalysis(
        summary="Pavimento del bagno", completeness_score=0.9,
        measures=[SpecMeasure(name="mq", value=10, source="declared")],
        packages=[PackageChoice(assembly_id="ASM-PAVIMENTO", conditions=list(conditions), condition_sources=sources)],
    )
    history = [m for m in HISTORY if m.get("room_id") == "bagno1"]
    history.append({"role": "user", "content": _LAYING_SAID, "room_id": "bagno1"})
    rooms = [room for room in ROOMS if room.room_id == "bagno1"]
    with _project(rooms=rooms, files=[], history=history, analyses={"Bagno": analysis}, **specs) as mocks:
        await _quote()
    quote, request = mocks["saved"].await_args.args[2:4]
    return {item.sku: item.qty for item in quote.items}, list(request.ai_warnings), mocks["store"].written


async def _draft_after_the_chat(condition: str, **specs: Any) -> tuple[dict[str, float], list[str], dict[str, Any]]:
    """`_draft` for a laying the client said in the chat: its checks for the team."""
    lines, warnings, written = await _draft(condition, words=_LAYING_SAID, **specs)
    return lines, [w.message for w in warnings if w.kind == "admin_check"], written


async def test_choices_nobody_said_are_left_to_the_default() -> None:
    lines, warnings, written = await _draft("if_sopra_esistente", "if_parquet")

    assert lines["DEM-002"] == 10 and lines["PAV-001"] == 10 and "PAV-002" not in lines
    assert len([w for w in warnings if w.kind == "choice_defaulted"]) == 2
    assert written["bagno1"].packages[0].conditions == []


async def test_a_choice_the_client_said_is_priced() -> None:
    lines, warnings, written = await _draft("if_sopra_esistente", words=_LAYING_SAID)

    assert "DEM-002" not in lines and lines["PAV-001"] == 10
    assert written["bagno1"].packages[0].conditions == ["if_sopra_esistente"]
    [laying_left] = [w for w in warnings if w.kind == "choice_defaulted"]  # the material only
    assert "PAV-004" in laying_left.message or "gres" in laying_left.message.lower()


async def test_the_lines_follow_the_card_not_the_chat() -> None:
    lines, checks, written = await _draft_after_the_chat(
        "if_sopra_esistente", specs={"bagno1": _stored("togliere")}
    )

    assert lines["DEM-002"] == 10 and lines["PAV-004"] == 10
    [check] = [message for message in checks if "la nuova analisi indica" in message]
    assert 'confermato "Togliere il vecchio"' in check and '"Posare sopra"' in check
    assert written["bagno1"].packages[0].conditions == ["if_demolizione"]
    assert written["bagno1"].package_choices == _stored("togliere").package_choices
    assert check in [c.message for c in written["bagno1"].admin_checks]


async def test_a_choice_confirmed_during_the_analysis_wins() -> None:
    """Nothing chosen when the tool read; chosen on the card before it wrote."""
    lines, checks, written = await _draft_after_the_chat(
        "if_demolizione", specs={"bagno1": _stored()}, specs_at_save={"bagno1": _stored("sopra")}
    )

    assert "DEM-002" not in lines and lines["PAV-001"] == 10
    assert any('confermato "Posare sopra"' in message for message in checks)
    assert written["bagno1"].packages[0].conditions == ["if_sopra_esistente"]


async def test_a_late_confirmation_updates_the_lines() -> None:
    """Chosen after the spec was written, before the draft was saved."""
    lines, checks, _ = await _draft_after_the_chat("if_demolizione", specs_at_draft={"bagno1": _stored("sopra")})

    assert "DEM-002" not in lines and lines["PAV-001"] == 10
    assert any('confermato "Posare sopra"' in message for message in checks)


async def test_choices_of_a_chat_without_rooms_are_named_to_the_team() -> None:
    _, checks, _ = await _draft_after_the_chat("if_demolizione", specs={CHAT_SPEC_KEY: _stored("sopra")})

    [note] = [message for message in checks if "non assegnate" in message]
    assert "Posa del pavimento: Posare sopra" in note


async def test_walls_read_from_the_photo_are_priced_and_told_to_the_team() -> None:
    analysis = InsightAnalysis(
        summary="Pareti della cucina", completeness_score=0.9,
        measures=[SpecMeasure(name="mq_pareti", value=40, source="declared")],
        packages=[PackageChoice(
            assembly_id="ASM-PARETI-BIANCHE", conditions=["if_rasatura_zl"],
            condition_sources=[ConditionSource(condition="if_rasatura_zl", source="photo")],
        )],
    )
    history = [m for m in HISTORY if m.get("room_id") == "cucina1"]
    rooms = [room for room in ROOMS if room.room_id == "cucina1"]
    files = [f for f in FILES if f["roomId"] == "cucina1" and f["type"] == "image"]
    with _project(rooms=rooms, files=files, history=history, analyses={"Cucina": analysis}) as mocks:
        await _quote()
    quote, request = mocks["saved"].await_args.args[2:4]

    assert "MUR-008" in {item.sku for item in quote.items}
    assert any("ricavato dalla foto, non detto dal cliente" in w.message for w in request.ai_warnings)
    assert mocks["store"].written["cucina1"].packages[0].from_photo == ["if_rasatura_zl"]


async def test_a_change_without_a_source_over_a_stored_choice_is_told_to_the_team() -> None:
    """Said long ago and stored; the model now gives the other one and no source: it is not
    applied, and it may be a change the client did ask for."""
    stored = RoomInterventionSpec(
        measures=[StoredMeasure(name="mq", value=10, source="declared")],
        packages=[StoredPackage(assembly_id="ASM-PAVIMENTO", conditions=["if_sopra_esistente"])],
        library_version="3.2.0", generated_at=NOW,
    )
    _, warnings, written = await _draft("if_demolizione", specs={"bagno1": stored})

    [note] = [w.message for w in warnings if "senza le parole del cliente" in w.message]
    assert note.startswith("Posa del pavimento: la nuova analisi indica «Togliere il vecchio»")
    assert note in [c.message for c in written["bagno1"].admin_checks]
    assert written["bagno1"].packages[0].conditions == ["if_sopra_esistente"]


async def test_a_default_nobody_said_over_nothing_stored_adds_no_note() -> None:
    _, warnings, _ = await _draft("if_sopra_esistente", "if_parquet")

    assert not [w for w in warnings if "senza le parole del cliente" in w.message]
