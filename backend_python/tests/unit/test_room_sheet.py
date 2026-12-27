"""PR C card-recap: the room sheet (`GET /api/projects/{id}/rooms/{room_id}/sheet`).

What the client sees of one room: its brief, its section of the summary, its works
without any price, the precision of the estimate. Never the spec or the photo estimate.
"""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.exceptions import RoomNotFoundError
from src.schemas.confirmation import ConfirmationState, MeasureState, SectionState
from src.schemas.internal import UserSession
from src.schemas.room import RoomBrief, RoomSchema
from src.schemas.room_sheet import RoomSheet
from src.services.client_quote_summary import PHRASES
from src.services.price_book import seed_items
from src.services.room_sheet_service import room_sheet
from tests.unit.firestore_fakes import FakeDb

PID = "proj1"
NOW = datetime(2026, 11, 28, tzinfo=UTC)
_ROUTER = "src.api.routes.projects_router"
_SERVICE = "src.services.room_sheet_service"


def _room(room_id: str, label: str, **extra: object) -> RoomSchema:
    return RoomSchema.model_validate({
        "room_id": room_id, "label": label, "room_type": "bagno", "created_at": NOW, "updated_at": NOW,
        "brief": RoomBrief(floor_mq=6, decisions=["doccia al posto della vasca"]).model_dump(), **extra,
    })


_SECTION = SectionState(
    section_key="bagno1", label="Bagno", pending=True,
    measures=[MeasureState(name="mq", label="Pavimento", value=None, source=None)], element_choices=[],
)
_STATE = ConfirmationState(sections=[_SECTION], editable=True, precision=70)
_ITEMS = [
    {"sku": "B1", "description": "Demolizione pavimento", "unit": "mq", "qty": 6, "unit_price": 20.0,
     "total": 120.0, "ai_reasoning": "mq * 1 con mq=6", "room_id": "bagno1"},
    {"sku": "C1", "description": "Piastrelle cucina", "unit": "mq", "qty": 12, "unit_price": 30.0,
     "total": 360.0, "room_id": "cucina1"},
]


@pytest.fixture()
def fake_db() -> FakeDb:
    fake = FakeDb()
    fake.put("projects", PID, {"userId": "owner"})
    fake.put("projects", "foreign", {"userId": "someone-else"})
    fake.put("projects", PID, "private_data", "quote", {"status": "draft", "items": _ITEMS})
    return fake


def _view(rooms: list[RoomSchema], state: ConfirmationState = _STATE):
    return patch(f"{_SERVICE}.confirmation_view", AsyncMock(return_value=(state, rooms)))


# ── Service ──────────────────────────────────────────────────────────────────


async def test_sheet_of_a_room(fake_db):
    rooms = [_room("bagno1", "Bagno", summary="Bagno da rifare")]
    with _view(rooms), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db):
        sheet = await room_sheet(PID, "bagno1")

    assert sheet.room.label == "Bagno"
    assert sheet.room.room_type == "bagno"
    assert sheet.room.summary == "Bagno da rifare"
    assert sheet.room.brief.floor_mq == 6
    assert sheet.room.archived is False
    assert sheet.section == _SECTION
    assert sheet.precision == 70
    assert sheet.editable is True
    # No quantity or unit (T5): the fields stay, blank, for the pages already open.
    assert [(w.description, w.qty, w.unit) for w in sheet.works] == [("Demolizione pavimento", 0, "")]


async def test_sheet_never_carries_prices_spec_or_photo_estimate(fake_db):
    rooms = [_room("bagno1", "Bagno")]
    with _view(rooms), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db):
        dumped = (await room_sheet(PID, "bagno1")).model_dump_json()

    for hidden in ("unit_price", "total", "ai_reasoning", "sku", "intervention_spec", "photo_estimate", "120"):
        assert hidden not in dumped


async def test_a_price_book_line_is_told_in_words(fake_db):
    tiles = next(item for item in seed_items() if item["sku"] == "PAV-001")
    line = {**_ITEMS[0], "sku": "PAV-001", "description": tiles["description"]}
    fake_db.put("projects", PID, "private_data", "quote", {"status": "draft", "items": [line]})
    with _view([_room("bagno1", "Bagno")]), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db):
        sheet = await room_sheet(PID, "bagno1")

    assert [w.description for w in sheet.works] == [PHRASES["PAV-001"]]


