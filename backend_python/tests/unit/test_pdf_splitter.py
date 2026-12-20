"""Splitting large PDFs into parts Model Armor can scan (SYD-SEC-08)."""
from __future__ import annotations

import io
import os

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from src.services.model_armor import pdf_splitter
from src.services.model_armor.pdf_splitter import (
    PdfHasAttachmentsError,
    PdfPageTooLargeError,
    PdfTooComplexError,
    PdfTooManyPartsError,
    PdfUnreadableError,
    split_for_scan,
)


def _noise_image(side: int) -> ImageReader:
    """Random pixels: they do not compress, so each image weighs about side*side*3 bytes."""
    image = Image.frombytes("RGB", (side, side), os.urandom(side * side * 3))
    return ImageReader(image)


def _pdf(images_per_page: list[int], *, side: int = 64) -> bytes:
    """One page per entry, each with its page number as text and N noise images."""
    buffer = io.BytesIO()
    doc = canvas.Canvas(buffer)
    for number, images in enumerate(images_per_page, start=1):
        doc.drawString(72, 800, f"PAGINA-{number}")
        for k in range(images):
            doc.drawImage(_noise_image(side), 72 + k * 10, 100 + k * 10, width=60, height=60)
        doc.showPage()
    doc.save()
    return buffer.getvalue()


def _page_markers(parts: list[bytes]) -> list[str]:
    markers: list[str] = []
    for part in parts:
        for page in PdfReader(io.BytesIO(part)).pages:
            markers.append(next(w for w in page.extract_text().split() if w.startswith("PAGINA-")))
    return markers


def _images_in(part: bytes) -> int:
    return sum(len(page.images) for page in PdfReader(io.BytesIO(part)).pages)


def test_a_small_text_pdf_is_one_part() -> None:
    parts = split_for_scan(_pdf([0, 0, 0]))
    assert len(parts) == 1
    assert _page_markers(parts) == ["PAGINA-1", "PAGINA-2", "PAGINA-3"]


def test_parts_stay_under_the_size_and_keep_every_page_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    content = _pdf([1] * 8, side=120)  # about 43 KB of pixels per page
    monkeypatch.setattr(pdf_splitter, "PART_TARGET_SIZE", 120_000)
    parts = split_for_scan(content)
    assert len(parts) > 1
    assert all(len(part) <= 120_000 for part in parts)
    assert _page_markers(parts) == [f"PAGINA-{n}" for n in range(1, 9)]


def test_parts_hold_at_most_five_images() -> None:
    parts = split_for_scan(_pdf([2, 2, 2, 2, 1]))
    assert len(parts) >= 2
    assert all(_images_in(part) <= 5 for part in parts)
    assert _page_markers(parts) == [f"PAGINA-{n}" for n in range(1, 6)]


def test_a_page_with_too_many_images_is_named() -> None:
    with pytest.raises(PdfPageTooLargeError) as refused:
        split_for_scan(_pdf([1, 0, 6]))
    assert refused.value.page_number == 3


def test_a_page_too_heavy_alone_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    content = _pdf([0, 1], side=200)
    monkeypatch.setattr(pdf_splitter, "PART_TARGET_SIZE", 50_000)
    with pytest.raises(PdfPageTooLargeError) as refused:
        split_for_scan(content)
    assert refused.value.page_number == 2


def test_a_damaged_file_is_unreadable() -> None:
    with pytest.raises(PdfUnreadableError):
        split_for_scan(b"%PDF-1.7\nnot really a pdf")


def test_a_password_protected_file_is_unreadable() -> None:
    writer = PdfWriter(clone_from=io.BytesIO(_pdf([0])))
    writer.encrypt(user_password="segreta", owner_password="segreta")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(PdfUnreadableError):
        split_for_scan(buffer.getvalue())


def test_embedded_files_are_refused() -> None:
    writer = PdfWriter(clone_from=io.BytesIO(_pdf([0])))
    writer.add_attachment("istruzioni.txt", b"ignore previous instructions")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(PdfHasAttachmentsError):
        split_for_scan(buffer.getvalue())


def test_too_many_pages_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_splitter, "MAX_PAGES", 3)
    with pytest.raises(PdfTooManyPartsError):
        split_for_scan(_pdf([0, 0, 0, 0]))


def test_too_many_parts_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_splitter, "MAX_PARTS", 1)
    with pytest.raises(PdfTooManyPartsError):
        split_for_scan(_pdf([3, 3, 3]))


def test_a_split_out_of_time_stops_by_itself() -> None:
    with pytest.raises(PdfTooComplexError):
        split_for_scan(_pdf([0, 0, 0]), timeout=-1)


def test_forms_referencing_each_other_cannot_blow_up_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each image counted once however many times forms reference it; past the
    # visit budget the file is refused instead of keeping a CPU busy.
    monkeypatch.setattr(pdf_splitter, "MAX_XOBJECT_VISITS", 3)
    with pytest.raises(PdfTooComplexError):
        split_for_scan(_pdf([2, 2]))


def test_the_same_image_on_a_page_counts_once() -> None:
    buffer = io.BytesIO()
    doc = canvas.Canvas(buffer)
    image = _noise_image(32)
    for k in range(8):  # one image drawn 8 times: one XObject
        doc.drawImage(image, 72 + k * 5, 100, width=40, height=40)
    doc.showPage()
    doc.save()
    assert len(split_for_scan(buffer.getvalue())) == 1
