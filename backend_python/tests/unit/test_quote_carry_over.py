"""The sections of the current quote that a new AI draft must keep (src/services/quote_carry_over.py)."""

from decimal import Decimal

from src.schemas.quote import ManualWorkItem, QuoteItem, QuoteRoom
from src.services.quote_carry_over import (
    LEGACY_CHECK,
    LEGACY_SECTION_ID,
    LEGACY_SECTION_LABEL,
    NOTHING_CARRIED,
    CurrentQuote,
    sections_to_carry,
)


def _item(sku: str, room_id: str | None, *, unit_price: float = 10.0, manual_override: bool = False) -> QuoteItem:
    return QuoteItem(
        sku=sku,
        description=f"Voce {sku}",
        unit="cad",
        qty=1,
        unit_price=unit_price,
        total=Decimal(str(unit_price)).quantize(Decimal("0.01")),
        manual_override=manual_override,
        room_id=room_id,
    )


def _room(room_id: str, label: str) -> QuoteRoom:
    return QuoteRoom(room_id=room_id, room_label=label, room_type="altro")


def _current(items: list[QuoteItem], rooms: list[QuoteRoom] | None = None,
             manual_work: list[ManualWorkItem] | None = None) -> CurrentQuote:
    return CurrentQuote(items=items, rooms=rooms or [], manual_work=manual_work or [])


def _carry(current: CurrentQuote | None, new: set[str], *, live: set[str] | None = None,
           archived: set[str] | None = None, keep_archived: bool = False, rest_of_home_quoted: bool = False):
    return sections_to_carry(
        current, new, live or set(), archived or set(),
        keep_archived=keep_archived, rest_of_home_quoted=rest_of_home_quoted,
    )


def test_nothing_when_no_current_quote() -> None:
    assert _carry(None, {"cucina"}) is NOTHING_CARRIED


def test_everything_when_new_draft_replaces_no_section() -> None:
    current = _current([_item("B", "bagno")], [_room("bagno", "Bagno")])

    assert _carry(current, set(), live={"bagno"}).items == current.items


def test_legacy_lines_go_to_richiesta_precedente() -> None:
    current = _current([_item("A", None), _item("B", None)])

    r = _carry(current, {"4cc", "generale"}, live={"4cc"})

    assert [i.room_id for i in r.items] == [LEGACY_SECTION_ID] * 2
    assert [(s.room_id, s.room_label, s.room_type) for s in r.rooms] == [
        (LEGACY_SECTION_ID, LEGACY_SECTION_LABEL, "altro")
    ]
    assert r.rooms[0].room_label == "Richiesta precedente"
    assert len(r.warnings) == 1
    assert r.warnings[0].kind == "admin_check"
    assert r.warnings[0].message == LEGACY_CHECK
    assert r.warnings[0].room_id == LEGACY_SECTION_ID


def test_legacy_lines_not_carried_when_rest_of_home_was_quoted() -> None:
    current = _current([_item("A", None), _item("B", None)])

    assert _carry(current, {"4cc", "generale"}, live={"4cc"}, rest_of_home_quoted=True).empty


def test_untouched_room_section_is_carried_with_its_prices() -> None:
    original = _item("B", "bagno", unit_price=99, manual_override=True)
    current = _current([original, _item("C", "cucina")], [_room("bagno", "Bagno"), _room("cucina", "Cucina")])

    r = _carry(current, {"cucina"}, live={"bagno", "cucina"})

    assert r.items == [original]
    assert [s.room_id for s in r.rooms] == ["bagno"]
    assert r.warnings == []


def test_analysed_section_is_replaced_not_carried() -> None:
    current = _current([_item("C", "cucina")], [_room("cucina", "Cucina")])

    assert _carry(current, {"cucina"}, live={"cucina"}).empty


def test_archived_room_kept_only_for_the_team() -> None:
    current = _current([_item("K", "camera")], [_room("camera", "Camera")])

    team = _carry(current, {"cucina"}, live={"camera", "cucina"}, archived={"camera"}, keep_archived=True)
    client = _carry(current, {"cucina"}, live={"camera", "cucina"}, archived={"camera"}, keep_archived=False)

    assert [i.sku for i in team.items] == ["K"]
    assert client.empty


def test_section_of_a_deleted_room_is_not_carried() -> None:
    current = _current([_item("S", "soggiorno")], [_room("soggiorno", "Soggiorno")])

    assert _carry(current, {"cucina"}, live={"cucina"}).empty


def test_generale_carried_only_when_the_new_draft_has_none() -> None:
    current = _current([_item("G", "generale")], [_room("generale", "Generale")])

    assert [i.sku for i in _carry(current, {"cucina"}, live={"cucina"}).items] == ["G"]
    assert _carry(current, {"cucina", "generale"}, live={"cucina"}).empty


def test_manual_work_follows_its_section() -> None:
    legacy = ManualWorkItem(work="Rimozione sanitari", room_id=None, origin="client_request")
    analysed = ManualWorkItem(work="Cappa", room_id="cucina", origin="client_request")
    current = _current([_item("A", None)], manual_work=[legacy, analysed])

    r = _carry(current, {"cucina"}, live={"cucina"})

    assert [(m.work, m.room_id) for m in r.manual_work] == [("Rimozione sanitari", LEGACY_SECTION_ID)]


def test_carried_legacy_section_is_dropped_when_rest_of_home_is_quoted_later() -> None:
    """Second request: the bathroom now quoted in Generale; the old legacy section would double it."""
    current = _current([_item("A", LEGACY_SECTION_ID)], [_room(LEGACY_SECTION_ID, LEGACY_SECTION_LABEL)])

    assert _carry(current, {"cucina", "generale"}, live={"cucina"}, rest_of_home_quoted=True).empty
    assert [i.sku for i in _carry(current, {"cucina"}, live={"cucina"}).items] == ["A"]


def test_team_lines_in_generale_are_kept_beside_the_new_generale() -> None:
    team = _item("ADMIN", "generale", unit_price=40, manual_override=True)
    current = _current([team, _item("AI", "generale")], [_room("generale", "Generale")])

    r = _carry(current, {"cucina", "generale"}, live={"cucina"})

    assert r.items == [team]
    assert r.rooms == []  # the new draft has its own "Generale" section
