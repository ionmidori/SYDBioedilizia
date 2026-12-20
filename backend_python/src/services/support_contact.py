"""How to reach SYD, for messages that refuse something to the client."""
from __future__ import annotations

from src.services.company_info_service import CompanyInfoService


def contact_line() -> str:
    """'Per aiuto contatta SYD Bioedilizia: <phone> · <email>.' from the company info."""
    identity = CompanyInfoService.snapshot().identity
    return f"Per aiuto contatta {identity.name}: {identity.phone} · {identity.email}."


def with_contact(reason: str) -> str:
    """A refusal reason followed by the contact line."""
    return f"{reason} {contact_line()}"
