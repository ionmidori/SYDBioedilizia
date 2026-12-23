"""The room an untagged user message talks about (src/services/room_mentions.py)."""
import pytest
from src.schemas.room import DEFAULT_ROOM_ID, RoomSchema
from src.services.room_mentions import (
    lists_photos_of_several_rooms,
    message_rooms,
    messages_naming_one_room,
    room_named_by,
)
from src.utils.datetime_utils import utc_now


def _room(room_id: str, label: str, room_type: str) -> RoomSchema:
    now = utc_now()
    return RoomSchema(room_id=room_id, label=label, room_type=room_type, created_at=now, updated_at=now)


ROOMS = [
    _room(DEFAULT_ROOM_ID, "Generale", "altro"),
    _room("b1", "Bagno", "bagno"),
    _room("b2", "Bagno ospiti", "bagno"),
    _room("c1", "Cucina di Anna", "cucina"),
    _room("s1", "Studio", "altro"),
]


def _named(text: str, role: str = "user") -> dict[str, list]:
    return messages_naming_one_room([{"role": role, "content": text}], ROOMS)


@pytest.mark.parametrize(("text", "room_id"), [
    ("Il bagno ospiti è 4 mq", "b2"),
    ("In cucina il pavimento è 12 mq", "c1"),
    ("Lo studio va tinteggiato", "s1"),
])
def test_one_named_room(text, room_id):
    assert list(_named(text)) == [room_id]


@pytest.mark.parametrize("text", [
    "Ristrutturo bagno e cucina",           # a bathroom (which?) and the kitchen
    "Il bagno ospiti e lo studio",          # two rooms
    "Il corridoio è da rifare",             # no room of the project
    "Rifacciamo tutto in generale",         # "Generale" is not a room to name
])
def test_no_single_room(text):
    assert _named(text) == {}


def test_a_word_containing_a_room_name_is_not_the_room():
    assert list(_named("Bagnomaria in cucina")) == ["c1"]


def test_with_two_rooms_of_a_type_the_bare_type_names_neither():
    """Two bathrooms: "il secondo bagno" may be either, no guess."""
    assert _named("Il secondo bagno è piccolo") == {}


def test_with_one_room_of_a_type_the_type_names_it():
    rooms = [_room("b1", "Bagno padronale", "bagno"), _room("c1", "Cucina", "cucina")]
    assert list(messages_naming_one_room([{"role": "user", "content": "BAGNO: 8 metri quadri"}], rooms)) == ["b1"]


def test_only_the_client_s_messages_count():
    assert _named("Il bagno risulta di 5 mq", role="assistant") == {}


@pytest.mark.parametrize("text", [
    "Tutta la casa è 90 mq, bagno compreso", "L'intero appartamento è 90 mq, bagno incluso",
])
def test_a_whole_home_message_stays_project_wide(text):
    rooms = [_room("b1", "Bagno", "bagno"), _room("c1", "Cucina", "cucina")]
    assert messages_naming_one_room([{"role": "user", "content": text}], rooms) == {}


def test_home_as_a_place_does_not_hide_the_room():
    """ "il bagno di casa" is still the bathroom: only the whole home is project-wide."""
    rooms = [_room("b1", "Bagno", "bagno"), _room("c1", "Cucina", "cucina")]
    assert list(messages_naming_one_room([{"role": "user", "content": "il bagno di casa è 8 mq"}], rooms)) == ["b1"]


@pytest.mark.parametrize(("text", "room_id"), [
    ("il bagno ospiti è 4 mq", "b2"),
    ("Il secondo bagno è piccolo", None),   # two bathrooms: neither
    ("Tutta la casa è 90 mq, cucina compresa", None),
    ("", None),
])
def test_room_named_by_one_text(text, room_id):
    assert room_named_by(text, ROOMS) == room_id


def test_a_message_goes_to_the_one_room_it_names_whatever_room_it_was_sent_from():
    """Sent from Generale or from another room, "lo studio è 11 mq" is the study's."""
    messages = [
        {"role": "user", "content": "lo studio è 11 mq", "room_id": DEFAULT_ROOM_ID},
        {"role": "user", "content": "in cucina il top in quarzo", "room_id": "s1"},
        {"role": "user", "content": "il bagno ospiti è 4 mq"},
    ]
    assert list(message_rooms(messages, ROOMS).values()) == ["s1", "c1", "b2"]


def test_a_message_naming_no_single_room_keeps_the_room_it_was_sent_from():
    messages = [
        {"role": "user", "content": "va tinteggiato tutto", "room_id": "s1"},
        {"role": "user", "content": "bagno e cucina da rifare", "room_id": DEFAULT_ROOM_ID},
        {"role": "assistant", "content": "Il bagno è 5 mq", "room_id": "c1"},
        {"role": "user", "content": "ok"},
    ]
    assert list(message_rooms(messages, ROOMS).values()) == ["s1", DEFAULT_ROOM_ID, "c1", None]


@pytest.mark.parametrize(("reply", "several"), [
    ("**Soggiorno**\n- Foto 1: parquet\n- Foto 2: finestra\n\n**Bagno**\n- Foto 3: vasca\n\nÈ giusto?", True),
    ("Ecco le foto:\n\nSoggiorno:\nFoto 1: parquet\n\nBagno:\nVideo 2: vasca", True),
    ("**Bagno**\n- Foto 1: vasca\n- Foto 2: lavabo\n\nÈ giusto?", False),
    ("Passiamo al Bagno.\n\nDalla foto 1 vedo una vasca, in cucina il top.", False),
    ("", False),
])
def test_a_reply_that_lists_photos_of_several_rooms(reply, several):
    assert lists_photos_of_several_rooms(reply) is several
