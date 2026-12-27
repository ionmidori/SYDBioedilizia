"""The room sheet (card-recap flow, PR C): what the client sees of one room.

`GET /api/projects/{id}/rooms/{room_id}/sheet`, registered owners only. Built by the
backend from the rooms, the specs and the quote: the specs and the photo estimates
are backend-only (`repositories/room_private.py`), the client sees what this sheet
says of them. No amount ever: the works carry no price, the estimate only its precision.

**Golden Sync**: mirrored by the zod schemas in `web_client/types/room-sheet.ts`.
"""
from pydantic import BaseModel, ConfigDict, Field

from src.schemas.confirmation import SectionState
from src.schemas.room import RoomBrief, RoomType


class RoomSheetRoom(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room_id: str
    label: str
    room_type: RoomType
    summary: str | None
    brief: RoomBrief
    # The client cleared the room's chat (`RoomSchema.cleared_at`): it is out of the summary.
    archived: bool


class RoomWork(BaseModel):
    """A line of the quote for the room, in words: no price, quantity or reasoning."""
    model_config = ConfigDict(extra="forbid")

    description: str
    # Always blank (quantities are the team's): kept for the pages already open,
    # whose strict schema asks for them.
    qty: float = Field(default=0, ge=0)
    unit: str = ""


class RoomSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room: RoomSheetRoom
    # The room's section of the summary (`ConfirmationState`); None when it has no spec yet.
    section: SectionState | None
    works: list[RoomWork]
    # The client can still change the quote (none yet, or a draft): the section can be edited.
    editable: bool
    # Precision of the estimate (0-100); None without a draft or a range.
    precision: int | None
