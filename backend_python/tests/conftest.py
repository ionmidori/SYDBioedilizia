"""
Pytest Fixtures and Configuration
===================================
Shared test fixtures for mocking external dependencies.
"""
import os
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── Test isolation: force a DUMMY Gemini API key BEFORE any `src` import ──────
# pydantic-settings ranks os.environ above the .env file, so this dummy overrides
# a real key sitting in a developer's .env. Unit tests mock `genai.Client`, so no
# real API call is ever made — this guarantees the default suite never consumes
# API quota or costs money, and lets settings.api_key resolve in CI (no key there).
# A non-empty key explicitly exported in the shell still wins, for the opt-in
# `pytest -m integration` live runs. An empty value counts as unset (it would
# otherwise defeat setdefault). The CI holds no Gemini key at all, enforced by
# tests/unit/test_ci_no_llm_secrets.py.
if not os.environ.get("GEMINI_API_KEY"):
    os.environ["GEMINI_API_KEY"] = "test-dummy-key-not-real"

# Add parent directory to sys.path to enable 'src' imports
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Rate-limit buckets are process-wide and keyed by caller: requests made by
    one test must not use up the limit of the next (the upload routes allow
    20/minute and many tests post as the same caller)."""
    from src.core.rate_limit import limiter

    limiter.reset()
    yield


@pytest.fixture(autouse=True)
def _reset_verified_token_cache():
    """A token verified (or mocked) in one test must not be served from the
    cache in another."""
    from src.auth.jwt_handler import clear_verified_token_cache

    clear_verified_token_cache()
    yield
    clear_verified_token_cache()


@pytest.fixture(autouse=True)
def _price_book_without_firestore():
    """Tests serve the bundled price book: PricingService must not try to reach
    Firestore (tests/unit/test_price_book.py drives the refresh explicitly)."""
    from src.services.pricing_service import PricingService

    PricingService.reset_price_book_cache()
    PricingService._refresh_after = float("inf")
    yield
    PricingService.reset_price_book_cache()


@pytest.fixture
def price_book_with_old_codes(_price_book_without_firestore):
    """The price book before `scripts/update_price_book.py` runs: the codes card L4
    takes out of the bundled one are still priced."""
    from src.services.pricing_service import PricingService
    from tests.unit.new_price_book import new_book

    PricingService.apply_price_book(new_book(), version=0)


@pytest.fixture(autouse=True)
def _company_info_without_firestore():
    """Tests serve the bundled company info: CompanyInfoService must not reach
    Firestore, not even through the background refresh a read starts after the
    TTL (tests/unit/test_company_info_service.py drives the refresh explicitly)."""
    from src.services.company_info_service import CompanyInfoService

    CompanyInfoService.reset_cache()
    CompanyInfoService._refresh_after = float("inf")
    yield
    CompanyInfoService.reset_cache()


@pytest.fixture(autouse=True)
def _reset_genai_client_cache():
    """get_genai_client() and get_transcribe_client() are process singletons:
    a client (or mock) created by one test must not leak into the next."""
    from src.core.models import get_genai_client, get_transcribe_client

    get_genai_client.cache_clear()
    get_transcribe_client.cache_clear()
    yield
    get_genai_client.cache_clear()
    get_transcribe_client.cache_clear()


@pytest.fixture(autouse=True)
def _document_scan_without_model_armor():
    """The PDF scan must never reach the real Model Armor API: a developer's .env
    can carry a template id. Every scan answers "clean" (tests/unit/test_document_scan.py
    drives the scan with its own fake service)."""
    from src.services.model_armor.model_armor_client import SanitizationVerdict

    service = MagicMock()
    service.sanitize_pdf.return_value = SanitizationVerdict(False, "NO_MATCH_FOUND", {}, None)
    with patch("src.services.model_armor.document_scan.get_model_armor_service", return_value=service):
        yield


def _every_message(scope):
    """The room-scope check answering the same scope for every message."""
    return lambda messages, *_, **__: [scope] * len(messages)


@pytest.fixture(autouse=True)
def _orchestrator_without_rooms():
    """A chat turn (and a quote) reads the project's rooms, looks up its media and
    reads the house quote and the house in Firestore: tests that drive the orchestrator or
    `suggest_quote_items` get a project without rooms, registered files, quote or
    intervention specs (room and quote tests patch `get_room_repository` /
    `read_quote_status` / `read_current_quote` / `get_spec_store` themselves). The render's
    card read gets the same empty spec store. Patched only in the
    modules already loaded, like `_reset_adk_session_sync`."""
    modules = [sys.modules.get(name) for name in ("src.adk.adk_orchestrator", "src.tools.quote_tools")]
    repo = MagicMock()
    repo.list_rooms = AsyncMock(return_value=[])
    repo.list_files = AsyncMock(return_value=[])
    repo.find_file_by_storage_path = AsyncMock(return_value=None)
    specs = MagicMock()
    specs.load_all = AsyncMock(return_value={})
    # Like SpecStore.update on an empty store: the change applied to no spec, returned.
    specs.update = AsyncMock(side_effect=lambda project_id, section_key, change: change(None))
    with ExitStack() as stack:
        for module in modules:
            if module is not None:
                stack.enter_context(patch.object(module, "get_room_repository", return_value=repo))
                stack.enter_context(patch.object(module, "read_quote_status", new=AsyncMock(return_value=None)))
                if hasattr(module, "read_current_quote"):
                    stack.enter_context(patch.object(module, "read_current_quote", new=AsyncMock(return_value=None)))
                if hasattr(module, "get_spec_store"):
                    stack.enter_context(patch.object(module, "get_spec_store", return_value=specs))
                # The photo questions: none waiting, none to ask (tests/unit/test_quote_photo_questions.py).
                if hasattr(module, "read_photo_questions"):
                    from src.services.photo_question_store import StoredPhotoQuestions  # loaded with the module

                    stack.enter_context(patch.object(module, "read_photo_questions", new=AsyncMock(
                        return_value=StoredPhotoQuestions()
                    )))
                if hasattr(module, "settle_photo_questions"):
                    stack.enter_context(patch.object(module, "settle_photo_questions", new=AsyncMock(return_value=[])))
                # What the house holds, read for the agent: nothing (tests/unit/test_house_facts.py).
                if hasattr(module, "read_house_line"):
                    stack.enter_context(patch.object(module, "read_house_line", new=AsyncMock(return_value=None)))
                # The quick "does it change the quote?" model call: never made in tests,
                # every message changes it (tests/unit/test_quote_change_check.py drives it).
                if hasattr(module, "asks_quote_change"):
                    stack.enter_context(patch.object(module, "asks_quote_change", new=AsyncMock(return_value=module.QuoteChange.CHANGE)))
                # Rooms of a change already prepared for the team: none
                # (tests/unit/test_quote_change_check.py drives it).
                if hasattr(module, "proposed_room_ids"):
                    stack.enter_context(patch.object(module, "proposed_room_ids", new=AsyncMock(return_value=frozenset())))
                # The quick "which rooms is it about?" call: never made in tests, no message is
                # reassigned (tests/unit/test_quote_room_scope.py and test_room_quote.py drive it).
                if hasattr(module, "classify_room_scope"):
                    info = module.MessageScope(module.RoomScopeKind.INFO)
                    stack.enter_context(patch.object(module, "classify_room_scope", new=AsyncMock(
                        side_effect=_every_message(info)
                    )))
        # A render from a photo reads the room's card for the elements to keep
        # (tests/unit/test_render_preservation.py drives it).
        preservation = sys.modules.get("src.services.render_preservation")
        if preservation is not None:
            stack.enter_context(patch.object(preservation, "get_spec_store", return_value=specs))
        yield


@pytest.fixture(autouse=True)
def _daily_model_quotas_without_firestore():
    """Every chat turn (`main._charge_chat_turn`) and quote analysis
    (`quote_tools._analysis_refused` / `_reserve_analysis`) reads or counts a
    use in Firestore (SYD-SEC-03):
    tests that drive them on a mocked client get an unlimited reservation.
    tests/unit/test_model_spend_quota.py drives the real ones. `main` is patched
    only when already loaded (importing the app for every test would be slow)."""
    import src.tools.quote_tools as quote_tools
    from src.tools.quota import QuotaDecision, QuotaReservation
    from src.utils.datetime_utils import utc_now

    unlimited = AsyncMock(return_value=QuotaReservation(QuotaDecision(True, 9999, utc_now()), None))
    with ExitStack() as stack:
        stack.enter_context(patch.object(quote_tools, "reserve_quota", new=unlimited))
        stack.enter_context(patch.object(
            quote_tools, "check_quota", new=AsyncMock(return_value=QuotaDecision(True, 9999, utc_now()))
        ))
        app_module = sys.modules.get("main")
        if app_module is not None and hasattr(app_module, "reserve_quota"):
            stack.enter_context(patch.object(app_module, "reserve_quota", new=unlimited))
        yield


@pytest.fixture(autouse=True)
def _house_site_without_firestore():
    """The quote keeps the floor and the lift on the house (`services/site_details.py`):
    here nothing is stored. tests/unit/test_site_details.py drives the real one."""
    import src.tools.quote_tools as quote_tools
    from src.schemas.site_details import SiteDetails

    with patch.object(quote_tools, "remember_site", new=AsyncMock(return_value=SiteDetails())):
        yield


@pytest.fixture(autouse=True)
def _no_room_brief_refresh(monkeypatch):
    """After a saved reply the orchestrator refreshes the room brief in the
    background (Firestore + summarizer model): off in tests that drive a chat
    turn. tests/unit/test_room_brief.py turns it back on with its own fakes."""
    from src.core.config import settings

    monkeypatch.setattr(settings, "ROOM_BRIEF_ENABLED", False)


@pytest.fixture(autouse=True)
def _reset_adk_session_sync():
    """The orchestrator's session sync markers are process state: a session one
    test "served" must not look stale to the next. Cleared only when the module
    is already loaded (importing ADK for every test would be slow)."""
    yield
    orchestrator = sys.modules.get("src.adk.adk_orchestrator")
    if orchestrator is not None:
        orchestrator._synced_marker.clear()



@pytest.fixture(autouse=True)
def _reset_photo_measurements():
    """Measurements, running calls and pauses are process state, keyed by the photo's
    bytes: many tests share the same fake photo. Cleared only when the module is loaded."""
    yield
    measurement = sys.modules.get("src.services.photo_measurement")
    if measurement is not None:
        for state in (measurement._measured, measurement._measuring, measurement._paused):
            state.clear()


@pytest.fixture(autouse=True)
def _reset_rooms_asked():
    """The rooms already asked for a measure are process state, keyed by project."""
    yield
    vision = sys.modules.get("src.services.room_photo_vision")
    if vision is not None:
        vision._asked.clear()


@pytest.fixture
def mock_env_development(monkeypatch):
    """Set environment to development mode (bypasses quotas)."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("FIREBASE_STORAGE_BUCKET", "test-bucket.firebasestorage.app")

    # Patch the actual settings object
    from src.core.config import settings
    with patch.object(settings, 'ENV', 'development'):
        yield


