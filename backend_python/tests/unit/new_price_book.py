"""The bundled price book with the new codes of the technician's answers (L3), for tests."""
from typing import Any

from src.services import price_book
from src.services.price_book_update import load_update


def new_book() -> list[dict[str, Any]]:
    """The old codes stay until the script retires them."""
    return [*price_book.seed_items(),
            *(n.item.model_dump(exclude_none=True) for n in load_update().new_items)]
