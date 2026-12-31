"""SYD-SEC-08: PDFs are scanned by Model Armor before the model reads them
(large ones part by part), and every refusal says why and how to reach SYD.

The model reads documents, so an injection hidden in one is an indirect prompt
injection the chat-text scan never sees.
"""
import io
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.api_core.exceptions import BadRequest, GoogleAPIError, InternalServerError, InvalidArgument
from google.cloud import modelarmor_v1
from httpx import ASGITransport, AsyncClient
from main import app
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, TextStringObject
from src.auth.jwt_handler import verify_token
from src.core.config import settings
from src.core.exceptions import DocumentNotScannableError, DocumentRejectedError, DocumentScanUnavailableError
from src.schemas.internal import UserSession
from src.services.company_info_service import CompanyInfoService
from src.services.model_armor import document_scan
from src.services.model_armor.model_armor_client import THREAT_FILTERS, ModelArmorService, SanitizationVerdict
from src.services.model_armor.pdf_splitter import (
    PdfHasAttachmentsError,
    PdfPageTooLargeError,
    PdfTooComplexError,
    PdfTooManyPartsError,
    PdfUnreadableError,
)


def _minimal_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


_PDF = _minimal_pdf()
MATCH = modelarmor_v1.FilterMatchState.MATCH_FOUND
NO_MATCH = modelarmor_v1.FilterMatchState.NO_MATCH_FOUND


def _verdict(matched: dict[str, str] | None = None, *, state: str = "NO_MATCH_FOUND",
             blocked: bool = False, skipped: tuple[str, ...] = (), executed: tuple[str, ...] = (),
             invocation: str = "") -> SanitizationVerdict:
    return SanitizationVerdict(
        is_blocked=blocked, filter_match_state=state, matched_filters=matched or {},
        raw_response=None, skipped_filters=skipped, executed_filters=executed, invocation_result=invocation,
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


async def test_a_file_model_armor_did_not_scan_and_cannot_split_is_refused_even_fail_open() -> None:
    # More than 5 embedded images: every filter skipped, then split; this one
    # cannot be split. Accepting it would let anyone skip the scan on purpose.
    with pytest.raises(DocumentNotScannableError):
        await _scan(_verdict({"pi_and_jailbreak": "NO_MATCH_FOUND"}, skipped=("pi_and_jailbreak", "rai")))


async def test_a_skipped_non_threat_filter_alone_is_accepted() -> None:
    await _scan(_verdict({"pi_and_jailbreak": "NO_MATCH_FOUND", "sdp": "NO_MATCH_FOUND"}, skipped=("sdp",)))


@pytest.mark.parametrize(
    ("invocation", "executed"),
    [("PARTIAL", ("malicious_uris", "csam", "rai", "sdp")), ("FAILURE", ())],
)
async def test_a_scan_without_every_threat_filter_gives_no_verdict(invocation: str, executed: tuple[str, ...]) -> None:
    incomplete = _verdict(executed=executed, invocation=invocation)
    with pytest.raises(DocumentScanUnavailableError):
        await _scan(incomplete)
    # Not remembered as clean: the next attempt is scanned.
    service = _service_returning(_CLEAN)
    with patch.object(document_scan, "get_model_armor_service", return_value=service):
        await document_scan.ensure_pdf_is_safe(_PDF)
    service.sanitize_pdf.assert_called_once()


async def test_an_incomplete_scan_with_every_threat_filter_is_accepted() -> None:
    await _scan(_verdict(executed=tuple(sorted(THREAT_FILTERS)), invocation="PARTIAL"))


async def test_an_attack_found_by_an_incomplete_scan_is_refused() -> None:
    with pytest.raises(DocumentRejectedError):
        await _scan(_verdict({"malicious_uris": "MATCH_FOUND"}, state="MATCH_FOUND", blocked=True,
                             executed=("malicious_uris",), invocation="PARTIAL"))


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


async def test_pdf_refused_in_production_when_service_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    with patch.object(document_scan, "get_model_armor_service", return_value=None):
        with pytest.raises(DocumentScanUnavailableError) as refused:
            await document_scan.ensure_pdf_is_safe(_PDF)
    # The same words as a scan that failed.
    with pytest.raises(DocumentScanUnavailableError) as failed:
        await _scan(_verdict(state="API_ERROR"))
    assert refused.value.message == failed.value.message


async def test_pdf_structural_check_only_outside_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "development")
    with patch.object(document_scan, "get_model_armor_service", return_value=None):
        assert await document_scan.ensure_pdf_is_safe(_PDF) == [_PDF]
        with pytest.raises(DocumentNotScannableError):
            await document_scan.ensure_pdf_is_safe(b"not a pdf")