@pytest.fixture
def mock_env_production(monkeypatch):
    """Set environment to production mode (enforces quotas)."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("GEMINI_API_KEY", "test-api-key")
    monkeypatch.setenv("FIREBASE_STORAGE_BUCKET", "test-bucket.firebasestorage.app")

    # Patch the actual settings object
    from src.core.config import settings
    with patch.object(settings, 'ENV', 'production'):
        yield


@pytest.fixture
def mock_firestore_client():
    """Mock Firestore client to avoid real database calls."""
    mock_client = MagicMock()

    # Mock collection and document references
    mock_collection = MagicMock()
    mock_doc_ref = MagicMock()
    mock_snapshot = MagicMock()

    # Configure return values
    mock_client.collection.return_value = mock_collection
    mock_collection.document.return_value = mock_doc_ref
    mock_doc_ref.get.return_value = mock_snapshot
    mock_snapshot.exists = False

    return mock_client


@pytest.fixture
def mock_storage_client():
    """Mock Google Cloud Storage client to avoid real uploads."""
    mock_client = MagicMock()
    mock_bucket = MagicMock()
    mock_blob = MagicMock()

    mock_client.bucket.return_value = mock_bucket
    mock_bucket.blob.return_value = mock_blob
    mock_blob.public_url = "https://storage.googleapis.com/test-bucket/renders/test.jpg"

    return mock_client


@pytest.fixture
def mock_gemini_vision_response():
    """Mock response from Gemini Vision API (Architect)."""
    return {
        "structuralSkeleton": "A modern living room with high ceilings and large windows",
        "materialPlan": "Walls in matte white plaster, oak hardwood flooring",
        "furnishingStrategy": "Low-profile sofa, minimalist coffee table, pendant lights",
        "technicalNotes": "24mm lens, f/8, natural lighting, 8K photorealistic"
    }


@pytest.fixture
def mock_gemini_imagen_response():
    """Mock response from Gemini Imagen API (Image Generator)."""
    return {
        "success": True,
        "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
        "mime_type": "image/jpeg"
    }


@pytest.fixture
def sample_image_bytes():
    """Generate minimal valid JPEG bytes for testing."""
    # Minimal 1x1 JPEG
    return bytes.fromhex(
        "ffd8ffe000104a46494600010101006000600000ffdb004300080606070605080707"
        "07090909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c23"
        "1c1c2837292c30313434341f27393d38323c2e333432ffdb0043010909090c0b0c18"
        "0d0d1832211c213232323232323232323232323232323232323232323232323232"
        "32323232323232323232323232323232323232323232ffc00011080001000103011100"
        "021101031101ffc4001500010100000000000000000000000000000008ffc40014100100"
        "00000000000000000000000000ffc40014010100000000000000000000000000000000ff"
        "c40014110100000000000000000000000000000000ffda000c03010002110311003f00"
        "bfa0ffdb00000000000000000000000000000000000000000000000000000000000000"
        "00000000000000000000000000ffd9"
    )


