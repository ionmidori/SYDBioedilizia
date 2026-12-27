"""The room sheet (card-recap flow, PR C): one room as the client sees it.

Built from the confirmation view (rooms and specs, the same logic as the card) and
the client's view of the quote (the sent copy while the team revises it). Only the
work of each line leaves, in words: no price, quantity, reasoning or price-book
code. Ownership is the route's job; never logs the project id (for guests it is an
access token).
"""
import asyncio
from typing import Any

from src.core.exceptions import RoomNotFoundError
from src.db.firebase_client import get_async_firestore_client
from src.schemas.room_sheet import RoomSheet, RoomSheetRoom, RoomWork
from src.services.client_quote_summary import describe
from src.services.client_quote_view import client_view_source
from src.services.confirmation_service import confirmation_view
from src.services.quote_drafts import quote_doc_ref


async def _client_items(project_id: str) -> list[dict[str, Any]]:
    """The lines of the quote as the client is served them; none without a quote."""
    db = get_async_firestore_client()
    snap = await quote_doc_ref(db, project_id).get()
    data: dict[str, Any] = (snap.to_dict() or {}) if snap.exists else {}
    if not snap.exists or data.get("status") == "deleted":
        return []
    source = await client_view_source(db, project_id, data)
    return [item for item in source.get("items") or [] if isinstance(item, dict)]


async def room_sheet(project_id: str, room_id: str) -> RoomSheet:
    """The sheet of `room_id`; RoomNotFoundError (404) when it is not a room of the project."""
    (state, rooms), items = await asyncio.gather(confirmation_view(project_id), _client_items(project_id))
    room = next((r for r in rooms if r.room_id == room_id), None)
    if room is None:
        raise RoomNotFoundError(project_id, room_id)
    return RoomSheet(
        room=RoomSheetRoom(
            room_id=room.room_id,
            label=room.label,
            room_type=room.room_type,
            summary=room.summary,
            brief=room.brief,
            archived=room.cleared_at is not None,
        ),
        section=next((s for s in state.sections if s.section_key == room_id), None),
        works=[
            RoomWork(description=describe(item))
            for item in items
            if item.get("room_id") == room_id
        ],
        editable=state.editable,
        precision=state.precision,
    )
