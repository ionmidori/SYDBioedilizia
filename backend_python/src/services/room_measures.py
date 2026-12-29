"""
Whether the client already gave a room's main measures: then its photo is not worth
a model call. Read by the quote and by the photo reading of a room.
"""
from src.schemas.room import RoomSchema
from src.services.intervention_expansion import MAIN_MEASURES, brief_measures, main_measures_covered

# What the client gave, as the spec stores it: the card's confirmation, the chat, the room brief, a calculation.
_CLIENT_SOURCES = frozenset({"confirmed", "declared", "brief", "calculated"})


def measures_covered(room: RoomSchema) -> bool:
    """The room's main measures are given by the client (its spec and brief): no need to read its photo."""
    # A cleared room starts again: what the client confirmed before the clear does not count.
    spec = room.intervention_spec if room.cleared_at is None else None
    given = {m.name for m in spec.measures if m.source in _CLIENT_SOURCES and m.value > 0} if spec else set()
    given |= brief_measures(room.brief)
    missing = spec.missing_measures if spec is not None else list(MAIN_MEASURES)
    return main_measures_covered(missing, given)