async def test_archived_room(fake_db):
    rooms = [_room("bagno1", "Bagno", cleared_at=NOW)]
    with _view(rooms), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db):
        sheet = await room_sheet(PID, "bagno1")

    assert sheet.room.archived is True


async def test_room_without_section_or_quote():
    fake = FakeDb()
    rooms = [_room("cucina1", "Cucina")]
    state = ConfirmationState(sections=[_SECTION], editable=True, precision=None)
    with _view(rooms, state), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake):
        sheet = await room_sheet(PID, "cucina1")

    assert sheet.section is None
    assert sheet.works == []
    assert sheet.precision is None


async def test_deleted_quote_has_no_works(fake_db):
    fake_db.put("projects", PID, "private_data", "quote", {"status": "deleted", "items": _ITEMS})
    with _view([_room("bagno1", "Bagno")]), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db):
        sheet = await room_sheet(PID, "bagno1")

    assert sheet.works == []


async def test_works_of_the_sent_copy_while_the_team_revises(fake_db):
    """A quote the client received and the team is revising: the works the client got."""
    fake_db.put("projects", PID, "private_data", "quote", {"status": "in_review", "sent_at": NOW, "items": _ITEMS})
    sent = [{**_ITEMS[0], "description": "Demolizione inviata"}]
    with _view([_room("bagno1", "Bagno")]), patch(f"{_SERVICE}.get_async_firestore_client", return_value=fake_db), \
            patch(f"{_SERVICE}.client_view_source", AsyncMock(return_value={"items": sent})) as source:
        sheet = await room_sheet(PID, "bagno1")

    source.assert_awaited_once()
    assert [w.description for w in sheet.works] == ["Demolizione inviata"]


async def test_unknown_room_404():
    with _view([_room("bagno1", "Bagno")]), patch(f"{_SERVICE}.get_async_firestore_client", return_value=FakeDb()), \
            pytest.raises(RoomNotFoundError):
        await room_sheet(PID, "cucina9")


# ── Route ────────────────────────────────────────────────────────────────────


def _as(session: UserSession) -> None:
    app.dependency_overrides[verify_token] = lambda: session


@pytest.fixture()
def api(monkeypatch: pytest.MonkeyPatch, fake_db: FakeDb):
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    _as(UserSession(uid="owner", is_authenticated=True))
    with patch(f"{_ROUTER}.get_async_firestore_client", return_value=fake_db):
        yield fake_db
    app.dependency_overrides.clear()


async def _get(url: str):
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(url)


_SHEET = RoomSheet.model_validate({
    "room": {"room_id": "bagno1", "label": "Bagno", "room_type": "bagno", "summary": None,
             "brief": RoomBrief().model_dump(), "archived": False},
    "section": None, "works": [], "editable": True, "precision": None,
})


async def test_route_owner_gets_the_sheet(api):
    with patch(f"{_ROUTER}.room_sheet", AsyncMock(return_value=_SHEET)) as sheet:
        resp = await _get(f"/api/projects/{PID}/rooms/bagno1/sheet")

    assert resp.status_code == 200
    assert resp.json()["room"]["label"] == "Bagno"
    sheet.assert_awaited_once_with(PID, "bagno1")


async def test_route_guest_forbidden(api):
    _as(UserSession(uid=f"guest_{PID}", is_anonymous=True))
    with patch(f"{_ROUTER}.room_sheet") as sheet:
        resp = await _get(f"/api/projects/{PID}/rooms/bagno1/sheet")

    assert resp.status_code == 403
    sheet.assert_not_called()


async def test_route_other_owner_forbidden(api):
    with patch(f"{_ROUTER}.room_sheet") as sheet:
        resp = await _get("/api/projects/foreign/rooms/bagno1/sheet")

    assert resp.status_code == 403
    sheet.assert_not_called()


async def test_route_unknown_room_404(api):
    with patch(f"{_ROUTER}.room_sheet", AsyncMock(side_effect=RoomNotFoundError(PID, "cucina9"))):
        resp = await _get(f"/api/projects/{PID}/rooms/cucina9/sheet")

    assert resp.status_code == 404


async def test_route_room_id_pattern(api):
    with patch(f"{_ROUTER}.room_sheet") as sheet:
        resp = await _get(f"/api/projects/{PID}/rooms/{'x' * 65}/sheet")

    assert resp.status_code == 422
    sheet.assert_not_called()
