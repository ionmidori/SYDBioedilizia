"""The building the works are in: floor and lift (L5 PR 6).

Stored as `sessions/{id}.siteDetails`, apart from `ProjectDetails`, which needs an
address. Server-only: the client and the team read the fields through `QuoteRequest`.
"""
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Floor = Annotated[int, Field(ge=-2, le=60)]  # 0 = ground floor


class SiteDetails(BaseModel):
    """What the chat said about the building. None: not said.

    A home on two floors keeps the lower one in `floor_number`. With `floors_to_check`
    two floors were said but not that the home has both: the first said comes first.
    With `lift_to_check` the rooms gave opposite answers and `has_elevator` kept its value.
    """
    # A later release adds fields (L6): an older one still reads what it knows.
    model_config = ConfigDict(extra="ignore")

    floor_number: Floor | None = None
    second_floor: Floor | None = None
    has_elevator: bool | None = None
    floors_to_check: bool = False
    lift_to_check: bool = False

    @property
    def floors(self) -> tuple[int, ...]:
        return tuple(floor for floor in (self.floor_number, self.second_floor) if floor is not None)

    @model_validator(mode="after")
    def _two_distinct_floors_lowest_first(self) -> Self:
        floors = list(dict.fromkeys(self.floors))
        self.floors_to_check = self.floors_to_check and len(floors) == 2
        if not self.floors_to_check:
            floors.sort()
        self.floor_number = floors[0] if floors else None
        self.second_floor = floors[1] if len(floors) == 2 else None
        return self
