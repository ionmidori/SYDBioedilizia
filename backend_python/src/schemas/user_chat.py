"""The user's chats (Phase 139; one chat = one quote). Golden Sync: web_client/types/user-chat.ts."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserChatResponse(BaseModel):
    """GET /api/me/chat, and what a new or opened chat answers: the id of the signed-in user's chat."""

    model_config = ConfigDict(extra="forbid")

    chat_id: str
    # A new, empty chat was created by this call.
    created: bool


class NewChatRequest(BaseModel):
    """POST /api/me/chats."""

    model_config = ConfigDict(extra="forbid")

    # The chat the client is showing: a second click or device never leaves the new one.
    from_chat_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")


class UserChatListItem(BaseModel):
    """One of the user's chats."""

    model_config = ConfigDict(extra="forbid")

    chat_id: str
    title: str
    updated_at: datetime  # the last activity
    active: bool  # the one the user is in; the others open with a click
    quote_number: str | None = None
    # As the client sees it; "deleted": the chat cannot be opened again.
    quote_status: str | None = None


class UserChatList(BaseModel):
    """GET /api/me/chats: latest activity first."""

    model_config = ConfigDict(extra="forbid")

    chats: list[UserChatListItem]