async def test_small_pdf_with_embedded_attachment_is_refused_before_model_armor() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_attachment("payload.txt", b"hidden payload")
    buf = io.BytesIO()
    writer.write(buf)

    service = _service_returning(_CLEAN)
    with patch.object(document_scan, "get_model_armor_service", return_value=service):
        with pytest.raises(DocumentNotScannableError) as exc:
            await document_scan.ensure_pdf_is_safe(buf.getvalue())
    assert "allegati" in exc.value.message
    service.sanitize_pdf.assert_not_called()


@pytest.mark.parametrize("action_type", ["/JavaScript", "/Launch"])
async def test_small_pdf_with_active_content_is_rejected_before_model_armor(action_type: str) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    action = DictionaryObject({
        NameObject("/S"): NameObject(action_type),
        NameObject("/JS"): TextStringObject("app.alert(1)"),
    })
    writer._root_object[NameObject("/OpenAction")] = action
    buf = io.BytesIO()
    writer.write(buf)

    service = _service_returning(_CLEAN)
    with patch.object(document_scan, "get_model_armor_service", return_value=service):
        with pytest.raises(DocumentRejectedError):
            await document_scan.ensure_pdf_is_safe(buf.getvalue())
    service.sanitize_pdf.assert_not_called()


# ── Large PDFs: part by part ─────────────────────────────────────────────────

_CLEAN = _verdict({"pi_and_jailbreak": "NO_MATCH_FOUND"})
_SKIPPED = _verdict({"pi_and_jailbreak": "NO_MATCH_FOUND"}, skipped=("pi_and_jailbreak",))
_ATTACK = _verdict({"pi_and_jailbreak": "MATCH_FOUND"}, state="MATCH_FOUND", blocked=True)
_ERROR = _verdict(state="API_ERROR")
_INCOMPLETE = _verdict(executed=("csam",), invocation="PARTIAL")
# Too many images: the filters say they were skipped, and the scan is incomplete as a whole.
_SKIPPED_INCOMPLETE = _verdict(skipped=("pi_and_jailbreak",), executed=("csam",), invocation="PARTIAL")
_INVALID = _verdict(state="INVALID_INPUT", blocked=True)


async def _scan_split(
    *verdicts: SanitizationVerdict, parts: int = 2, large: bool = False
) -> tuple[MagicMock, list[bytes]]:
    """Scan with the splitter faked: `verdicts` answer the calls in order.
    Returns the service and what the model may read."""
    service = MagicMock()
    service.sanitize_pdf.side_effect = list(verdicts)
    split = MagicMock(return_value=[f"part-{n}".encode() for n in range(parts)])
    with patch.object(document_scan, "get_model_armor_service", return_value=service), \
         patch.object(document_scan, "split_for_scan", split), \
         patch.object(document_scan, "MAX_SCANNED_DOCUMENT_SIZE", 10 if large else 10**9):
        readable = await document_scan.ensure_pdf_is_safe(_PDF)
    return service, readable


async def test_a_pdf_too_large_for_one_scan_is_scanned_part_by_part() -> None:
    service, readable = await _scan_split(_CLEAN, _CLEAN, _CLEAN, parts=3, large=True)
    # Scanned in parallel: every part once, in any order.
    assert sorted(c.args[0] for c in service.sanitize_pdf.call_args_list) == [b"part-0", b"part-1", b"part-2"]
    # The model reads exactly what was scanned, in page order, never the original.
    assert readable == [b"part-0", b"part-1", b"part-2"]


async def test_a_pdf_with_too_many_images_is_scanned_again_part_by_part() -> None:
    service, readable = await _scan_split(_SKIPPED, _CLEAN, _CLEAN)
    assert service.sanitize_pdf.call_count == 3
    assert readable == [b"part-0", b"part-1"]


