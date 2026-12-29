"""Windows and French windows of a quote unit: one row per group of equal openings.

The model and the client give sides, count and opening; the square metres are
computed by the code, never stored here.
"""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

WindowKind = Literal["finestra", "porta_finestra"]
WindowOpening = Literal["battente", "scorrevole"]
# Where a size or a count comes from: the card, the chat, the photo or the code's reserve.
WindowSource = Literal["confirmed", "declared", "photo", "reserve"]
WINDOWS_MAX = 10  # rows of one quote unit
WINDOW_COUNT_MAX = 50  # equal windows of one row
WindowSide = Annotated[float, Field(ge=0.2, le=6)]
WindowCount = Annotated[int, Field(ge=1, le=WINDOW_COUNT_MAX)]


class WindowRow(BaseModel):
    """A group of equal windows. None: not said."""
    model_config = ConfigDict(extra="forbid")

    kind: WindowKind
    count: WindowCount
    width_m: WindowSide | None = None
    height_m: WindowSide | None = None
    opening: WindowOpening | None = None

    @model_validator(mode="after")
    def _both_sides_or_neither(self) -> Self:
        if (self.width_m is None) != (self.height_m is None):
            raise ValueError("a window has both sides or neither")
        return self


class StoredWindow(WindowRow):
    """A row as the quote used it, with the source of its size and of its count."""

    size_source: WindowSource
    count_source: WindowSource
