from typing import Any

from pydantic import BaseModel, Field


class UserSession(BaseModel):
    """
    Strict typing for authenticated user sessions.
    Replaces loose dicts from jwt_handler.
    """
    model_config = {"extra": "forbid"}
    uid: str
    email: str | None = None
    is_authenticated: bool = False
    is_anonymous: bool = False # 🔥 Added for Guest Mode
    is_debug_user: bool = False
    claims: dict[str, Any] = Field(default_factory=dict)
    # Trust tier set by the App Check middleware (src/core/trust_tiers.py);
    # None when App Check is not enforced.
    app_check_tier: str | None = None

    @property
    def is_guest(self) -> bool:
        """No registered account: Firebase anonymous sign-in or no verified identity.

        Guests get the restricted assistant flow and ephemeral (30-day) sessions.
        """
        return self.is_anonymous or not self.is_authenticated
