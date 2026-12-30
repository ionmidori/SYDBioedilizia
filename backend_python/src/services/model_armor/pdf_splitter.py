"""Split a PDF into parts Model Armor can scan (SYD-SEC-08).

Model Armor scans a PDF of at most MAX_SCANNED_DOCUMENT_SIZE with at most
MAX_SCANNED_IMAGES embedded images. A larger plan (CAD exports, scans) is cut
by page into parts within both limits: every page lands in exactly one part,
so the parts together hold every page the model will read.

Pure and synchronous (CPU work): callers run it in a thread.
"""
from __future__ import annotations

import io
import logging
import time

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject

from src.core.media_policy import MAX_SCANNED_DOCUMENT_SIZE, MAX_SCANNED_IMAGES

logger = logging.getLogger(__name__)

# Margin under the scan limit: a part's real size is known only once written.
PART_TARGET_SIZE = int(MAX_SCANNED_DOCUMENT_SIZE * 0.95)
# Bounds against crafted PDFs (each part is one Model Armor call).
MAX_PAGES = 500
MAX_PARTS = 12
_MAX_FORM_DEPTH = 4
_MAX_ACTION_DEPTH = 6
# XObjects looked at in the whole file: forms that reference each other many
# times cannot make the image count blow up.
MAX_XOBJECT_VISITS = 5000
_ACTIVE_ACTION_KEYS = frozenset({"/JavaScript", "/JS", "/Launch"})


class PdfSplitError(Exception):
    """Base: the PDF cannot be split into scannable parts."""


class PdfUnreadableError(PdfSplitError):
    """Damaged, or protected by a password."""


class PdfHasAttachmentsError(PdfSplitError):
    """Embedded files would not travel with the parts: they would go unscanned."""


class PdfActiveContentError(PdfSplitError):
    """Embedded JavaScript or Launch action inside the PDF."""


class PdfTooManyPartsError(PdfSplitError):
    """Too many pages, or too many parts to scan."""


class PdfTooComplexError(PdfSplitError):
    """Too many objects, or the split ran out of time."""


class PdfPageTooLargeError(PdfSplitError):
    """One page alone is over the scan limits; it cannot be cut further."""

    def __init__(self, page_number: int) -> None:
        super().__init__(f"page {page_number} over the scan limits")
        self.page_number = page_number


class _Budget:
    """Visits left and the deadline, shared by one split."""

    def __init__(self, deadline: float) -> None:
        self.visits = MAX_XOBJECT_VISITS
        self.deadline = deadline

    def check_time(self) -> None:
        if time.monotonic() > self.deadline:
            raise PdfTooComplexError("out of time")

    def visit(self) -> None:
        self.visits -= 1
        if self.visits < 0:
            raise PdfTooComplexError("too many objects")


def _count_images(resources: object, budget: _Budget, seen: set[int], depth: int = 0) -> int:
    """Distinct image XObjects of a page, forms included (nested, bounded)."""
    if depth > _MAX_FORM_DEPTH or not isinstance(resources, DictionaryObject):
        return 0
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if xobjects is not None else None
    if not isinstance(xobjects, DictionaryObject):
        return 0
    count = 0
    for ref in xobjects.values():
        budget.visit()
        key = getattr(ref, "idnum", None)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        obj = ref.get_object()
        if not isinstance(obj, DictionaryObject):
            continue
        subtype = obj.get("/Subtype")
        if subtype == "/Image":
            count += 1
        elif subtype == "/Form":
            inner = obj.get("/Resources")
            count += _count_images(inner.get_object() if inner is not None else None, budget, seen, depth + 1)
    return count


def _write(reader: PdfReader, indexes: list[int]) -> bytes:
    writer = PdfWriter()
    for i in indexes:
        writer.add_page(reader.pages[i])
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _open(content: bytes) -> PdfReader:
    try:
        reader = PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfUnreadableError("password protected")
        _ = len(reader.pages)
    except PdfSplitError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise PdfUnreadableError(type(exc).__name__) from exc
    return reader


def _deref(obj: object) -> object:
    getter = getattr(obj, "get_object", None)
    return getter() if callable(getter) else obj


def _inspect_action(obj: object, budget: _Budget, seen: set[int], depth: int = 0) -> None:
    """Reject PDF action dictionaries containing JavaScript or Launch actions."""
    if obj is None or depth > _MAX_ACTION_DEPTH:
        return
    budget.visit()
    key = getattr(obj, "idnum", None)
    if key is not None:
        if key in seen:
            return
        seen.add(key)
    resolved = _deref(obj)
    if isinstance(resolved, ArrayObject):
        for item in resolved:
            _inspect_action(item, budget, seen, depth + 1)
        return
    if not isinstance(resolved, DictionaryObject):
        return

    subtype = resolved.get("/S")
    if subtype is not None and str(subtype) in _ACTIVE_ACTION_KEYS:
        raise PdfActiveContentError(f"active action {subtype}")
    for dangerous_key in _ACTIVE_ACTION_KEYS:
        if dangerous_key in resolved:
            raise PdfActiveContentError(f"active key {dangerous_key}")

    next_action = resolved.get("/Next")
    if next_action is not None:
        _inspect_action(next_action, budget, seen, depth + 1)


