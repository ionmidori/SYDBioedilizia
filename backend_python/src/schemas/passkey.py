"""Passkeys as the profile shows them. Mirrored in web_client/types/passkey.ts."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PasskeySummary(BaseModel):
    """One passkey of the user, without its key material and counter."""
    model_config = ConfigDict(extra="forbid")

    id: str
    # None on passkeys registered before these fields existed.
    device_name: str | None = None
    created_at: datetime | None = None
    last_used_at: datetime | None = None


class PasskeyListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passkeys: list[PasskeySummary]
