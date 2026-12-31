"""Model Armor scan of PDFs the model would read (SYD-SEC-08).

The model reads every document the client attaches, so an instruction hidden in
one is an indirect prompt injection that the chat-text scan never sees. Two
callers: the upload route (refused before it is stored, fast feedback) and the
chat turn right before a PDF is given to the model (`adk_orchestrator`), which
also covers PDFs that reached Storage another way (dashboard uploads).

A document is refused only for the filters that mean an attack or abuse:
prompt injection/jailbreak, malicious URLs, CSAM. Not for the sensitive-data
filter (a contract or an invoice carries tax codes and IBANs by nature) nor the
RAI ones (building documents trip them for nothing).

No verdict, no document, whatever MODEL_ARMOR_FAIL_CLOSED (which keeps applying
to chat text): a file Model Armor does not scan (more than 5 embedded images, or
one it refuses as input), an error, a timeout and an incomplete scan that missed one
of those filters all refuse it, since a crafted PDF could cause any of them on
purpose. In production, Model Armor turned off refuses it too. Only PDF attachments
wait for an outage to end; the chat goes on.

Large PDFs (up to MAX_DOCUMENT_SIZE): Model Armor scans at most 4 MB and 5
embedded images, so a PDF over either is split by page (`pdf_splitter`) and
every part is scanned, in parallel; the file passes only if every part does.
The model then reads those parts, never the original: the scan saw pypdf's
reading of the file, and a crafted PDF could read differently in another parser.
An instruction cut across a part boundary is the residual risk of the split.

Every refusal says why and how to fix it, and how to reach SYD (`support_contact`).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from enum import IntEnum

from src.core.config import settings
from src.core.exceptions import DocumentNotScannableError, DocumentRejectedError, DocumentScanUnavailableError
from src.core.media_policy import MAX_SCANNED_DOCUMENT_SIZE
from src.services.model_armor.armor_events import log_armor_event
from src.services.model_armor.model_armor_client import THREAT_FILTERS, ModelArmorService, get_model_armor_service
from src.services.model_armor.pdf_splitter import (
    PdfActiveContentError,
    PdfHasAttachmentsError,
    PdfPageTooLargeError,
    PdfSplitError,
    PdfTooManyPartsError,
    PdfUnreadableError,
    inspect_pdf_structure,
    split_for_scan,
)
from src.services.support_contact import with_contact

logger = logging.getLogger(__name__)

_ERROR_STATES = frozenset({"API_ERROR", "UNEXPECTED_ERROR"})

# Digests of PDFs found clean in one scan on this instance: the chat turn that
# attaches a file just uploaded does not scan it a second time. Bounded; only
# clean results are kept (a refusal is cheap to repeat and must not go stale).
# Split files are not kept: their parts are what the model reads, rebuilt and
# scanned again on the turn.
_CLEAN_CACHE_SIZE = 256
_clean_digests: OrderedDict[str, None] = OrderedDict()


def _remember_clean(digest: str) -> None:
    _clean_digests[digest] = None
    _clean_digests.move_to_end(digest)
    while len(_clean_digests) > _CLEAN_CACHE_SIZE:
        _clean_digests.popitem(last=False)


# Splitting is CPU work on untrusted input: bounded in time (checked inside the
# split, which stops on its own) and in how many run at once on an instance.
SPLIT_TIMEOUT_SECONDS = 20.0
_splits = asyncio.Semaphore(2)


class _Outcome(IntEnum):
    """One scan's result; with several parts the highest one wins."""
    CLEAN = 0
    ERROR = 1
    SKIPPED = 2  # too many images for one scan: worth splitting
    UNSCANNABLE = 3
    ATTACK = 4


def _scan_sync(service: ModelArmorService, content: bytes) -> _Outcome:
    verdict = service.sanitize_pdf(content)
    if verdict.filter_match_state == "INVALID_INPUT":
        logger.warning("document_scan_refused_input")
        return _Outcome.UNSCANNABLE
    if verdict.filter_match_state in _ERROR_STATES:
        logger.warning("document_scan_unavailable", extra={"state": verdict.filter_match_state})
        return _Outcome.ERROR
    if verdict.matched_any(THREAT_FILTERS):
        log_armor_event("model_armor_blocked", phase="pdf")
        logger.warning(
            "document_scan_blocked",
            extra={"filters": sorted(k for k in THREAT_FILTERS if verdict.matched_filters.get(k) == "MATCH_FOUND")},
        )
        return _Outcome.ATTACK
    skipped_threats = sorted(THREAT_FILTERS.intersection(verdict.skipped_filters))
    if skipped_threats:
        logger.info("document_scan_skipped", extra={"filters": skipped_threats})
        return _Outcome.SKIPPED
    missing_threats = verdict.not_run(THREAT_FILTERS)
    if missing_threats:
        log_armor_event("model_armor_filter_skipped", phase="pdf")
        logger.warning(
            "document_scan_incomplete",
            extra={"filters": missing_threats, "invocation": verdict.invocation_result},
        )
        return _Outcome.ERROR
    return _Outcome.CLEAN


