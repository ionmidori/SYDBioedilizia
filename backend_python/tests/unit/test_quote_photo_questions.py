"""The quote asks about the windows only the photo shows, once, after the draft is saved (1.1-bis)."""
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from src.schemas.room import RoomSchema
from src.services.insight_engine import InsightAnalysis, InsightEngineError
from src.services.photo_doubts import PhotoQuestion
from src.services.photo_question_store import OpenPhotoQuestion, StoredPhotoQuestions
from src.services.quote_carry_over import CurrentQuote
from src.services.quote_drafts import DraftSaveOutcome, DraftSaveResult, QuoteStatusView
from src.tools import quote_tools
from src.tools.quote_rounds import answer_messages
from src.vision.measure_room import PhotoWindow, RoomMeasurements
from tests.unit.test_quote_no_change import HOME_QUOTED, NO_KITCHEN_WORK, REMOVE, _line, _with
from tests.unit.test_quote_no_change import _room as _quoted_room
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
    photo: RoomMeasurements = THREE_SEEN, settle: Any = _ask_all, waiting: StoredPhotoQuestions | None = None,
    rooms: list[RoomSchema] | None = None, engine: AsyncMock | None = None,
) -> Iterator[dict[str, Any]]:
    """A home with one room, "Camera", whose photo shows `photo`. `waiting`: the questions open."""
    store = AsyncMock(side_effect=settle)
    with _project(
        rooms=rooms or [GENERALE, CAMERA], files=[_file("f_camera", "camera1")], history=history or [ASKS_WINDOWS],
        analyses={"Camera": analysis or _windows(), "Generale": ANALYSES["Generale"]}, engine=engine,
    ) as mocks, \
         patch.object(quote_tools, "read_photo_questions", AsyncMock(return_value=waiting or StoredPhotoQuestions())), \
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


WAITS_FOR_YOU = (
    "Appena mi rispondi trovi qui sotto la scheda con il riepilogo: se è tutto giusto, premi «Invia richiesta». "
    "La richiesta parte solo allora."
)


# Measures the client gave: nothing to complete on the card.
ALL_DECLARED = [
    {"name": name, "value": value, "source": "declared"}
    for name, value in (("mq", 14), ("mq_pareti", 40), ("ml_perimetro", 15))
]


async def test_with_a_question_the_reply_does_not_point_to_a_card_below() -> None:
    with _camera(_windows(measures=ALL_DECLARED)):
        reply = await _quote()

    assert "nella scheda qui sotto" not in reply.lower()
    assert f"\n\n{WAITS_FOR_YOU}\n\n" in reply and reply.endswith(QUESTION)


async def test_without_a_question_the_reply_is_the_one_of_today() -> None:
    with _camera(_windows(measures=ALL_DECLARED), settle=lambda *_, **__: []):
        reply = await _quote()

    assert "Appena mi rispondi" not in reply
    assert reply.endswith(
        "\n\nTrovi il riepilogo nella scheda qui sotto: controllalo e, se è tutto giusto, premi «Invia richiesta». "
        "La richiesta parte solo allora."
        "\n\nNon mi hai detto quante sono le finestre: per ora ne calcolo 1. "
        "Puoi completare il dato nella scheda qui sotto."
    )


async def test_with_a_question_the_measures_to_complete_are_still_named() -> None:
    with _camera():  # the room's measures come from the photo: the card asks to confirm them
        reply = await _quote()

    assert "nella scheda qui sotto" not in reply.lower()
    assert (
        "Appena mi rispondi trovi qui sotto la scheda: completa le voci segnate «Da completare», "
        "poi premi «Invia richiesta» per inviarla." in reply
    )
    assert reply.endswith(QUESTION)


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


# ── The answer ────────────────────────────────────────────────────────────────

