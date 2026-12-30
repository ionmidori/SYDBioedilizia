"""Size limits of the project details, of the file metadata and of a chat message:
the last accepted value and the first refused one, through the API. What is already
saved stays readable whatever its size."""
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient, Response
from main import ChatRequest, app
from pydantic import ValidationError
from src.api.routes import projects_router
from src.auth.jwt_handler import verify_token
from src.db.projects import queries
from src.schemas.internal import UserSession
from tests.unit.firestore_fakes import FakeDb

PID = "p" * 128  # the longest project id
DETAILS: dict[str, Any] = {
    "id": PID, "footage_sqm": 85, "property_type": "apartment", "budget_cap": 40_000,
    "address": {"street": "Via Roma 1", "city": "Roma", "zip": "00100"}, "renovation_constraints": [],
}
FILE: dict[str, Any] = {
    "file_id": "1766500000000_foto.jpg", "url": "https://storage/foto.jpg", "name": "foto.jpg", "type": "image", "size": 10,
}


@pytest.fixture(autouse=True)
def saved(monkeypatch: pytest.MonkeyPatch) -> Iterator[AsyncMock]:
    """Signed in, with the writes of the routes replaced."""
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid="owner", is_authenticated=True)
    write = AsyncMock(return_value=True)
    with patch.object(projects_router.projects_db, "update_project_details", write):
        yield write
    app.dependency_overrides.pop(verify_token)


async def _send(method: str, path: str, body: dict[str, Any] | None = None) -> Response:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # json.dumps writes Infinity and NaN, which the backend's parser reads.
        return await client.request(
            method, path, content=None if body is None else json.dumps(body), headers={"Content-Type": "application/json"}
        )


async def _details(**fields: Any) -> int:
    return (await _send("PATCH", f"/api/projects/{PID}/details", {**DETAILS, **fields})).status_code


async def _file(**fields: Any) -> int:
    return (await _send("POST", f"/api/projects/{PID}/files", {**FILE, **fields})).status_code


# ── Project details ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("fields", [
    {"budget_cap": 100_000_000},
    {"renovation_constraints": ["v" * 200] * 50},
])
async def test_details_up_to_the_limits_are_saved(saved: AsyncMock, fields: dict[str, Any]) -> None:
    assert await _details(**fields) == 200
    saved.assert_awaited_once()


@pytest.mark.parametrize("fields", [
    {"id": PID + "p"},
    {"budget_cap": 100_000_001},
    {"budget_cap": float("inf")},
    {"budget_cap": float("nan")},
    {"footage_sqm": float("inf")},
    {"footage_sqm": float("nan")},
    {"renovation_constraints": ["v"] * 51},
    {"renovation_constraints": ["v" * 201]},
])
async def test_details_over_the_limits_are_refused(saved: AsyncMock, fields: dict[str, Any]) -> None:
    assert await _details(**fields) == 422
    saved.assert_not_awaited()


async def test_details_saved_over_the_limits_are_still_read() -> None:
    stored = {**DETAILS, "id": PID + "-old", "budget_cap": 250_000_000, "renovation_constraints": ["v" * 500] * 60}
    now = datetime(2026, 12, 1, tzinfo=UTC)
    db = FakeDb()
    db.put("sessions", PID, {"userId": "owner", "createdAt": now, "updatedAt": now, "constructionDetails": stored})
    with patch.object(queries, "get_async_firestore_client", return_value=db):
        response = await _send("GET", f"/api/projects/{PID}")

    assert response.status_code == 200
    details = response.json()["construction_details"]
    assert details["budget_cap"] == 250_000_000 and len(details["renovation_constraints"]) == 60


# ── File metadata (retired endpoint, PR-4 D3) ────────────────────────────────

async def test_legacy_file_metadata_endpoint_is_retired_410() -> None:
    resp = await _send("POST", f"/api/projects/{PID}/files", FILE)
    assert resp.status_code == 410
    assert resp.json()["error_code"] == "ENDPOINT_DEPRECATED"


# ── Chat message made of parts ───────────────────────────────────────────────

def _chat(*contents: str | list[Any]) -> ChatRequest:
    return ChatRequest.model_validate({
        "sessionId": PID, "messages": [{"role": "user", "content": content} for content in contents],
    })


def _parts(length: int) -> list[Any]:
    """20 parts, `length` characters long as the chat reads them."""
    parts: list[Any] = [{"type": "text", "text": "parte"} for _ in range(19)]
    return [*parts, "a" * (length - len(str([*parts, ""])))]


def test_parts_are_measured_together_as_the_chat_reads_them() -> None:
    longest = _parts(8_000)
    assert len(str(longest)) == 8_000
    assert _chat(longest).messages[-1].content == longest
    with pytest.raises(ValidationError, match="8000 chars"):
        _chat(_parts(8_001))
    with pytest.raises(ValidationError, match="8000 chars"):  # whatever key the text is under
        _chat([{"type": "text", "note": "a" * 8_001}])


def test_a_long_history_is_accepted_up_to_limit() -> None:
    assert len(_chat(*["a" * 8_000] * 60).messages) == 60
    with pytest.raises(ValidationError):
        _chat(*["ok"] * 61)


async def test_a_message_over_the_limit_is_a_422() -> None:
    body = {"sessionId": PID, "messages": [{"role": "user", "content": _parts(8_001)}]}
    assert (await _send("POST", "/chat/stream", body)).status_code == 422


async def test_too_many_messages_is_a_422() -> None:
    body = {"sessionId": PID, "messages": [{"role": "user", "content": "ok"}] * 61}
    assert (await _send("POST", "/chat/stream", body)).status_code == 422