def _split_refusal(exc: PdfSplitError) -> DocumentNotScannableError:
    """What the client reads when a PDF cannot be cut into scannable parts."""
    if isinstance(exc, PdfPageTooLargeError):
        reason = (
            f"La pagina {exc.page_number} di questo PDF è troppo pesante per essere controllata "
            "(per esempio una scansione ad alta risoluzione o con molte immagini). Carica quella pagina "
            "come foto, oppure salva il PDF in una qualità più bassa."
        )
    elif isinstance(exc, PdfUnreadableError):
        reason = (
            "Non riusciamo ad aprire questo PDF: potrebbe essere danneggiato o protetto da password. "
            "Salvalo di nuovo senza password e riprova."
        )
    elif isinstance(exc, PdfHasAttachmentsError):
        reason = (
            "Questo PDF contiene altri file allegati al suo interno, che non possiamo controllare. "
            "Esportalo senza allegati e riprova."
        )
    elif isinstance(exc, PdfTooManyPartsError):
        reason = (
            "Questo PDF ha troppe pagine o troppe immagini per essere controllato. "
            "Dividilo in più file più piccoli e riprova."
        )
    else:
        reason = "Questo PDF è troppo complesso per essere controllato. Dividilo in più file più piccoli e riprova."
    return DocumentNotScannableError(message=with_contact(reason))


def _scan_unavailable() -> DocumentScanUnavailableError:
    return DocumentScanUnavailableError(
        message=with_contact(
            "Il controllo dei documenti non è disponibile in questo momento. Riprova tra qualche minuto."
        )
    )


async def _scan_parts(service: ModelArmorService, content: bytes) -> tuple[list[bytes], _Outcome]:
    try:
        async with _splits:
            parts = await asyncio.to_thread(split_for_scan, content, timeout=SPLIT_TIMEOUT_SECONDS)
    except PdfSplitError as exc:
        logger.warning("document_split_refused", extra={"reason": type(exc).__name__})
        raise _split_refusal(exc) from exc
    outcomes = await asyncio.gather(*(asyncio.to_thread(_scan_sync, service, part) for part in parts))
    return parts, max(outcomes, default=_Outcome.UNSCANNABLE)


async def ensure_pdf_is_safe(content: bytes) -> list[bytes]:
    """The PDF(s) the model may read, exactly as scanned; raise if none.

    One scan: `[content]`. Split: the scanned parts, in page order.
    DocumentRejectedError: an attack or active content found.
    DocumentNotScannableError: it could not be scanned (the message says why).
    DocumentScanUnavailableError: no answer (retry).
    """
    digest = hashlib.sha256(content).hexdigest()
    if digest in _clean_digests:
        _clean_digests.move_to_end(digest)
        return [content]

    # Structural check on EVERY PDF (including <= 4 MB and even when Model Armor
    # is disabled): reject encrypted/corrupt PDFs, embedded attachments, and
    # active JavaScript/Launch actions before storage or model ingestion.
    try:
        async with _splits:
            await asyncio.to_thread(inspect_pdf_structure, content, timeout=SPLIT_TIMEOUT_SECONDS)
    except PdfActiveContentError as exc:
        logger.warning("document_structure_rejected", extra={"reason": type(exc).__name__})
        raise DocumentRejectedError(
            message=with_contact("Questo documento non può essere usato. Prova con un altro file.")
        ) from exc
    except PdfSplitError as exc:
        logger.warning("document_structure_unscannable", extra={"reason": type(exc).__name__})
        raise _split_refusal(exc) from exc

    service = get_model_armor_service()
    if service is None:
        if settings.ENV == "production":
            raise _scan_unavailable()
        return [content]  # local development: the structural check only

    started = time.perf_counter()
    scanned = [content]
    # The client is synchronous: off the event loop.
    outcome = (
        _Outcome.SKIPPED
        if len(content) > MAX_SCANNED_DOCUMENT_SIZE
        else await asyncio.to_thread(_scan_sync, service, content)
    )
    # Only "too large" or "too many images" is split: a file Model Armor refuses
    # as input stays refused (pypdf's lenient repair must not rescue it).
    if outcome is _Outcome.SKIPPED:
        # Too large or too many images for one scan: part by part.
        scanned, outcome = await _scan_parts(service, content)
    elapsed_ms = round((time.perf_counter() - started) * 1000)

    if outcome is _Outcome.ATTACK:
        raise DocumentRejectedError(message=with_contact("Questo documento non può essere usato. Prova con un altro file."))
    if outcome in (_Outcome.UNSCANNABLE, _Outcome.SKIPPED):
        raise DocumentNotScannableError(
            message=with_contact("Non riusciamo a controllare questo PDF. Prova con un PDF più semplice o salvalo di nuovo.")
        )
    if outcome is _Outcome.ERROR:
        raise _scan_unavailable()

    if len(scanned) == 1 and scanned[0] is content:
        _remember_clean(digest)
    logger.info("document_scan_clean", extra={"ms": elapsed_ms, "parts": len(scanned)})
    return scanned