WAITING = StoredPhotoQuestions(
    open=[OpenPhotoQuestion(section_key="camera1", key="camera1:finestra:count", text=QUESTION)],
    asked=["camera1:finestra:count"],
)
REGISTERED = "Ho registrato la tua richiesta di preventivo, non ancora inviata."
CAMERA_QUOTED = CurrentQuote(
    items=[_line("INF-FIN-003", "camera1", 1.4)], rooms=[_quoted_room("camera1", "Camera")], manual_work=[], version=1,
)


def _answered(words: str, **fields: Any) -> list[dict[str, Any]]:
    """The chat after a registration that asked the question, then the client's `words`."""
    return [
        ASKS_WINDOWS,
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "suggest_quote_items"}]},
        {"role": "tool", "tool_call_id": "c1", "content": REGISTERED},
        {"role": "assistant", "content": f"{REGISTERED}\n\n{QUESTION}"},
        {"role": "user", "content": words, **fields},
    ]


@contextmanager
def _after_the_question(
    words: str = "tutte", *, waiting: StoredPhotoQuestions = WAITING, verdict: str = "NO_CHANGE",
    status: str = "draft", **camera: Any,
) -> Iterator[dict[str, Any]]:
    """`verdict`: what the change check would answer. `status`: of the stored quote."""
    check = AsyncMock(return_value=quote_tools.QuoteChange[verdict])
    scope = AsyncMock()
    stored = QuoteStatusView(
        status=status, delivery_status=None, quote_number="PRV-2026-0042", version=1, sent_before=status == "sent",
    )
    with _camera(history=_answered(words), waiting=waiting, **camera) as mocks, \
         patch.object(quote_tools, "read_current_quote", AsyncMock(return_value=CAMERA_QUOTED)), \
         patch.object(quote_tools, "asks_quote_change", check), \
         patch.object(quote_tools, "classify_room_scope", scope), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=stored)):
        yield {**mocks, "check": check, "scope": scope}


def _camera_context(analyze: AsyncMock) -> str:
    return next(
        c.args[0][0]["content"] for c in analyze.await_args_list
        if "Stanza da quotare: Camera (" in c.args[0][0]["content"]
    )


async def test_a_short_answer_is_analysed_without_the_change_check() -> None:
    with _after_the_question() as mocks:
        await _quote()

    mocks["check"].assert_not_awaited()
    mocks["analyze"].assert_awaited()


async def test_question_and_answer_reach_the_room_together() -> None:
    with _after_the_question() as mocks:
        await _quote()

    talk = _camera_context(mocks["analyze"]).split("## Conversazione della stanza Camera")[1]
    talk = talk.split("## Contesto generale")[0]
    assert QUESTION in talk and "USER: tutte" in talk
    mocks["scope"].assert_not_awaited()


async def test_an_answer_naming_another_room_is_routed_as_today() -> None:
    living = _room("salotto1", "Salotto", "soggiorno")
    analyses_of = AsyncMock(return_value=_windows())
    with _after_the_question("anche in salotto", rooms=[GENERALE, CAMERA, living], engine=analyses_of) as mocks:
        await _quote()

    assert "anche in salotto" not in _camera_context(mocks["analyze"]).split("## Contesto generale")[0]


async def test_a_failed_analysis_keeps_the_question_open() -> None:
    broken = AsyncMock(side_effect=InsightEngineError("down"))
    with _after_the_question(engine=broken) as mocks:
        await _quote()

    mocks["settle"].assert_not_awaited()


async def test_without_an_open_question_the_check_still_runs() -> None:
    with _after_the_question(waiting=StoredPhotoQuestions()) as mocks:
        reply = await _quote()

    mocks["check"].assert_awaited_once()
    mocks["analyze"].assert_not_awaited()
    assert "già nel preventivo" in reply


async def test_a_quote_with_the_team_still_runs_the_check() -> None:
    """A question left open when the request was sent must not let every message reach the team."""
    with _after_the_question() as mocks, \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM)):
        await _quote()

    mocks["check"].assert_awaited_once()
    mocks["analyze"].assert_not_awaited()


def test_the_answer_comes_with_what_syd_wrote() -> None:
    history = _answered("tutte")

    assert answer_messages(history, failed=()) == [history[-2], history[-1]]


