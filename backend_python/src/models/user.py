
from pydantic import BaseModel, ConfigDict


class RevokeSessionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revoked: bool
    message: str
