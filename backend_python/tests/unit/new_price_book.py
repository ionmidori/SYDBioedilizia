"""The price books of card L4, for tests: the bundled one and the one before it."""
from typing import Any

from src.services import price_book
from src.services.price_book_update import load_update


def new_book() -> list[dict[str, Any]]:
    """The new codes beside the old ones, which stay until the script retires them."""
    return price_book.seed_items()


def old_book() -> list[dict[str, Any]]:
    """The price book before card L4, as an admin still has it saved."""
    update = load_update()
    new = {n.item.sku for n in update.new_items}
    was = {c.sku: c.was.model_dump(exclude_unset=True) for c in update.price_changes}
    return [{**item, **was.get(item["sku"], {})} for item in price_book.seed_items() if item["sku"] not in new]
