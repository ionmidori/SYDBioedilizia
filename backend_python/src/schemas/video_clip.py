"""The part of an attached video the client chose in the chat.

Golden Sync: ``VideoClip`` in ``web_client/types/media.ts``.
"""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Far beyond any video that fits the upload limit: only bounds the number.
_MAX_OFFSET_SECONDS = 24 * 60 * 60


class VideoClip(BaseModel):
    """`start_seconds` is included, `end_seconds` is not (as in Gemini's `VideoMetadata`)."""

    model_config = ConfigDict(populate_by_name=True, frozen=True)

    file_uri: str = Field(..., alias="fileUri", max_length=2048)
    start_seconds: float = Field(..., alias="startSeconds", ge=0, le=_MAX_OFFSET_SECONDS, allow_inf_nan=False)
    end_seconds: float = Field(..., alias="endSeconds", gt=0, le=_MAX_OFFSET_SECONDS, allow_inf_nan=False)

    @model_validator(mode="after")
    def _end_after_start(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("endSeconds must be after startSeconds")
        return self