@pytest.mark.parametrize("history", [
    _answered("quanto durano i lavori?"),
    _answered("tutte", attachments={"images": ["a.jpg"]}),
    _answered("tutte", photos=["a.jpg"]),
    [*_answered("quanto durano i lavori?"), {"role": "user", "content": "comunque tutte"}],
    [*_answered("x")[:-1], {"role": "assistant", "content": "Quanti metri quadri è il bagno?"},
     {"role": "user", "content": "6 mq"}],
    [{"role": "user", "content": "tutte"}],
], ids=["a_question", "with_an_attachment", "with_a_photo", "not_the_first_message", "another_question_since",
        "no_reply_at_all"])
def test_anything_else_is_no_answer(history: list[dict[str, Any]]) -> None:
    assert answer_messages(history, failed=()) == []


# ── Number and size never given ───────────────────────────────────────────────

UNKNOWN = {"completeness_score": 0.5, "missing_info": ["Quante finestre sono e quanto sono grandi?"]}
ONE_COUNTED = "Non mi hai detto quante sono le finestre: per ora ne calcolo 1."


async def test_missing_window_data_never_holds_the_quote() -> None:
    with _camera(_windows(**UNKNOWN)) as mocks:
        reply = await _quote()

    mocks["saved"].assert_awaited_once()
    assert "quanto sono grandi" not in reply


async def test_a_change_for_the_team_is_staged_without_window_data() -> None:
    stage = AsyncMock(return_value=RELAYED)
    with _camera(_windows(**UNKNOWN)), \
         patch.object(quote_tools, "read_quote_status", AsyncMock(return_value=WITH_THE_TEAM)), \
         patch.object(quote_tools, "stage_proposal", stage):
        reply = await _quote()

    stage.assert_awaited_once()
    assert reply.endswith(f"\n\n{ONE_COUNTED} Se me lo scrivi, aggiorno la richiesta.")


async def test_another_missing_detail_still_gates() -> None:
    floor = "Quanti metri quadri misura il pavimento?"
    with _camera(_windows(completeness_score=0.5, missing_info=[floor])) as mocks:
        reply = await _quote()

    mocks["saved"].assert_not_awaited()
    assert floor in reply


async def test_the_reply_says_one_standard_window() -> None:
    with _camera(photo=_photo()):
        unseen = await _quote()
    with _camera():
        seen = await _quote()

    assert unseen.endswith(
        "\n\nNon mi hai indicato numero e misure delle finestre: per ora calcolo 1 finestra di misura standard. "
        "Puoi completare il dato nella scheda qui sotto."
    )
    assert seen.endswith(f"\n\n{ONE_COUNTED}\n\n{QUESTION}")


async def test_a_question_left_open_on_a_sent_quote_still_runs_the_check() -> None:
    """Sent unanswered: the next message is not the answer, and must not open a revision by itself."""
    with _after_the_question(status="sent") as mocks:
        await _quote()

    mocks["check"].assert_awaited_once()
    mocks["analyze"].assert_not_awaited()


@pytest.mark.parametrize("words", ["quanto durano i lavori?", "grazie"])
async def test_another_message_with_an_open_question_runs_the_check(words: str) -> None:
    with _after_the_question(words) as mocks:
        await _quote()

    mocks["check"].assert_awaited_once()
    mocks["analyze"].assert_not_awaited()


async def test_a_section_the_card_does_not_show_is_asked_in_words() -> None:
    with _camera(settle=lambda *_, **__: []), patch.object(quote_tools, "_save_spec", AsyncMock(return_value=None)):
        silent = await _quote()
    with _camera(), patch.object(quote_tools, "_save_spec", AsyncMock(return_value=None)):
        asked = await _quote()

    assert f"{ONE_COUNTED} Se me lo scrivi, aggiorno la richiesta." in silent
    assert asked.endswith(f"{ONE_COUNTED}\n\n{QUESTION}")  # the question already asks for it