def _inspect_additional_actions(aa: object, budget: _Budget, seen: set[int]) -> None:
    resolved = _deref(aa)
    if isinstance(resolved, DictionaryObject):
        for action in resolved.values():
            _inspect_action(action, budget, seen)


def inspect_pdf_structure(content: bytes, *, timeout: float = 10.0) -> None:
    """Inspect any PDF (including <= 4 MB) for unreadable/encrypted files,
    embedded attachments, and active JavaScript/Launch actions.

    Synchronous CPU work — callers run it in a thread.
    """
    budget = _Budget(time.monotonic() + timeout)
    reader = _open(content)
    page_count = len(reader.pages)
    if page_count > MAX_PAGES:
        raise PdfTooManyPartsError(f"{page_count} pages")
    try:
        if reader.attachments:
            raise PdfHasAttachmentsError("embedded files")

        seen: set[int] = set()
        root = _deref(reader.trailer.get("/Root"))
        if isinstance(root, DictionaryObject):
            if "/OpenAction" in root:
                _inspect_action(root.get("/OpenAction"), budget, seen)
            if "/AA" in root:
                _inspect_additional_actions(root.get("/AA"), budget, seen)
            names = _deref(root.get("/Names"))
            if isinstance(names, DictionaryObject):
                if "/JavaScript" in names:
                    raise PdfActiveContentError("catalog JavaScript names")
                if "/EmbeddedFiles" in names:
                    raise PdfHasAttachmentsError("embedded files")

        for page in reader.pages:
            budget.check_time()
            if "/AA" in page:
                _inspect_additional_actions(page.get("/AA"), budget, seen)
            annots = _deref(page.get("/Annots"))
            if isinstance(annots, ArrayObject):
                for annot_ref in annots:
                    budget.visit()
                    annot = _deref(annot_ref)
                    if isinstance(annot, DictionaryObject):
                        if "/A" in annot:
                            _inspect_action(annot.get("/A"), budget, seen)
                        if "/AA" in annot:
                            _inspect_additional_actions(annot.get("/AA"), budget, seen)
    except PdfSplitError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise PdfUnreadableError(type(exc).__name__) from exc


def split_for_scan(content: bytes, *, timeout: float = 20.0) -> list[bytes]:
    """Parts of `content`, each within the scan limits, covering every page in order.

    The deadline is checked between pages and writes, so a split that runs out
    of time stops on its own (a caller's timeout cannot stop a thread).
    """
    budget = _Budget(time.monotonic() + timeout)
    reader = _open(content)
    page_count = len(reader.pages)
    if page_count > MAX_PAGES:
        raise PdfTooManyPartsError(f"{page_count} pages")
    try:
        if reader.attachments:
            raise PdfHasAttachmentsError("embedded files")
        # Groups by image count only (cheap); sizes are measured on the parts.
        groups: list[list[int]] = [[]]
        group_images = 0
        for i, page in enumerate(reader.pages):
            budget.check_time()
            resources = page.get("/Resources")
            images = _count_images(resources.get_object() if resources is not None else None, budget, set())
            if images > MAX_SCANNED_IMAGES:
                raise PdfPageTooLargeError(i + 1)
            if groups[-1] and group_images + images > MAX_SCANNED_IMAGES:
                groups.append([])
                group_images = 0
            groups[-1].append(i)
            group_images += images

        # A part over the size is halved until it fits: about size x log(parts)
        # bytes written in all, never one write per page.
        parts: list[bytes] = []
        pending = groups
        while pending:
            budget.check_time()
            indexes = pending.pop(0)
            data = _write(reader, indexes)
            if len(data) > PART_TARGET_SIZE:
                if len(indexes) == 1:
                    raise PdfPageTooLargeError(indexes[0] + 1)
                half = len(indexes) // 2
                pending[:0] = [indexes[:half], indexes[half:]]
                continue
            parts.append(data)
            if len(parts) > MAX_PARTS:
                raise PdfTooManyPartsError(f"over {MAX_PARTS} parts")
    except PdfSplitError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise PdfUnreadableError(type(exc).__name__) from exc

    logger.info("pdf_split", extra={"pages": page_count, "parts": len(parts)})
    return parts
