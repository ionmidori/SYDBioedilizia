"""AI transparency: SYD says that it is an AI when asked, and an uploaded image keeps its marks."""
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from main import app
from PIL import Image, PngImagePlugin
from src.adk import agents
from src.auth.jwt_handler import verify_token
from src.repositories.conversation_repository import ConversationRepository
from src.schemas.internal import UserSession
from src.tools.quota import QuotaDecision, QuotaReservation
from src.utils.datetime_utils import utc_now

ALL_AGENTS = (agents.syd_orchestrator, agents.triage_agent, agents.design_agent, agents.quote_agent)


@pytest.mark.parametrize("agent", ALL_AGENTS, ids=lambda a: a.name)
def test_every_agent_says_it_is_an_ai_when_asked(agent):
    prompt = str(agent.static_instruction)
    assert "SEI UN'IA" in prompt
    assert "se parla con una persona" in prompt


def test_the_router_does_not_forbid_saying_it():
    prompt = str(agents.syd_orchestrator.static_instruction)
    assert "Sei SYD, l'assistente IA di SYD Bioedilizia" in prompt
    assert "consulente ristrutturazioni. Punto." not in prompt


def test_the_question_about_being_an_ai_is_answered_every_time():
    prompt = str(agents.syd_orchestrator.static_instruction)
    never_twice = prompt.index("never twice in the same conversation")
    assert '("SEI UN\'IA") in full every time' in prompt[never_twice:never_twice + 250]


def _marked_png() -> bytes:
    """A PNG with a metadata mark, like the ones that say how an image was made."""
    marks = PngImagePlugin.PngInfo()
    marks.add_text("DigitalSourceType", "trainedAlgorithmicMedia")
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, "PNG", pnginfo=marks)
    return buffer.getvalue()


async def test_an_uploaded_image_is_stored_byte_for_byte(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    monkeypatch.setitem(
        app.dependency_overrides, verify_token, lambda: UserSession(uid="u1", is_authenticated=True)
    )
    content = _marked_png()
    blob = MagicMock()
    blob.generate_signed_url.return_value = "https://signed"
    reservation = QuotaReservation(QuotaDecision(True, 5, utc_now()), utc_now())

    with patch("src.api.routes.upload.get_conversation_repository", return_value=AsyncMock(spec=ConversationRepository)), \
         patch("src.api.routes.upload.reserve_quota", new=AsyncMock(return_value=reservation)), \
         patch("src.api.routes.upload.fb_storage") as storage:
        storage.bucket.return_value.blob.return_value = blob
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/upload/image",
                data={"session_id": "s1"},
                files={"file": ("render.png", content, "image/png")},
            )

    assert response.status_code == 200
    assert blob.upload_from_string.call_args.args[0] == content
