"""Pydantic response schemas for speech-to-text voice dictation.

Golden Sync: must remain 1:1 with ``web_client/types/transcription.ts``
(verified by ``npm run contract:diff``).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TranscriptionResponse(BaseModel):
    """Result returned by ``POST /api/transcribe``."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., description="Transcribed Italian text (empty string if audio was silent).")
    duration_ms: int = Field(..., ge=0, description="Server-side transcription latency in milliseconds.")
    language: str = Field(..., description="BCP-47 language code used for transcription (e.g. 'it-IT').")
