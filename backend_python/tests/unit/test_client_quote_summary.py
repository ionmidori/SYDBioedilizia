"""The quote as the client reads it (T5): works in words with the total of each line,
an amount per room, "Non compreso". Quantities, units, unit prices and codes are SYD's."""
import pytest
from src.core.money import sum_amounts, to_cents
from src.services.client_quote_summary import (
    COMMON_WORKS_LABEL,
    PHRASES,
    client_view,
    describe,
    not_included,
    quote_sections,
    shows_not_included,
)
from src.services.price_book_update import load_update
from src.services.pricing_service import PricingService
from tests.unit.new_price_book import new_book

# Old codes too: quotes made before card L4 keep their lines.
PRICE_BOOK = {item["sku"]: item for item in new_book()}


def _line(sku: str, total: float = 100.0, room_id: str | None = None, **extra: object) -> dict:
    description = extra.pop("description", None) or PRICE_BOOK.get(sku, {}).get("description") or sku
    return {"sku": sku, "description": description, "unit": "mq", "qty": 7.35, "unit_price": 31.5,
            "total": total, "room_id": room_id, "ai_reasoning": "mq * 1.05", "price_source": None, **extra}


def _room(room_id: str, label: str, room_type: str = "bagno", **extra: object) -> dict:
    return {"room_id": room_id, "room_label": label, "room_type": room_type, "room_subtotal": 0.0, **extra}


# ── Words ────────────────────────────────────────────────────────────────────


def test_every_price_book_code_has_a_phrase_without_figures():
    assert set(PHRASES) == set(PRICE_BOOK)
    for sku, phrase in PHRASES.items():
        assert phrase and not any(char.isdigit() for char in phrase), sku
        assert describe(_line(sku)) == phrase


def test_a_line_added_by_the_team_is_described():
    """A line without a known code is never hidden: it says what the team wrote."""
    assert describe(_line("MAN-1", description="Vespaio aerato")) == "Vespaio aerato"


def test_a_line_rewritten_by_the_team_keeps_its_text():
    rewritten = _line("PAV-001", description="Posa gres in diagonale nel corridoio", manual_override=True)
    assert describe(rewritten) == "Posa gres in diagonale nel corridoio"


def test_new_words_in_the_price_book_keep_the_phrase_and_the_exclusion():
    """The admin can reword a line of the price book: a quote priced with the new words,
    or with words since changed, still says what the client buys."""
    line = _line("PAV-001", description="Posa gres (testo nuovo del listino)")
    assert describe(line) == PHRASES["PAV-001"]
    assert not_included([line]) == ["Piastrelle e stucco per le fughe"]


def test_an_edited_line_with_the_words_of_the_live_price_book_keeps_its_phrase(monkeypatch):
    live = [{**PRICE_BOOK["PAV-001"], "description": "Posa gres (testo nuovo del listino)"}]
    monkeypatch.setattr(PricingService, "load_price_book", classmethod(lambda cls: live))
    edited_quantity = _line("PAV-001", description=live[0]["description"], manual_override=True)
    assert describe(edited_quantity) == PHRASES["PAV-001"]
    assert not_included([edited_quantity]) == ["Piastrelle e stucco per le fughe"]


def _old_words() -> list[tuple[str, str]]:
    """The words the price book had before card L4, for the codes it rewords or retires."""
    update = load_update()
    return [
        *((c.sku, c.was.description) for c in update.price_changes if c.was.description),
        *((sku, was.description) for sku, was in update.retired.items() if was.description),
    ]


@pytest.mark.parametrize(("sku", "words"), _old_words())
def test_old_quotes_keep_their_phrases(sku, words):
    """A line the team edited before card L4 has the words of the price book of then."""
    assert describe(_line(sku, description=words, manual_override=True)) == PHRASES[sku]


# ── "Non compreso" ───────────────────────────────────────────────────────────


def test_not_included_lists_the_supplies_of_the_works_present_once():
    items = [_line("IMP-ID-005"), _line("PAV-001"), _line("BAG-RIV-001")]
    assert not_included(items) == ["Piastrelle e stucco per le fughe", "Scaldabagno"]


@pytest.mark.parametrize("sku", ["BAG-SAN-001", "BAG-BOX-001", "PIT-001", "PAV-002"])
def test_not_included_never_lists_what_the_price_book_supplies(sku):
    assert not_included([_line(sku)]) == []


@pytest.mark.parametrize(("sku", "label"), [
    ("BAG-POSA-001", "Sanitari, box doccia e rubinetteria"),
    ("BAG-PIATTO-001", "Piatto doccia"),
    ("CUC-RIV-001", "Piastrelle e stucco per le fughe"),
    ("TERM-RAD-002", "Termosifoni"),
    ("INF-POR-004", "Porte interne"),
    ("INF-SOG-001", "Soglie"),
])
def test_fixtures_are_not_included(sku, label):
    """The new codes price the fitting alone: the client buys what is fitted."""
    assert not_included([_line(sku)]) == [label]


