"""Model Armor scan of uploaded PDFs, before they are stored (SYD-SEC-08).

The model reads every document the client uploads, so an instruction hidden in
one is an indirect prompt injection that the chat-text scan never sees.

A document is refused only for the filters that mean an attack or abuse:
prompt injection/jailbreak, malicious URLs, CSAM. Not for the sensitive-data
filter (a contract or an invoice carries tax codes and IBANs by nature) nor the
RAI ones (building documents trip them for nothing).

Availability: a Model Armor outage follows MODEL_ARMOR_FAIL_CLOSED, like the chat
guardrails. A file Model Armor does not scan (more than 5 embedded images, or one
it refuses as input) is refused whatever that setting: accepting it would let
anyone skip the scan on purpose. Uploads stop at 4 MB, Model Armor's size limit
(MAX_DOCUMENT_SIZE).
"""
from __future__ import annotations

import asyncio
import logging
import time

from src.core.exceptions import DocumentNotScannableError, DocumentRejectedError, DocumentScanUnavailableError
from src.services.model_armor.model_armor_client import get_model_armor_service

logger = logging.getLogger(__name__)

_THREAT_FILTERS = frozenset({"pi_and_jailbreak", "malicious_uris", "csam"})
_ERROR_STATES = frozenset({"API_ERROR", "UNEXPECTED_ERROR"})


async def ensure_pdf_is_safe(content: bytes) -> None:
    """Raise DocumentRejectedError if Model Armor finds an attack in the PDF."""
    service = get_model_armor_service()
    if service is None:
        return

    started = time.perf_counter()
    # The client is synchronous: off the event loop.
    verdict = await asyncio.to_thread(service.sanitize_pdf, content)
    elapsed_ms = round((time.perf_counter() - started) * 1000)

    if verdict.filter_match_state == "INVALID_INPUT":
        logger.warning("document_scan_refused_input", extra={"ms": elapsed_ms})
        raise DocumentNotScannableError()

    if verdict.filter_match_state in _ERROR_STATES:
        logger.warning(
            "document_scan_unavailable",
            extra={"state": verdict.filter_match_state, "blocked": verdict.is_blocked, "ms": elapsed_ms},
        )
        if verdict.is_blocked:
            raise DocumentScanUnavailableError()
        return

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

    logger.info("document_scan_clean", extra={"ms": elapsed_ms})
