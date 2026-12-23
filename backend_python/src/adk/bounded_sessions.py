"""
In-memory ADK sessions that bound the photos and PDFs they keep.

ADK stores a message with the bytes of its photos and PDFs, and a session stays
in memory after its last turn. All the sessions of an instance together keep at
most `max_media_bytes` of them: past it the oldest leave, and the model reads
their label (`[Foto id · Stanza]`) and a note that they are gone.

- `HeldMedia` knows which stored messages still carry media and empties the oldest.
- `BoundedInMemorySessionService` tells it what ADK stores and deletes.
"""
import logging
from collections import deque
from dataclasses import dataclass
from typing import NamedTuple, override

from google.adk.events import Event
from google.adk.sessions import InMemorySessionService, Session
from google.genai import types

logger = logging.getLogger(__name__)

# The prompts say a photo follows its label: without this the model could describe
# one it no longer receives.
RELEASED_MEDIA_NOTE = (
    "\n[Le foto e i documenti di questo messaggio non sono più visibili. Non descriverne il contenuto oltre a "
    "quanto già scritto in chat: se serve rivederli, chiedi al cliente di rimandarli.]\n"
)


class ChatKey(NamedTuple):
    app_name: str
    user_id: str
    session_id: str


@dataclass(frozen=True)
class _Entry:
    chat: ChatKey
    event: Event
    size: int


def _media_size(event: Event) -> int:
    parts = (event.content.parts if event.content else None) or []
    return sum(len(part.inline_data.data or b"") for part in parts if part.inline_data)


def _drop_media(event: Event) -> None:
    """Text and labels stay; videos too, being references without bytes."""
    if event.content and event.content.parts:
        kept = [part for part in event.content.parts if not part.inline_data]
        event.content.parts = [*kept, types.Part(text=RELEASED_MEDIA_NOTE)]


class HeldMedia:
    """The stored messages that carry media, oldest first, within `max_bytes`."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._entries: deque[_Entry] = deque()
        self._total = 0

    def add(self, chat: ChatKey, event: Event) -> None:
        """Count a message just stored; it is never the one emptied."""
        size = _media_size(event)
        if not size:
            return
        self._entries.append(_Entry(chat, event, size))
        self._total += size
        self._release_oldest()

    def forget(self, chat: ChatKey) -> None:
        """The chat was deleted: its media no longer count."""
        self._entries = deque(entry for entry in self._entries if entry.chat != chat)
        self._total = sum(entry.size for entry in self._entries)

    def _release_oldest(self) -> None:
        released = 0
        while self._total > self._max_bytes and len(self._entries) > 1:
            oldest = self._entries.popleft()
            _drop_media(oldest.event)
            self._total -= oldest.size
            released += oldest.size
        if released:
            logger.info(
                "[ADK] Oldest chat media released from memory",
                extra={"event": "held_media_released", "released_bytes": released, "held_bytes": self._total},
            )


class BoundedInMemorySessionService(InMemorySessionService):
    """`InMemorySessionService` with a limit on the media of all its sessions.

    The limit is applied when a message is stored, so it holds however the turn
    ends. A running turn works on its own copy of the session and keeps its media;
    only a run started again (refused video, lost session) reads the stored one.
    """

    def __init__(self, max_media_bytes: int) -> None:
        super().__init__()
        self._held_media = HeldMedia(max_media_bytes)

    @override
    async def append_event(self, session: Session, event: Event) -> Event:
        appended = await super().append_event(session=session, event=event)
        if not event.partial:  # ADK does not store partial events
            chat = ChatKey(session.app_name, session.user_id, session.id)
            self._held_media.add(chat, self._last_stored_event(chat))
        return appended

    @override
    async def delete_session(self, *, app_name: str, user_id: str, session_id: str) -> None:
        await super().delete_session(app_name=app_name, user_id=user_id, session_id=session_id)
        self._held_media.forget(ChatKey(app_name, user_id, session_id))

    def _last_stored_event(self, chat: ChatKey) -> Event:
        """The service's own copy, not the caller's: that one belongs to the turn."""
        return self.sessions[chat.app_name][chat.user_id][chat.session_id].events[-1]
