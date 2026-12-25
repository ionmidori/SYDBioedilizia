"""
The rooms the photos of a chat message are filed in: what "Voglio ridipingere" sent
with two photos is about, when its words name no room.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from src.schemas.room import RoomSchema
from src.tools.room_tools import room_of
from src.utils.download import session_media_path


def rooms_by_media_path(files: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    """The room id of each project file by its Storage path (None: filed in no room)."""
    return {
        path: room_of(file) for file in files
        if isinstance(path := (file.get("metadata") or {}).get("storage_path"), str)
    }


def rooms_of_media(
    refs: Sequence[str], room_by_path: Mapping[str, str | None], rooms: Sequence[RoomSchema], session_id: str
) -> list[RoomSchema]:
    """The rooms among `rooms` that the media `refs` of one message are filed in, each once.
    Empty when one of them is in none (unfiled, in "Generale", in a cleared room): the
    works may be about that one, and a room is never guessed."""
    by_id = {room.room_id: room for room in rooms}
    found: dict[str, RoomSchema] = {}
    for ref in refs:
        room = by_id.get(room_by_path.get(session_media_path(ref, session_id) or "") or "")
        if room is None:
            return []
        found[room.room_id] = room
    return list(found.values())
