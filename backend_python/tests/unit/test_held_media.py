"""Photos and PDFs kept by the in-memory ADK sessions after their turn: bounded for
the whole instance, the oldest leave first (src/adk/bounded_sessions.py)."""
import pytest
from google.adk.events import Event
from google.genai import types
from src.adk.bounded_sessions import RELEASED_MEDIA_NOTE, BoundedInMemorySessionService
from src.adk.session import get_session_service
from src.core.media_policy import MAX_HELD_MEDIA_BYTES, MAX_TURN_MEDIA_BYTES

APP = "syd_orchestrator"
LABEL = "\n[Foto f_1 · Bagno]\n"


@pytest.fixture
def service():
    return BoundedInMemorySessionService(max_media_bytes=100)


async def _open(service, chat: str):
    return await service.create_session(app_name=APP, user_id=f"user-{chat}", session_id=chat)


async def _get(service, chat: str):
    return await service.get_session(app_name=APP, user_id=f"user-{chat}", session_id=chat)


async def _send(service, session, *sizes: int, text: str = "ecco le foto") -> None:
    parts = [types.Part(text=text)]
    for size in sizes:
        parts += [
            types.Part(text=LABEL),
            types.Part(inline_data=types.Blob(mime_type="image/jpeg", data=b"x" * size)),
        ]
    await service.append_event(session, Event(author="user", content=types.Content(role="user", parts=parts)))


def _sizes(session) -> list[list[int]]:
    """Bytes of each media, message by message."""
    return [[len(p.inline_data.data) for p in e.content.parts if p.inline_data] for e in session.events]


def test_the_chat_uses_the_bounded_sessions():
    assert isinstance(get_session_service(), BoundedInMemorySessionService)


def test_the_limit_holds_more_than_one_full_turn():
    assert MAX_HELD_MEDIA_BYTES >= 2 * MAX_TURN_MEDIA_BYTES


async def test_media_within_the_limit_stay_in_the_session(service):
    chat = await _open(service, "a")
    await _send(service, chat, 60)
    await _send(service, chat, 40)
    assert _sizes(await _get(service, "a")) == [[60], [40]]


async def test_beyond_the_limit_the_oldest_media_leave_and_the_model_is_told(service):
    chat = await _open(service, "a")
    await _send(service, chat, 30, 30, text="prima")
    await _send(service, chat, 30)
    await _send(service, chat, 30)
    stored = await _get(service, "a")
    assert _sizes(stored) == [[], [30], [30]]
    assert [p.text for p in stored.events[0].content.parts] == ["prima", LABEL, LABEL, RELEASED_MEDIA_NOTE]


async def test_the_limit_is_shared_by_all_chats(service):
    await _send(service, await _open(service, "a"), 60)
    await _send(service, await _open(service, "b"), 60)
    assert _sizes(await _get(service, "a")) == [[]]
    assert _sizes(await _get(service, "b")) == [[60]]


async def test_the_message_just_stored_is_never_emptied(service):
    chat = await _open(service, "a")
    await _send(service, chat, 40)
    await _send(service, chat, 80, 80)
    assert _sizes(await _get(service, "a")) == [[], [80, 80]]


async def test_a_deleted_chat_gives_its_space_back(service):
    await _send(service, await _open(service, "a"), 40)
    await _send(service, await _open(service, "b"), 60)
    await service.delete_session(app_name=APP, user_id="user-b", session_id="b")
    await _send(service, await _open(service, "c"), 60)
    assert _sizes(await _get(service, "a")) == [[40]]


async def test_a_turn_in_progress_keeps_its_media(service):
    await _send(service, await _open(service, "a"), 60)
    in_progress = await _get(service, "a")
    await _send(service, await _open(service, "b"), 60)
    assert _sizes(in_progress) == [[60]]


async def test_a_message_without_media_is_stored_as_before(service):
    chat = await _open(service, "a")
    await service.append_event(chat, Event(author="user"))
    await _send(service, chat)
    assert len((await _get(service, "a")).events) == 2
