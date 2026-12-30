"""The quote asks about the windows only the photo shows, once, after the draft is saved (1.1-bis)."""
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from src.services.insight_engine import InsightAnalysis
from src.services.photo_doubts import PhotoQuestion
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult
from src.tools import quote_tools
from src.vision.measure_room import PhotoWindow, RoomMeasurements
from tests.unit.test_quote_no_change import HOME_QUOTED, NO_KITCHEN_WORK, REMOVE, _with
from tests.unit.test_quote_relay_proposal import RELAYED, WITH_THE_TEAM
from tests.unit.test_room_quote import ANALYSES, ROOMS, _file, _project, _quote, _room

pytestmark = pytest.mark.usefixtures("price_book_with_old_codes")

GENERALE = ROOMS[0]
CAMERA = _room("camera1", "Camera", "camera")
QUESTION = "In Camera vedo 3 finestre: le cambiamo tutte o una sola?"
ASKS_WINDOWS = {"role": "user", "content": "Vorrei cambiare le finestre della camera", "room_id": "camera1"}


def _windows(**fields: Any) -> InsightAnalysis:
    return InsightAnalysis.model_validate({
        "summary": "Finestre nuove in camera", "completeness_score": 0.9,
        "packages": [{"assembly_id": "ASM-INFISSI", "conditions": []}], **fields,
    })


def _photo(*windows: PhotoWindow) -> RoomMeasurements:
    return RoomMeasurements(
        room_type="camera", estimated_floor_mq=14, estimated_walls_mq=40, estimated_ceiling_mq=14,
        estimated_perimeter_ml=15, confidence_score=0.8, windows=list(windows),
    )


THREE_SEEN = _photo(PhotoWindow(kind="finestra", count=3, width_m=1.2, height_m=1.4))


def _ask_all(db: Any, project_id: str, candidates: list[PhotoQuestion], *, now: Any) -> list[PhotoQuestion]:
    """The store, with nothing asked before."""
    return list(candidates)[:2]


@contextmanager
def _camera(
    analysis: InsightAnalysis | None = None, *, history: list[dict[str, Any]] | None = None,
    photo: RoomMeasurements = THREE_SEEN, settle: Any = _ask_all,
) -> Iterator[dict[str, Any]]:
    """A home with one room, "Camera", whose photo shows `photo`."""
    store = AsyncMock(side_effect=settle)
    with _project(
        rooms=[GENERALE, CAMERA], files=[_file("f_camera", "camera1")], history=history or [ASKS_WINDOWS],
        analyses={"Camera": analysis or _windows(), "Generale": ANALYSES["Generale"]},
    ) as mocks, \
         patch.object(quote_tools, "settle_photo_questions", store):
        mocks["measure"].return_value = quote_tools._Measurement("", photo)
        yield {**mocks, "settle": store}


def _lines(saved: AsyncMock) -> list[tuple[str, float]]:
    return [(item.sku, item.qty) for item in saved.await_args.args[2].items]


# ── The question ──────────────────────────────────────────────────────────────


async def test_the_draft_is_saved_and_the_question_closes_the_reply() -> None:
    with _camera() as mocks:
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert reply.endswith(f"\n\n{QUESTION}")


async def test_the_works_do_not_change_because_of_the_question() -> None:
    with _camera() as asked:
        await _quote()
    with _camera(settle=lambda *_, **__: []) as silent:
        reply = await _quote()

    assert QUESTION not in reply
    assert _lines(asked["saved"]) == _lines(silent["saved"])


async def test_the_reply_holds_no_amount() -> None:
    with _camera():
        reply = await _quote()

    assert "€" not in reply and "euro" not in reply.lower()


@pytest.mark.parametrize("from_the_start", [True, False], ids=["with_the_team", "taken_meanwhile"])
async def test_a_quote_with_the_team_asks_nothing(from_the_start: bool) -> None:
    with _camera() as mocks, \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM if from_the_start else None)), \
         patch.object(quote_tools, "stage_proposal", AsyncMock(return_value=RELAYED)):
        mocks["saved"].return_value = DraftSaveResult(DraftSaveOutcome.WITH_THE_TEAM, "in_review", "PRV-2026-0042", 5)
        await _quote()

    mocks["settle"].assert_not_awaited()


async def test_a_removal_closes_the_old_questions_and_asks_none() -> None:
    settle = AsyncMock(return_value=[])
    with _with(HOME_QUOTED, relay=False, analyses=NO_KITCHEN_WORK, **REMOVE), \
         patch.object(quote_tools, "settle_photo_questions", settle):
        reply = await _quote()

    assert reply.startswith("Ho tolto **Cucina**")
    assert settle.await_args.args[2] == []