def test_a_rewritten_line_excludes_nothing():
    rewritten = _line("PAV-001", description="Fornitura e posa del gres scelto", manual_override=True)
    assert not_included([rewritten]) == []


@pytest.mark.parametrize("quote,expected", [
    ({"status": "draft"}, True),
    ({"status": "pending_review", "pdf_blob_path": "projects/p/quotes/q_r1.pdf"}, True),  # an older version's PDF
    ({"status": "approved"}, True),  # the PDF is not rendered yet
    ({"status": "approved", "pdf_blob_path": "projects/p/quotes/client/q_r2.pdf"}, True),
    ({"status": "approved", "pdf_blob_path": "projects/p/quotes/q_r2.pdf"}, False),
    ({"status": "sent", "pdf_blob_path": "projects/p/quotes/client/q_r2.pdf"}, True),
    ({"status": "sent", "pdf_blob_path": "projects/p/quotes/q_r2.pdf"}, False),
    ({"status": "sent"}, False),  # the oldest quotes, sent without a recorded path
])
def test_the_site_lists_the_exclusions_only_if_the_pdf_of_that_version_does(quote, expected):
    assert shows_not_included(quote) is expected


# ── Amounts and contract ─────────────────────────────────────────────────────


def test_the_room_amounts_add_up_to_the_subtotal():
    rooms = [_room("bagno1", "Bagno"), _room("cucina1", "Cucina", "cucina"), _room("generale", "Generale", "altro")]
    items = [
        _line("PAV-001", 0.1, "bagno1"), _line("PIT-001", 0.2, "bagno1"), _line("MUR-005", 1234.56, "cucina1"),
        _line("SMAL-001", 380.0, "generale"), _line("SC-002", 0.33, "a-room-that-is-gone"), _line("SC-001", 0.01),
    ]
    view = client_view(items, rooms)

    amounts = {room["room_id"]: to_cents(room["room_subtotal"]) for room in view.rooms}
    assert amounts == {"bagno1": to_cents("0.30"), "cucina1": to_cents("1234.56"), "generale": to_cents("380.34")}
    assert sum_amounts(amounts.values()) == sum_amounts(item["total"] for item in items)
    assert [line["room_id"] for line in view.items] == ["bagno1", "bagno1", "cucina1", "generale", "generale", "generale"]
    assert view.rooms[-1]["room_label"] == COMMON_WORKS_LABEL == "Lavori comuni a tutta la casa"


def test_lines_of_no_room_get_the_common_works_section():
    view = client_view([_line("PIT-001", 10.0, "bagno1"), _line("SC-001", 5.0)], [_room("bagno1", "Bagno")])
    assert [(r["room_id"], r["room_label"], to_cents(r["room_subtotal"])) for r in view.rooms] == [
        ("bagno1", "Bagno", to_cents(10)), ("generale", COMMON_WORKS_LABEL, to_cents(5)),
    ]


def test_the_client_lines_carry_no_code_unit_quantity_or_unit_price():
    view = client_view([_line("PAV-001", 231.53, price_source="Prezzario", manual_override=True)], [])
    [line] = view.items
    assert (line["sku"], line["unit"], line["qty"], line["unit_price"]) == ("", "", 0.0, 0.0)
    assert line["total"] == 231.53
    assert line["description"] == PHRASES["PAV-001"]
    assert line["ai_reasoning"] is None and line["price_source"] is None and line["manual_override"] is False
    assert view.rooms == [] and line["room_id"] is None
    assert view.not_included == ["Piastrelle e stucco per le fughe"]


def test_the_client_does_not_read_the_volume_of_the_debris():
    [line] = client_view([_line("SMAL-001", 380.0, debris_mc=4.83)], []).items
    assert line["debris_mc"] is None


def test_the_pdf_sections_are_the_rooms_with_lines():
    rooms = [_room("bagno1", "Bagno"), _room("camera1", "Camera", "camera")]
    sections = quote_sections([_line("PIT-001", 10.0, "bagno1")], rooms)
    assert [(room["room_label"], [line["sku"] for line in lines]) for room, lines in sections] == [("Bagno", ["PIT-001"])]
    assert quote_sections([_line("PIT-001")], []) == []


def test_windows_and_french_windows_read_apart() -> None:
    view = client_view([_line("INF-FIN-003", 1344), _line("INF-PFI-001", 960)], [])

    assert [(item["description"], item["total"]) for item in view.items] == [
        ("Finestre in PVC a battente, fornite e montate, con smaltimento delle vecchie", 1344),
        ("Porte-finestre in PVC a battente, fornite e montate, con smaltimento delle vecchie", 960),
    ]


def test_the_client_never_reads_the_reference() -> None:
    from tests.unit.test_package_content import _windows

    expansion = _windows("if_legno")

    assert any("Riferimento" in w.message for w in expansion.warnings)
    seen = [*(work.work for work in expansion.manual_work), *(line.reasoning for line in expansion.lines)]
    assert not any("Riferimento" in text or "€" in text for text in seen)
