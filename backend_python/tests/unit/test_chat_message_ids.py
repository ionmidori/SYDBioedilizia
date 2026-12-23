"""The id of a chat message: its format in the request, and what a repeated id does to the saved row."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from main import ChatRequest
from pydantic import ValidationError
from src.db import transactions
from src.repositories import conversation_repository
from src.repositories.conversation_repository import ConversationRepository
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

_SESSION = "chat-1"
_ID = "aB3dE5gH7jK9mN1p"  # an AI SDK id: 16 letters and digits
_NOW = datetime(2026, 12, 23, tzinfo=UTC)
_PHOTOS = {"images": ["https://storage/foto.jpg"], "videos": []}


# ─── Format in the request ───────────────────────────────────────────────────

def _request(*ids: str | None) -> ChatRequest:
    messages = [{"role": "user", "content": "ciao", **({} if i is None else {"id": i})} for i in ids]
    return ChatRequest.model_validate({"sessionId": _SESSION, "messages": messages})


@pytest.mark.parametrize(
    "message_id",
    [
        None,
        _ID,
        "0f8fad5bd9cb469fa16570867728950e",  # uuid4().hex, the backend's own ids
        "m_7c9e6679-7425-40de-944b-e07fc1f90ae7_aB3dE5gH7jK9mN1p",  # copied from a merged chat
        "a" * 128,
    ],
)
def test_the_ids_in_use_are_accepted(message_id: str | None) -> None:
    assert _request(message_id).messages[-1].id == message_id


@pytest.mark.parametrize("message_id", ["", "a/b", "a b", "a.b", "è", "abc\n", "__all__", "a" * 129])
def test_an_id_out_of_format_is_refused(message_id: str) -> None:
    with pytest.raises(ValidationError):
        _request(message_id)


def test_an_old_id_in_the_history_does_not_block_the_chat() -> None:
    """Only the last message is saved: the others are context."""
    assert _request("vecchio.id", _ID).messages[-1].id == _ID


# ─── What is saved ───────────────────────────────────────────────────────────

@pytest.fixture
def txns(monkeypatch: pytest.MonkeyPatch) -> list[FakeTransaction]:
    opened: list[FakeTransaction] = []

    async def transact(db: FakeDb, body: Any) -> Any:
        opened.append(FakeTransaction(db))
        return await body(opened[-1])

    monkeypatch.setattr(transactions, "run_transaction", transact)
    return opened


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch, txns: list[FakeTransaction]) -> FakeDb:
    fake = FakeDb()
    fake.put("sessions", _SESSION, {"userId": "u1", "messageCount": 1})
    monkeypatch.setattr(conversation_repository, "get_async_firestore_client", lambda: fake)
    return fake


def _rows(db: FakeDb) -> dict[str, dict[str, Any]]:
    return {path[-1]: data for path, data in db.docs.items() if path[:-1] == ("sessions", _SESSION, "messages")}


def _message_count(db: FakeDb) -> int:
    return (db.get_data("sessions", _SESSION) or {})["messageCount"]


async def _save_user(content: str = "ciao", **kwargs: Any) -> None:
    saved = await ConversationRepository().save_message(
        _SESSION, "user", content, message_id=_ID, timestamp=_NOW, is_guest=False, **kwargs
    )
    assert saved is True


async def test_a_new_user_message_keeps_its_id(db: FakeDb, txns: list[FakeTransaction]) -> None:
    await _save_user()

    assert _rows(db)[_ID]["content"] == "ciao"
    assert _message_count(db) == 2
    # Looked up in the transaction that writes it: two requests at once cannot both find it free.
    assert txns[0].reads == [("sessions", _SESSION, "messages", _ID)]


@pytest.mark.parametrize(
    "saved_row",
    [
        {"role": "assistant", "content": "ciao"},
        {"role": "tool", "content": "ciao", "tool_call_id": "c1"},
        {"role": "user", "content": "ciao", "archived": True},
        {"role": "user", "content": "un altro testo"},
        {"role": "user", "content": "ciao", "attachments": {"images": ["https://storage/altra.jpg"], "videos": []}},
    ],
    ids=["assistant", "tool", "archived", "other-text", "other-photos"],
)
async def test_a_different_saved_row_stays_as_it_is(db: FakeDb, saved_row: dict[str, Any]) -> None:
    db.put("sessions", _SESSION, "messages", _ID, saved_row)

    await _save_user(attachments=_PHOTOS)

    rows = _rows(db)
    assert rows.pop(_ID) == saved_row
    [new_row] = rows.values()
    assert (new_row["role"], new_row["content"], new_row["attachments"]) == ("user", "ciao", _PHOTOS)
    assert _message_count(db) == 2


async def test_the_same_message_sent_again_is_one_row_with_the_new_room(db: FakeDb) -> None:
    await _save_user(room_id="bagno")
    await _save_user(room_id="cucina")

    rows = _rows(db)
    assert list(rows) == [_ID]
    assert rows[_ID]["metadata"]["room_id"] == "cucina"
    assert _message_count(db) == 2


@pytest.mark.parametrize("order", [(_PHOTOS, None), (None, _PHOTOS)], ids=["retry-last", "retry-first"])
async def test_the_same_message_sent_again_keeps_its_photos(db: FakeDb, order: tuple[Any, Any]) -> None:
    """The client's retry carries the text, not the attachments. Rows are written when a
    stream ends, so the retry may be saved before the message it repeats."""
    for attachments in order:
        await _save_user(attachments=attachments)

    rows = _rows(db)
    assert list(rows) == [_ID]
    assert rows[_ID]["attachments"] == _PHOTOS
    assert _message_count(db) == 2


async def test_an_assistant_row_is_written_under_its_id_as_before(db: FakeDb, txns: list[FakeTransaction]) -> None:
    db.put("sessions", _SESSION, "messages", "reply-1", {"role": "assistant", "content": "prima"})

    await ConversationRepository().save_message(
        _SESSION, "assistant", "dopo", message_id="reply-1", timestamp=_NOW, is_guest=False
    )

    assert _rows(db)["reply-1"]["content"] == "dopo"
    assert _message_count(db) == 2
    assert txns == []