async def test_skipped_filters_in_an_incomplete_scan_still_split_the_pdf() -> None:
    _, readable = await _scan_split(_SKIPPED_INCOMPLETE, _CLEAN, _CLEAN)
    assert readable == [b"part-0", b"part-1"]


async def test_one_clean_scan_lets_the_model_read_the_original() -> None:
    with patch.object(document_scan, "get_model_armor_service", return_value=_service_returning(_CLEAN)):
        assert await document_scan.ensure_pdf_is_safe(_PDF) == [_PDF]


async def test_a_split_with_no_parts_is_refused() -> None:
    with pytest.raises(DocumentNotScannableError):
        await _scan_split(parts=0, large=True)


@pytest.mark.parametrize(
    ("verdicts", "refusal"),
    [
        ((_CLEAN, _ATTACK), DocumentRejectedError),
        ((_ERROR, _ATTACK), DocumentRejectedError),  # an attack wins over an error
        ((_CLEAN, _SKIPPED), DocumentNotScannableError),
        ((_INVALID, _CLEAN), DocumentNotScannableError),
        ((_CLEAN, _ERROR), DocumentScanUnavailableError),
        ((_CLEAN, _INCOMPLETE), DocumentScanUnavailableError),
    ],
)
async def test_one_bad_part_refuses_the_whole_file(verdicts, refusal) -> None:
    with pytest.raises(refusal):
        await _scan_split(*verdicts, large=True)


async def test_a_split_pdf_is_scanned_again_on_the_turn() -> None:
    # Not cached: the turn rebuilds the parts the model reads, so it scans them.
    await _scan_split(_CLEAN, _CLEAN, large=True)
    service, _ = await _scan_split(_CLEAN, _CLEAN, large=True)
    assert service.sanitize_pdf.call_count == 2


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (PdfPageTooLargeError(7), "La pagina 7"),
        (PdfUnreadableError("x"), "password"),
        (PdfHasAttachmentsError("x"), "allegati"),
        (PdfTooManyPartsError("x"), "troppe pagine"),
    ],
)
async def test_a_pdf_that_cannot_be_split_says_why(error, says) -> None:
    with patch.object(document_scan, "get_model_armor_service", return_value=MagicMock()), \
         patch.object(document_scan, "split_for_scan", MagicMock(side_effect=error)), \
         patch.object(document_scan, "MAX_SCANNED_DOCUMENT_SIZE", 10):
        with pytest.raises(DocumentNotScannableError) as refused:
            await document_scan.ensure_pdf_is_safe(_PDF)
    assert says in refused.value.message


async def test_a_split_out_of_time_or_too_complex_is_refused_clearly() -> None:
    with patch.object(document_scan, "get_model_armor_service", return_value=MagicMock()), \
         patch.object(document_scan, "split_for_scan", MagicMock(side_effect=PdfTooComplexError("out of time"))), \
         patch.object(document_scan, "MAX_SCANNED_DOCUMENT_SIZE", 10):
        with pytest.raises(DocumentNotScannableError) as refused:
            await document_scan.ensure_pdf_is_safe(_PDF)
    assert "troppo complesso" in refused.value.message


async def test_a_file_model_armor_refuses_as_input_is_never_split() -> None:
    # pypdf's lenient repair must not rescue a file Model Armor refused.
    split = MagicMock()
    with patch.object(document_scan, "get_model_armor_service", return_value=_service_returning(_INVALID)), \
         patch.object(document_scan, "split_for_scan", split):
        with pytest.raises(DocumentNotScannableError):
            await document_scan.ensure_pdf_is_safe(_PDF)
    split.assert_not_called()


@pytest.mark.parametrize(
    "verdicts", [(_ATTACK, _CLEAN), (_SKIPPED, _CLEAN), (_ERROR, _CLEAN)],
)
async def test_every_refusal_says_how_to_reach_syd(verdicts) -> None:
    with pytest.raises((DocumentRejectedError, DocumentNotScannableError, DocumentScanUnavailableError)) as refused:
        await _scan_split(*verdicts, large=True)
    message = refused.value.message
    assert "contatta SYD Bioedilizia" in message
    identity = CompanyInfoService.snapshot().identity
    assert identity.phone in message and identity.email in message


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
