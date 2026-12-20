"""SYD-SEC-08: uploaded PDFs are scanned by Model Armor before they are stored.

The model reads documents, so an injection hidden in one is an indirect prompt
injection the chat-text scan never sees.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.api_core.exceptions import BadRequest, GoogleAPIError, InternalServerError, InvalidArgument
from google.cloud import modelarmor_v1
from httpx import ASGITransport, AsyncClient
from main import app
from src.auth.jwt_handler import verify_token
from src.core.exceptions import DocumentNotScannableError, DocumentRejectedError, DocumentScanUnavailableError
from src.schemas.internal import UserSession
from src.services.model_armor import document_scan
from src.services.model_armor.model_armor_client import ModelArmorService, SanitizationVerdict

_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
MATCH = modelarmor_v1.FilterMatchState.MATCH_FOUND
NO_MATCH = modelarmor_v1.FilterMatchState.NO_MATCH_FOUND


def _verdict(matched: dict[str, str] | None = None, *, state: str = "NO_MATCH_FOUND",
             blocked: bool = False, skipped: tuple[str, ...] = ()) -> SanitizationVerdict:
    return SanitizationVerdict(
        is_blocked=blocked, filter_match_state=state, matched_filters=matched or {},
        raw_response=None, skipped_filters=skipped,
    )


def _service_returning(verdict: SanitizationVerdict) -> MagicMock:
    service = MagicMock()
    service.sanitize_pdf.return_value = verdict
    return service


@pytest.fixture(autouse=True)
def _empty_clean_cache():
    document_scan._clean_digests.clear()
    yield
    document_scan._clean_digests.clear()


async def _scan(verdict: SanitizationVerdict) -> None:
    with patch.object(document_scan, "get_model_armor_service", return_value=_service_returning(verdict)):
        await document_scan.ensure_pdf_is_safe(_PDF)


# ── Decision ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("threat", ["pi_and_jailbreak", "malicious_uris", "csam"])
async def test_an_attack_in_the_document_is_refused(threat: str) -> None:
    with pytest.raises(DocumentRejectedError):
        await _scan(_verdict({threat: "MATCH_FOUND"}, state="MATCH_FOUND", blocked=True))


@pytest.mark.parametrize("benign", ["sdp", "rai"])
async def test_personal_data_or_rai_alone_never_refuses_a_document(benign: str) -> None:
    # A contract or an invoice carries tax codes and IBANs by nature.
    await _scan(_verdict({benign: "MATCH_FOUND", "pi_and_jailbreak": "NO_MATCH_FOUND"}, state="MATCH_FOUND", blocked=True))


async def test_a_file_model_armor_did_not_scan_is_refused_even_fail_open() -> None:
    # More than 5 embedded images: every filter skipped. Accepting it would let
    # anyone skip the scan on purpose.
    with pytest.raises(DocumentNotScannableError):
        await _scan(_verdict({"pi_and_jailbreak": "NO_MATCH_FOUND"}, skipped=("pi_and_jailbreak", "rai")))


async def test_a_skipped_non_threat_filter_alone_is_accepted() -> None:
    await _scan(_verdict({"pi_and_jailbreak": "NO_MATCH_FOUND", "sdp": "NO_MATCH_FOUND"}, skipped=("sdp",)))


async def test_a_file_model_armor_refuses_as_input_is_refused() -> None:
    with pytest.raises(DocumentNotScannableError):
        await _scan(_verdict(state="INVALID_INPUT", blocked=True))


@pytest.mark.parametrize("state", ["API_ERROR", "UNEXPECTED_ERROR"])
@pytest.mark.parametrize("fail_closed", [False, True])
async def test_no_verdict_no_document_whatever_the_fail_closed_setting(state: str, fail_closed: bool) -> None:
    # A crafted PDF could cause an error or a timeout on purpose.
    with pytest.raises(DocumentScanUnavailableError):
        await _scan(_verdict(state=state, blocked=fail_closed))


async def test_a_clean_pdf_is_not_scanned_twice() -> None:
    service = _service_returning(_verdict({"pi_and_jailbreak": "NO_MATCH_FOUND"}))
    with patch.object(document_scan, "get_model_armor_service", return_value=service):
        await document_scan.ensure_pdf_is_safe(_PDF + b"cache-test")
        await document_scan.ensure_pdf_is_safe(_PDF + b"cache-test")
    service.sanitize_pdf.assert_called_once()


async def test_a_refused_pdf_is_scanned_again() -> None:
    service = _service_returning(_verdict({"pi_and_jailbreak": "MATCH_FOUND"}, state="MATCH_FOUND", blocked=True))
    with patch.object(document_scan, "get_model_armor_service", return_value=service):
        for _ in range(2):
            with pytest.raises(DocumentRejectedError):
                await document_scan.ensure_pdf_is_safe(_PDF + b"refused")
    assert service.sanitize_pdf.call_count == 2


async def test_model_armor_off_scans_nothing() -> None:
    with patch.object(document_scan, "get_model_armor_service", return_value=None):
        await document_scan.ensure_pdf_is_safe(_PDF)


def test_the_refusal_names_no_filter() -> None:
    error = DocumentRejectedError()
    assert error.status_code == 422
    assert "jailbreak" not in error.message and "injection" not in error.message


# ── Client ───────────────────────────────────────────────────────────────────


def _service_with(client: MagicMock) -> ModelArmorService:
    with patch.object(ModelArmorService, "_create_client", return_value=client):
        return ModelArmorService(project_id="p", location="europe-west1", template_id="t")


def test_sanitize_pdf_sends_the_bytes_as_a_pdf_item() -> None:
    client = MagicMock()
    client.sanitize_user_prompt.return_value = MagicMock(
        sanitization_result=modelarmor_v1.SanitizationResult(filter_match_state=NO_MATCH)
    )
    _service_with(client).sanitize_pdf(_PDF)

    request = client.sanitize_user_prompt.call_args.kwargs["request"]
    item = request.user_prompt_data.byte_item
    assert item.byte_data_type == modelarmor_v1.ByteDataItem.ByteItemType.PDF
    assert item.byte_data == _PDF


@pytest.mark.parametrize("error", [BadRequest, InvalidArgument])
def test_a_refused_file_is_an_invalid_input_not_an_outage(error: type[GoogleAPIError]) -> None:
    # The real API answers a bad document with 400 INVALID_DOCUMENT_INPUT (BadRequest on REST).
    client = MagicMock()
    client.sanitize_user_prompt.side_effect = error("Invalid document input received.")
    verdict = _service_with(client).sanitize_pdf(_PDF)
    assert verdict.filter_match_state == "INVALID_INPUT"


def test_a_server_error_is_an_outage() -> None:
    client = MagicMock()
    client.sanitize_user_prompt.side_effect = InternalServerError("boom")
    verdict = _service_with(client).sanitize_pdf(_PDF)
    assert verdict.filter_match_state == "API_ERROR"


def test_sanitize_pdf_never_raises() -> None:
    client = MagicMock()
    client.sanitize_user_prompt.side_effect = RuntimeError("boom")
    verdict = _service_with(client).sanitize_pdf(_PDF)
    assert verdict.filter_match_state == "UNEXPECTED_ERROR"


def test_skipped_filters_are_reported() -> None:
    result = modelarmor_v1.SanitizationResult(
        filter_match_state=NO_MATCH,
        filter_results={
            "pi_and_jailbreak": modelarmor_v1.FilterResult(
                pi_and_jailbreak_filter_result=modelarmor_v1.PiAndJailbreakFilterResult(
                    match_state=NO_MATCH,
                    execution_state=modelarmor_v1.FilterExecutionState.EXECUTION_SKIPPED,
                )
            ),
        },
    )
    verdict = ModelArmorService._parse_result(result)
    assert verdict.skipped_filters == ("pi_and_jailbreak",)
    assert not verdict.matched_any(frozenset({"pi_and_jailbreak"}))


# ── Route ────────────────────────────────────────────────────────────────────


@pytest.fixture()
def _auth(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("src.middleware.app_check.ENABLE_APP_CHECK", False)
    app.dependency_overrides[verify_token] = lambda: UserSession(uid="owner-uid", is_authenticated=True)
    yield
    app.dependency_overrides.clear()


@pytest.mark.usefixtures("_auth")
async def test_an_attack_is_not_stored_and_keeps_its_quota_use() -> None:
    with patch("src.api.routes.upload._check_target", new=AsyncMock()), \
         patch("src.api.routes.upload.reserve_quota", new=AsyncMock()), \
         patch("src.api.routes.upload.release_quota", new=AsyncMock()) as release, \
         patch("src.api.routes.upload.ensure_pdf_is_safe", new=AsyncMock(side_effect=DocumentRejectedError())), \
         patch("src.api.routes.upload._firebase_upload") as fb_upload:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/upload/document",
                data={"session_id": "sess-1"},
                files={"file": ("contratto.pdf", _PDF, "application/pdf")},
            )

    assert resp.status_code == 422
    assert resp.json()["error_code"] == "DOCUMENT_REJECTED"
    fb_upload.assert_not_called()
    release.assert_not_awaited()  # variants of an attack cannot be tried for free


@pytest.mark.usefixtures("_auth")
async def test_an_unscannable_document_gives_the_quota_back() -> None:
    with patch("src.api.routes.upload._check_target", new=AsyncMock()), \
         patch("src.api.routes.upload.reserve_quota", new=AsyncMock()), \
         patch("src.api.routes.upload.release_quota", new=AsyncMock()) as release, \
         patch("src.api.routes.upload.ensure_pdf_is_safe", new=AsyncMock(side_effect=DocumentNotScannableError())), \
         patch("src.api.routes.upload._firebase_upload") as fb_upload:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/upload/document",
                data={"session_id": "sess-1"},
                files={"file": ("brochure.pdf", _PDF, "application/pdf")},
            )

    assert resp.status_code == 422
    assert resp.json()["error_code"] == "DOCUMENT_NOT_SCANNABLE"
    fb_upload.assert_not_called()
    release.assert_awaited_once()


@pytest.mark.usefixtures("_auth")
async def test_images_are_not_sent_to_the_document_scan() -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    with patch("src.api.routes.upload._check_target", new=AsyncMock()), \
         patch("src.api.routes.upload.reserve_quota", new=AsyncMock()), \
         patch("src.api.routes.upload.release_quota", new=AsyncMock()), \
         patch("src.api.routes.upload.ensure_pdf_is_safe", new=AsyncMock()) as scan, \
         patch("src.api.routes.upload._firebase_upload", side_effect=RuntimeError("stop after scan point")):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post(
                "/api/upload/image",
                data={"session_id": "sess-1"},
                files={"file": ("foto.png", png, "image/png")},
            )

    scan.assert_not_awaited()
