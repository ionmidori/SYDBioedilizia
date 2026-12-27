"""Containers and trips that take away a volume of debris (L4). Pure: no I/O, no price book."""
from dataclasses import dataclass
from decimal import Decimal

from src.core.money import line_total, sum_amounts, whole_units


@dataclass(frozen=True)
class DebrisMix:
    containers: int
    trips: int


def cheapest_mix(
    volume_mc: Decimal,
    *,
    container_price: Decimal,
    container_mc: Decimal,
    trip_price: Decimal | None,
    trip_mc: Decimal,
    slack_mc: Decimal = Decimal(0),
) -> DebrisMix:
    """The cheapest containers and trips that take `volume_mc` away; at the same price, the one
    with fewer trips. No `trip_price`: containers only. `slack_mc`: the volume the rounding of
    the summed lines may have added, not worth a trip."""
    all_containers = max(1, whole_units(volume_mc / container_mc))
    if trip_price is None:
        return DebrisMix(all_containers, 0)
    mixes: list[DebrisMix] = []
    for containers in range(all_containers + 1):
        left = volume_mc - slack_mc - containers * container_mc
        trips = whole_units(left / trip_mc) if left > 0 else 0
        mixes.append(DebrisMix(containers, max(trips, 0 if containers else 1)))
    return min(mixes, key=lambda mix: (
        sum_amounts((line_total(mix.containers, container_price), line_total(mix.trips, trip_price))), mix.trips,
    ))
