"""The client's own data read through the API: the files of a project and the chat history."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ProjectFileRead(BaseModel):
    """One file of the project, with a link signed for this answer."""

    model_config = ConfigDict(extra="forbid")

    id: str
    type: str
    name: str
    # None: not a media of this project, or the link could not be signed now.
    url: str | None
    url_expires_at: datetime | None
    size: int | None
    uploaded_at: datetime | None
    room_id: str | None


class ProjectFilesResponse(BaseModel):
    """GET /api/projects/{session_id}/files, newest first."""

    model_config = ConfigDict(extra="forbid")

    files: list[ProjectFileRead]
    # The project has older files than the ones listed.
    truncated: bool


class ChatMessageAttachments(BaseModel):
    """Media sent with a message: links signed for this answer where the file is of this chat."""

    model_config = ConfigDict(extra="forbid")

    images: list[str]
    videos: list[str]
    documents: list[str]


class ChatMessageMetadata(BaseModel):
    """The one stored metadata the client reads."""

    model_config = ConfigDict(extra="forbid")

    room_id: str | None


class ChatHistoryMessage(BaseModel):
    """One stored message of the chat."""

    model_config = ConfigDict(extra="forbid")

    id: str
    role: str
    content: str
    timestamp: datetime | None
    # As stored: the client reads the same shape from Firestore.
    tool_calls: list[dict[str, object]] | None
    tool_call_id: str | None
    attachments: ChatMessageAttachments | None
    metadata: ChatMessageMetadata


class ChatHistoryResponse(BaseModel):
    """GET /api/projects/{session_id}/messages: the newest ones, oldest first."""

    model_config = ConfigDict(extra="forbid")

    messages: list[ChatHistoryMessage]
