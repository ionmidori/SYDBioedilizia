"""The price book changes of the technician's answers (card L3, plan 000.2).

The data is src/data/price_book_update.json: the new codes, the confirmed prices and which new
code takes the place of which old one. scripts/update_price_book.py publishes it; the quote reads
the replacements, so that a correction of the team on an old code holds for the new one.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.price_book import PriceBookItem

UPDATE_PATH = Path(__file__).resolve().parent.parent / "data" / "price_book_update.json"


class PriceFields(BaseModel):
    """The fields a change sets; the ones not written stay, `null` empties one."""

    model_config = ConfigDict(extra="forbid")

    unit_price: float | None = None
    range_min: float | None = None
    range_max: float | None = None
    description: str | None = None
    unit: str | None = None


class NewItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: PriceBookItem
    replaces: tuple[str, ...] = ()


class PriceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str
    was: PriceFields
    now: PriceFields


class PriceBookUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = ""
    new_items: list[NewItem] = Field(..., min_length=1)
    price_changes: list[PriceChange]
    # Old codes the update takes out of the price book, with the values they had.
    retired: dict[str, PriceFields]


@cache
def load_update() -> PriceBookUpdate:
    """The validated data, read once. It ships with the code (a test pins it), so a missing
    or invalid file is a deploy error, not a runtime case."""
    return PriceBookUpdate.model_validate_json(UPDATE_PATH.read_text(encoding="utf-8"))


@cache
def _successors() -> Mapping[str, frozenset[str]]:
    found: dict[str, set[str]] = {}
    for new in load_update().new_items:
        for old in new.replaces:
            found.setdefault(old, set()).add(new.item.sku)
    return {old: frozenset(skus) for old, skus in found.items()}


def successors(sku: str, *, in_room: bool = True) -> frozenset[str]:
    """The codes that take the place of `sku`; empty when none does. A code still in use (the
    water point: only the kitchen has its own) is replaced within a room: a list of the whole
    home (`in_room` False) does not say which room its line was for."""
    if not in_room and sku not in load_update().retired:
        return frozenset()
    return _successors().get(sku, frozenset())
