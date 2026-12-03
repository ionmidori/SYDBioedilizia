"""The client is always told the draft is generated automatically (transparency on the AI,
decision of the user on 3 Dec 2026): the client email, the PDF and the company info's notice
and disclaimer say so. The recipient stays «SYD Bioedilizia» (`test_client_copy.py`)."""
import json
from io import BytesIO
from pathlib import Path

import src
from pypdf import PdfReader
from src.services.email_templates import client_quote_email
from src.services.pdf_service import PdfService
from tests.unit.test_pdf_service_v2 import _quote

DISCLOSURE = "generata automaticamente"
SEED = Path(src.__file__).resolve().parent / "data" / "company_info.seed.json"


def test_the_client_email_says_the_draft_is_generated_automatically() -> None:
    mail = client_quote_email(client_name="Maria", quote_number="PRV-1", grand_total=1000)
    assert DISCLOSURE in mail.text and DISCLOSURE in mail.html


def test_the_pdf_says_the_draft_is_generated_automatically() -> None:
    meta = PdfReader(BytesIO(PdfService().generate_pdf_bytes(_quote()))).metadata
    assert meta is not None and DISCLOSURE in str(meta.subject)


def test_the_company_info_says_the_draft_is_generated_automatically() -> None:
    terms = json.loads(SEED.read_text(encoding="utf-8"))["info"]["quote_terms"]
    assert DISCLOSURE in terms["short_notice"] and DISCLOSURE in terms["disclaimer"]
