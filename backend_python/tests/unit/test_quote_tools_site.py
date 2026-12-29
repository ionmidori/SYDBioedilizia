"""L5 PR 6: the floor and the lift the analysis read are kept with the house and reach the
team's checks with the draft, without ever changing or stopping it."""
from collections.abc import Sequence
from typing import Any
from unittest.mock import AsyncMock, patch

from src.schemas.quote import QuoteFinancials
from src.schemas.site_details import SiteDetails
from src.services.insight_engine import InsightAnalysis
from src.services.quote_drafts import QuoteStatusView
from src.services.quote_followup import ProposalStaged
from src.services.site_details import merged_site
from src.tools import quote_tools
from tests.unit.test_room_quote import ANALYSES, _project, _quote

WINDOW = {"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": 1.4}


def _analyses(bagno: dict[str, Any] | None = None, cucina: dict[str, Any] | None = None) -> dict[str, InsightAnalysis]:
    return {
        room: InsightAnalysis.model_validate(ANALYSES[room].model_dump() | (said or {}))
        for room, said in (("Bagno", bagno), ("Cucina", cucina))
    }


class _House:
    """`remember_site` on a house kept in memory."""

    def __init__(self) -> None:
        self.site = SiteDetails()

    async def remember(self, db: Any, project_id: str, said: Sequence[SiteDetails]) -> SiteDetails:
        self.site = merged_site(self.site, said)
        return self.site


async def _draft(analyses: dict[str, InsightAnalysis], house: _House | None = None) -> tuple[QuoteFinancials, list[str]]:
    with _project(analyses=analyses) as mocks, \
         patch.object(quote_tools, "remember_site", (house or _House()).remember):
        await _quote()
    quote, request = mocks["saved"].await_args.args[2:4]
    return quote.financials, [w.message for w in request.ai_warnings if w.kind == "site_check"]


async def test_an_unknown_floor_never_stops_the_draft():
    _, checks = await _draft(ANALYSES)

    assert checks == []


async def test_two_rooms_with_different_floors_warn():
    house = _House()

    _, checks = await _draft(_analyses({"floor_number": 4}, {"floor_number": 3}), house)

    assert checks == ["Il cliente ha indicato 4° piano e 3° piano: casa su due piani o correzione, da verificare"]
    assert house.site.floor_number == 4


async def test_a_home_on_two_floors_is_no_contradiction():
    house = _House()

    _, checks = await _draft(_analyses({"floor_number": 4}, {"floor_number": 5, "second_floor": 4}), house)

    assert checks == []
    assert (house.site.floor_number, house.site.second_floor) == (4, 5)


async def test_the_total_does_not_change_with_the_floor():
    said = {"floor_number": 4, "has_elevator": False}

    unknown, _ = await _draft(ANALYSES)
    known, _ = await _draft(_analyses(said, said))

    assert known == unknown


async def test_the_floor_reaches_the_team_with_the_windows():
    bagno = {"floor_number": 4, "has_elevator": False, "windows": [WINDOW],
             "packages": [{"assembly_id": "ASM-INFISSI"}]}

    _, checks = await _draft(_analyses(bagno))

    assert checks == ["Infissi al 4° piano, senza ascensore: verificare trasporto e montaggio"]


async def test_a_change_for_the_team_carries_the_floor_check():
    team_has_it = QuoteStatusView(
        status="pending_review", delivery_status="none", quote_number="PRV-2026-0042",
        version=1, sent_before=False, precision=None, empty=False, priced_sections=(),
    )
    stage = AsyncMock(return_value=ProposalStaged("pending_review", "PRV-2026-0042"))
    analyses = _analyses({"floor_number": 4}, {"floor_number": 3})
    with _project(analyses=analyses) as mocks, \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=team_has_it)), \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=None)), \
         patch.object(quote_tools, "stage_proposal", stage), \
         patch.object(quote_tools, "remember_site", _House().remember):
        await _quote()

    mocks["saved"].assert_not_awaited()
    warnings = stage.await_args.kwargs["proposal"].built.ai_warnings
    assert any(w.kind == "site_check" for w in warnings)
