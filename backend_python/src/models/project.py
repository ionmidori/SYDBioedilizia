"""
Project entity models for Dashboard.

This module defines the Pydantic models for the "Project" concept,
which is an extension of the existing Firestore "sessions" collection.
"""
from __future__ import annotations

from datetime import UTC, datetime
from datetime import datetime as _datetime_type
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_serializer, field_validator
from src.schemas.room import ROOM_ID_PATTERN


class ProjectStatus(StrEnum):
    """Status values for a renovation project."""
    DRAFT = "draft"
    ANALYZING = "analyzing"
    QUOTED = "quoted"
    RENDERING = "rendering"
    COMPLETED = "completed"

    @classmethod
    def _missing_(cls, value):
        return cls.DRAFT


class PropertyType(StrEnum):
    """Property type classification for construction projects."""
    APARTMENT = "apartment"
    VILLA = "villa"
    COMMERCIAL = "commercial"


class Address(BaseModel):
    """Address structure for construction site location."""
    street: str = Field(..., min_length=1, max_length=200, description="Street address")
    city: str = Field(..., min_length=1, max_length=100, description="City name")
    zip: str = Field(..., min_length=1, max_length=20, description="Postal code")

    model_config = ConfigDict(extra="forbid", from_attributes=True, use_enum_values=True)


class ProjectDetails(BaseModel):
    """
    Comprehensive construction site details, as saved.
    This serves as the Single Source of Truth for AI context.
    The size limits are on `ProjectDetailsUpdate`: details saved before them stay readable.
    `budget_cap` is missing in a chat that took the house data from the one before.
    """
    id: str = Field(..., description="Project session_id reference")
    footage_sqm: float = Field(..., gt=0, le=100000, description="Square meters of property")
    property_type: PropertyType = Field(..., description="Type of property")
    address: Address = Field(..., description="Construction site address")
    budget_cap: float | None = Field(None, gt=0, description="Maximum budget in EUR")
    technical_notes: str | None = Field(None, max_length=1000, description="Additional technical notes")
    renovation_constraints: list[str] = Field(default_factory=list, description="List of renovation constraints")

    model_config = ConfigDict(extra="forbid", from_attributes=True, use_enum_values=True)


class ProjectDetailsUpdate(ProjectDetails):
    """Body of `PATCH /api/projects/{id}/details`.

    **Golden Sync**: same limits as `projectDetailsSchema` in
    `web_client/lib/validation/project-details-schema.ts`."""
    id: str = Field(..., max_length=128, description="Project session_id reference")
    budget_cap: float = Field(
        ..., gt=0, le=100_000_000, allow_inf_nan=False, description="Maximum budget in EUR"
    )
    renovation_constraints: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list, max_length=50, description="List of renovation constraints"
    )


# Title of a chat the backend creates; the user does not name it (Phase 139:
# one chat per user, the house). Kept for the admin and the projection.
DEFAULT_CHAT_TITLE = "Nuovo Progetto"


class ProjectDocument(BaseModel):
    """
    Full project document as stored in Firestore.
    Maps to the `sessions` collection schema.
    """
    title: str = Field(default=DEFAULT_CHAT_TITLE, max_length=100, description="Project display name")
    session_id: str = Field(..., description="Firestore document ID")
    user_id: str = Field(..., description="Owner Firebase UID or guest_* prefix")
    status: ProjectStatus = Field(default=ProjectStatus.DRAFT)
    thumbnail_url: str | None = Field(None, description="First uploaded image URL")
    original_image_url: str | None = Field(None, description="Source image URL for transformation")
    message_count: int = Field(default=0)
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last activity timestamp")
    construction_details: ProjectDetails | None = Field(None, description="Construction site details")

    @field_serializer('updated_at', 'created_at')
    def serialize_datetime_fields(self, dt: _datetime_type, _info) -> str:
        """Serialize datetime to UTC ISO 8601 with Z suffix.

        Naive datetimes are treated as UTC per the Firestore SDK contract.
        Output is always compatible with Zod .datetime({ offset: true }).
        """
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.isoformat().replace("+00:00", "Z")

    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class ProjectFileMetadata(BaseModel):
    """Metadata for an uploaded project file."""
    model_config = {"extra": "forbid"}
    # Holds the file's name (useFileUpload.ts): spaces, accents and dots are normal.
    file_id: str = Field(..., min_length=1, max_length=300, description="Unique file ID (used as document ID)")
    # The name is in the URL too, percent-encoded: up to 9 characters for each of its own.
    url: str = Field(..., max_length=4096, description="Download URL")
    name: str = Field(..., max_length=255, description="Original file name")
    type: str = Field(..., max_length=100, description="File type (e.g. image, document, video)")
    size: int = Field(..., ge=0, description="File size in bytes")
    storage_path: str | None = Field(
        None, max_length=512, description="Object path in the bucket (projects/{id}/uploads/...)"
    )
    room_id: str | None = Field(None, pattern=ROOM_ID_PATTERN, description="Room the file belongs to")

    @field_validator("file_id")
    @classmethod
    def _names_a_document(cls, value: str) -> str:
        """Firestore's rules for a document id."""
        reserved = value in (".", "..") or (value.startswith("__") and value.endswith("__"))
        if reserved or "/" in value:
            raise ValueError("Invalid file id")
        return value

