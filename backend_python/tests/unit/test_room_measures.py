"""When the client has already given a room's measures (`services/room_measures.py`):
the quote and the photo reading then leave the photo alone."""
from src.schemas.intervention_spec import RoomInterventionSpec, StoredMeasure
from src.schemas.room import RoomSchema
from src.services.room_measures import measures_covered
from src.utils.datetime_utils import utc_now


def _room(source: str, **changes) -> RoomSchema:
    now = utc_now()
    spec = RoomInterventionSpec(library_version="1", generated_at=now, measures=[
        StoredMeasure(name="mq", value=6, source=source),
        StoredMeasure(name="mq_pareti", value=22, source=source),
    ])
    return RoomSchema(
        room_id="r_bagno", label="Bagno", room_type="bagno", created_at=now, updated_at=now,
        intervention_spec=spec, **changes,
    )


def test_floor_and_walls_from_the_client_are_covered():
    assert measures_covered(_room("confirmed")) is True


def test_measures_from_the_photo_alone_are_not_covered():
    assert measures_covered(_room("photo")) is False


def test_a_cleared_room_starts_again():
    assert measures_covered(_room("confirmed", cleared_at=utc_now())) is False
