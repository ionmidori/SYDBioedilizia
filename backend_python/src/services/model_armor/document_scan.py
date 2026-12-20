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
one it refuses as input) and an error or timeout both refuse it, since a crafted
PDF could cause either on purpose. Only PDF attachments wait for an outage to
end; the chat goes on. Uploads stop at 4 MB, Model Armor's size limit.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict

from src.core.exceptions import DocumentNotScannableError, DocumentRejectedError, DocumentScanUnavailableError
from src.services.model_armor.model_armor_client import get_model_armor_service

logger = logging.getLogger(__name__)

_THREAT_FILTERS = frozenset({"pi_and_jailbreak", "malicious_uris", "csam"})
_ERROR_STATES = frozenset({"API_ERROR", "UNEXPECTED_ERROR"})

# Digests of PDFs found clean on this instance: the chat turn that attaches a
# file just uploaded does not scan it a second time. Bounded; only clean
# results are kept (a refusal is cheap to repeat and must not go stale).
_CLEAN_CACHE_SIZE = 256
_clean_digests: OrderedDict[str, None] = OrderedDict()


def _remember_clean(digest: str) -> None:
    _clean_digests[digest] = None
    _clean_digests.move_to_end(digest)
    while len(_clean_digests) > _CLEAN_CACHE_SIZE:
        _clean_digests.popitem(last=False)


async def ensure_pdf_is_safe(content: bytes) -> None:
    """Raise if the PDF must not reach the model.

    DocumentRejectedError: an attack found. DocumentNotScannableError: Model
    Armor did not scan it. DocumentScanUnavailableError: no answer (retry).
    """
    service = get_model_armor_service()
    if service is None:
        return

    digest = hashlib.sha256(content).hexdigest()
    if digest in _clean_digests:
        _clean_digests.move_to_end(digest)
        return

    started = time.perf_counter()
    # The client is synchronous: off the event loop.
    verdict = await asyncio.to_thread(service.sanitize_pdf, content)
    elapsed_ms = round((time.perf_counter() - started) * 1000)

    if verdict.filter_match_state == "INVALID_INPUT":
        logger.warning("document_scan_refused_input", extra={"ms": elapsed_ms})
        raise DocumentNotScannableError()

    if verdict.filter_match_state in _ERROR_STATES:
        logger.warning("document_scan_unavailable", extra={"state": verdict.filter_match_state, "ms": elapsed_ms})
        raise DocumentScanUnavailableError()

    if verdict.matched_any(_THREAT_FILTERS):
        logger.warning(
            "document_scan_blocked",
            extra={"filters": sorted(k for k in _THREAT_FILTERS if verdict.matched_filters.get(k) == "MATCH_FOUND"),
                   "ms": elapsed_ms},
        )
        raise DocumentRejectedError()

    skipped_threats = sorted(_THREAT_FILTERS.intersection(verdict.skipped_filters))
    if skipped_threats:
        logger.warning("document_scan_skipped", extra={"filters": skipped_threats, "ms": elapsed_ms})
        raise DocumentNotScannableError()

    _remember_clean(digest)
    logger.info("document_scan_clean", extra={"ms": elapsed_ms})
