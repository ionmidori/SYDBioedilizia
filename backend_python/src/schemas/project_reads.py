"""The client's own data read through the API: the files of a project."""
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
