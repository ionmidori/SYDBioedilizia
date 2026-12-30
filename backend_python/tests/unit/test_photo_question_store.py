"""The photo questions of a project (`private_data/photo_questions`): asked once, 2 at a time."""
from datetime import UTC, datetime
from typing import Any

import pytest
from google.api_core.exceptions import Aborted, ServiceUnavailable
from src.db.projects.constants import FROZEN_AT
from src.services import photo_question_store as store
from src.services.photo_doubts import PhotoQuestion
from src.services.window_measures import DoubtReason, WindowDoubt
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

PID = "chat-123"
PATH = ("projects", PID, "private_data", "photo_questions")
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


@pytest.fixture
def transactions(monkeypatch: pytest.MonkeyPatch) -> list[FakeTransaction]:
    """Each transaction the store ran, on the FakeDb."""
    ran: list[FakeTransaction] = []

    async def run(db: FakeDb, body: Any) -> Any:
        ran.append(FakeTransaction(db))
        return await body(ran[-1])

    monkeypatch.setattr(store, "_transact", run)
    return ran


def _question(section: str = "camera1", kind: str = "finestra") -> PhotoQuestion:
    reason = DoubtReason.COUNT if kind == "finestra" else DoubtReason.KIND
    return PhotoQuestion(section, section.title(), WindowDoubt(kind, reason, shown=3, counted=1))  # type: ignore[arg-type]


async def _settle(db: FakeDb, *questions: PhotoQuestion) -> list[str]:
    return [q.key for q in await store.settle_photo_questions(db, PID, questions, now=NOW)]


async def _open(db: FakeDb) -> list[str]:
    return [q.key for q in (await store.read_photo_questions(db, PID)).open]


async def test_a_question_is_asked_once(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()

    assert await _settle(db, _question()) == ["camera1:finestra:count"]
    assert await _open(db) == ["camera1:finestra:count"]

    assert await _settle(db, _question()) == []
    assert await _open(db) == []


async def test_what_is_open_keeps_its_section_and_text(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    await _settle(db, _question())

    [saved] = (await store.read_photo_questions(db, PID)).open

    assert (saved.section_key, saved.text) == ("camera1", _question().text)
    assert (await store.read_photo_questions(db, PID)).asked_at == NOW


async def test_at_most_two_and_the_third_waits(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    three = [_question(), _question("cucina1"), _question("bagno1")]

    assert await _settle(db, *three) == ["camera1:finestra:count", "cucina1:finestra:count"]
    assert await _settle(db, *three) == ["bagno1:finestra:count"]


async def test_nothing_to_ask_writes_nothing(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()

    assert await _settle(db) == []

    assert transactions[-1].writes == []
    assert db.get_data(*PATH) is None


async def test_a_failed_write_asks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def contention(db: Any, body: Any) -> Any:
        raise Aborted("contention")

    monkeypatch.setattr(store, "_transact", contention)

    assert await _settle(FakeDb(), _question()) == []


async def test_a_frozen_chat_is_not_written(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    db.put("projects", PID, {FROZEN_AT: NOW})

    assert await _settle(db, _question()) == []
    await store.close_photo_questions(db, PID, forget=True)

    assert db.get_data(*PATH) is None
    assert all(tx.writes == [] for tx in transactions)


async def test_closing_a_room_leaves_the_others(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    await _settle(db, _question(), _question("cucina1"))

    await store.close_photo_questions(db, PID, section_key="camera1")

    assert await _open(db) == ["cucina1:finestra:count"]
    assert await _settle(db, _question()) == []  # closed, still asked


async def test_forget_allows_asking_again(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    await _settle(db, _question(), _question("cucina1"))

    await store.close_photo_questions(db, PID, section_key="camera1", forget=True)
    assert await _open(db) == ["cucina1:finestra:count"]
    assert await _settle(db, _question()) == ["camera1:finestra:count"]

    await store.close_photo_questions(db, PID, forget=True)
    assert await _settle(db, _question("cucina1")) == ["cucina1:finestra:count"]


async def test_closing_where_nothing_was_asked_writes_nothing(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()

    await store.close_photo_questions(db, PID, section_key="camera1", forget=True)

    assert transactions[-1].writes == []


async def test_an_unreadable_document_reads_as_empty(transactions: list[FakeTransaction]) -> None:
    db = FakeDb()
    db.put(*PATH, {"open": "not a list"})

    assert await store.read_photo_questions(db, PID) == store.StoredPhotoQuestions()
    assert await _settle(db, _question()) == ["camera1:finestra:count"]


async def test_a_failed_read_is_empty_and_never_raises() -> None:
    class Down:
        def collection(self, name: str) -> Any:
            raise ServiceUnavailable("down")

    assert await store.read_photo_questions(Down(), PID) == store.StoredPhotoQuestions()
