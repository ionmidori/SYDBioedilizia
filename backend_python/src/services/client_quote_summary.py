"""The quote as the client reads it: every work in words with its total, an amount
per room and what is not included. Quantities, units, unit prices and price-book
codes are the team's.

Pure functions: the PDF and every client response (quote, history, room sheet)
build the client's version here, so they cannot say different things.

A line is told with the fixed phrase of its code unless the team added or rewrote
it: then it keeps its own words, and nothing is deduced from it.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from src.core.money import sum_amounts, to_json_number
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.price_book import seed_items
from src.services.price_book_update import load_update
from src.services.pricing_service import PricingService

COMMON_WORKS_LABEL = "Lavori comuni a tutta la casa"

# A PDF in the client's form is stored in this folder: the site lists the exclusions
# only next to a PDF that lists them too (the file name the client downloads is the same).
CLIENT_PDF_FOLDER = "quotes/client"

# One phrase per price-book code, with no figure in it. A new code needs its phrase
# (test_every_price_book_code_has_a_phrase_without_figures).
PHRASES: dict[str, str] = {
    "DEM-001": "Demolizione dei tramezzi interni",
    "DEM-002": "Rimozione del pavimento esistente e del massetto",
    "DEM-003": "Rimozione del rivestimento in piastrelle delle pareti",
    "DEM-004": "Rimozione di infissi e porte esterne",
    "DEM-005": "Rimozione delle porte interne",
    "DEM-006": "Rimozione dei sanitari",
    "DEM-007": "Rimozione della vasca o del box doccia",
    "DEM-008": "Smontaggio e smaltimento della cucina esistente",
    "DEM-009": "Smontaggio dei sanitari da conservare",
    "DEM-010": "Smontaggio e rimontaggio della cucina esistente",
    "MUR-001": "Nuovi tramezzi in cartongesso",
    "MUR-002": "Nuovi tramezzi in cartongesso con isolamento acustico",
    "MUR-003": "Apertura in parete portante con rinforzo metallico",
    "MUR-004": "Intonaco delle pareti",
    "MUR-005": "Rasatura delle pareti, pronte per la pittura",
    "MUR-006": "Nuove pareti in cartongesso finite",
    "MUR-007": "Nuove pareti in pannelli tipo Alfa",
    "MUR-008": "Rasatura delle pareti con ZL e stucco",
    "IMP-EL-001": "Punti luce completi",
    "IMP-EL-002": "Nuovo quadro elettrico generale",
    "IMP-EL-003": "Prese di forza per lavatrice, lavastoviglie e forno",
    "IMP-EL-004": "Linea elettrica dedicata per caldaia o scaldabagno",
    "IMP-EL-005": "Impianto citofonico o videocitofonico",
    "IMP-EL-006": "Prese per antenna TV e rete dati",
    "IMP-ID-001": "Punti acqua completi di carico e scarico",
    "IMP-ID-002": "Fornitura e posa del piatto doccia con scarico",
    "IMP-ID-003": "Spostamento della colonna di scarico del bagno",
    "IMP-ID-004": "Sostituzione dei miscelatori di lavabo, bidet e doccia",
    "IMP-ID-005": "Posa dello scaldabagno elettrico",
    "BAG-SAN-001": "Fornitura e posa dei sanitari (WC, bidet e lavabo)",
    "BAG-SAN-002": "Sostituzione del WC sospeso con cassetta a incasso",
    "BAG-BOX-001": "Fornitura e posa del box doccia in vetro",
    "BAG-RIV-001": "Posa delle piastrelle alle pareti del bagno",
    "BAG-IMP-001": "Impermeabilizzazione della zona doccia o vasca",
    "BAG-MOB-001": "Fornitura e posa del mobile da bagno con specchio e luce",
    "BAG-POSA-001": "Posa di sanitari, box doccia e rubinetteria",
    "BAG-PIATTO-001": "Posa del piatto doccia con scarico",
    "BAG-IMP-002": "Impermeabilizzazione della zona doccia",
    "CUC-TOP-001": "Posa del piano di lavoro in laminato",
    "CUC-TOP-002": "Posa del piano di lavoro in pietra o quarzo",
    "CUC-EL-001": "Presa di forza per il piano cottura a induzione",
    "CUC-EL-002": "Posa e collegamento della cappa",
    "CUC-GAS-001": "Allacciamento del gas al piano cottura",
    "CUC-ID-001": "Punto acqua della cucina, con carico e scarico",
    "CUC-RIV-001": "Posa del paraschizzi della cucina",
    "PAV-001": "Posa del pavimento in ceramica o gres",
    "PAV-002": "Posa del parquet con battiscopa",
    "PAV-003": "Posa del pavimento in grandi lastre",
    "PAV-004": "Nuovo massetto sotto il pavimento",
    "PAV-005": "Pavimento in resina o microcemento",
    "PAV-006": "Posa del battiscopa",
    "PIT-001": "Tinteggiatura di pareti e soffitti con pittura lavabile bianca",
    "PIT-002": "Pittura traspirante antimuffa",
    "PIT-003": "Pittura a calce naturale",
    "PIT-004": "Verniciatura degli infissi interni in legno",
    "INF-FIN-001": "Fornitura e posa di finestre in PVC con doppio vetro",
    "INF-FIN-002": "Fornitura e posa di finestre in alluminio con triplo vetro",
    "INF-FIN-003": "Finestre in PVC a battente, fornite e montate, con smaltimento delle vecchie",
    "INF-PFI-001": "Porte-finestre in PVC a battente, fornite e montate, con smaltimento delle vecchie",
    "INF-CTR-001": "Controtelaio delle finestre",
    "INF-SOG-001": "Montaggio delle soglie",
    "INF-POR-001": "Fornitura e posa di porte interne a battente",
    "INF-POR-002": "Fornitura e posa di porte scorrevoli a scomparsa",
    "INF-POR-003": "Porta blindata di ingresso, con le opere murarie",
    "INF-POR-004": "Montaggio delle porte interne",
    "TERM-RAD-001": "Sostituzione dei radiatori",
    "TERM-RAD-002": "Sostituzione dei termosifoni nella stessa posizione",
    "TERM-PAV-001": "Riscaldamento a pavimento",
    "TERM-CAL-001": "Sostituzione della caldaia a condensazione",
    "TERM-CAL-002": "Montaggio della caldaia, con rimozione della vecchia",
    "TERM-CAL-003": "Fornitura della caldaia a condensazione",
    "TERM-FANCOIL-001": "Posa e collegamento di fan coil",
    "CLIM-001": "Climatizzatore con unità interna ed esterna, posa compresa",
    "CLIM-002": "Installazione del climatizzatore con più unità interne",
    "CS-001": "Controsoffitto in cartongesso",
    "CS-002": "Controsoffitto in cartongesso con isolamento termico e acustico",
    "CS-003": "Controparete in cartongesso rasata",
    "ISO-TERM-001": "Cappotto termico esterno",
    "ISO-TERM-002": "Isolamento interno delle pareti con intonaco finito",
    "IDR-IMP-001": "Impermeabilizzazione di terrazzo o lastrico",
    "IDR-IMP-002": "Trattamento contro l'umidità di risalita",
    "SMAL-001": "Smaltimento delle macerie con container e trasporto in discarica",
    "SMAL-002": "Smaltimento di elettrodomestici e rifiuti speciali",
    "SMAL-003": "Trasporto delle macerie in discarica",
    "SC-001": "Ponteggio o trabattello per i lavori in altezza",
    "SC-002": "Protezione di pareti e pavimenti durante i lavori",
}

# What the client buys: the price book sells only the laying of these (T1). In the
# order the list is written in. The old codes of bathroom fixtures and shower box
# were sold with their supply (BAG-SAN-001, BAG-BOX-001), so they are never listed.
_SUPPLY_EXCLUDED: tuple[tuple[str, frozenset[str]], ...] = (
    ("Piastrelle e stucco per le fughe", frozenset({"PAV-001", "PAV-003", "BAG-RIV-001", "CUC-RIV-001"})),
    ("Sanitari, box doccia e rubinetteria", frozenset({"BAG-POSA-001"})),
    ("Piatto doccia", frozenset({"BAG-PIATTO-001"})),
    ("Piano di lavoro della cucina", frozenset({"CUC-TOP-001", "CUC-TOP-002"})),
    ("Cappa aspirante", frozenset({"CUC-EL-002"})),
    ("Scaldabagno", frozenset({"IMP-ID-005"})),
    ("Apparecchi del climatizzatore a più unità", frozenset({"CLIM-002"})),
    ("Termosifoni", frozenset({"TERM-RAD-002"})),
    ("Porte interne", frozenset({"INF-POR-004"})),
    ("Soglie", frozenset({"INF-SOG-001"})),
)


@cache
def _seed_words() -> dict[str, frozenset[str]]:
    """Code -> its descriptions: the bundled one and the ones of before card L4."""
    update = load_update()
    worded = [
        *((entry["sku"], entry["description"]) for entry in seed_items()),
        *((change.sku, change.was.description) for change in update.price_changes),
        *((sku, was.description) for sku, was in update.retired.items()),
    ]
    words: dict[str, set[str]] = {}
    for sku, description in worded:
        if description:
            words.setdefault(sku, set()).add(description.strip())
    return {sku: frozenset(found) for sku, found in words.items()}


def _book_code(item: Mapping[str, Any]) -> str | None:
    """The line's code while it says what the price book says, else None.

    A line no admin touched (`manual_override`) carries the price book's words, even
    ones reworded since. A touched one keeps its code only with the bundled or the
    live wording: an edit of its quantity is not a rewrite."""
    sku = str(item.get("sku") or "")
    if sku not in PHRASES:
        return None
    if not item.get("manual_override"):
        return sku
    words = str(item.get("description") or "").strip()
    live = (str(entry.get("description") or "").strip()
            for entry in PricingService.load_price_book() if entry.get("sku") == sku)
    return sku if words and (words in _seed_words().get(sku, ()) or words in live) else None


def describe(item: Mapping[str, Any]) -> str:
    """The work of a line, as the client reads it."""
    code = _book_code(item)
    return PHRASES.get(code or "") or str(item.get("description") or "")


def not_included(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """The supplies the client buys for the works quoted."""
    codes = {_book_code(item) for item in items}
    return [label for label, supply_less in _SUPPLY_EXCLUDED if supply_less & codes]


def shows_not_included(quote: Mapping[str, Any]) -> bool:
    """False when the PDF of the version shown was written before the client's form."""
    status = quote.get("status")
    if status not in ("approved", "sent"):
        return True  # no PDF of this version yet
    path = quote.get("pdf_blob_path")
    if path:
        return f"/{CLIENT_PDF_FOLDER}/" in str(path)
    return status == "approved"


def _by_room(
    items: Sequence[Mapping[str, Any]], rooms: Sequence[Mapping[str, Any]]
) -> list[tuple[dict[str, Any], list[Mapping[str, Any]]]]:
    """Every room of the quote with its lines and its amount, the sum of them. A line
    of no room, or of an unknown one, is a common work."""
    sections = [(dict(room), []) for room in rooms if room.get("room_id")]
    if not sections:
        return []
    lines: dict[str, list[Mapping[str, Any]]] = {room["room_id"]: found for room, found in sections}
    common: list[Mapping[str, Any]] = lines.get(DEFAULT_ROOM_ID, [])
    for item in items:
        lines.get(str(item.get("room_id")), common).append(item)
    if common and DEFAULT_ROOM_ID not in lines:
        sections.append(({"room_id": DEFAULT_ROOM_ID, "room_type": "altro"}, common))
    for room, found in sections:
        if room["room_id"] == DEFAULT_ROOM_ID:
            room["room_label"] = COMMON_WORKS_LABEL
        room["room_subtotal"] = to_json_number(sum_amounts(item.get("total") or 0 for item in found))
    return sections


def quote_sections(
    items: Sequence[Mapping[str, Any]], rooms: Sequence[Mapping[str, Any]]
) -> list[tuple[dict[str, Any], list[Mapping[str, Any]]]]:
    """The sections printed on the document: the rooms that have lines (none for a
    quote without rooms)."""
    return [(room, lines) for room, lines in _by_room(items, rooms) if lines]


@dataclass(frozen=True)
class ClientView:
    items: list[dict[str, Any]]
    rooms: list[dict[str, Any]]
    not_included: list[str]


def _client_line(item: Mapping[str, Any], room_id: str | None) -> dict[str, Any]:
    """A line for the client. Code, unit, quantity and unit price stay in the shape,
    blank, for the pages already open; only the total is theirs."""
    return {
        **item,
        "sku": "",
        "description": describe(item),
        "unit": "",
        "qty": 0.0,
        "unit_price": 0.0,
        "ai_reasoning": None,
        "price_source": None,
        "debris_mc": None,
        "manual_override": False,
        "room_id": room_id,
    }


def client_view(items: Sequence[Mapping[str, Any]], rooms: Sequence[Mapping[str, Any]]) -> ClientView:
    """Lines, rooms and exclusions of a quote as the client is served them."""
    sections = _by_room(items, rooms)
    section_of = {id(item): room["room_id"] for room, lines in sections for item in lines}
    served = [_client_line(item, section_of.get(id(item), item.get("room_id"))) for item in items]
    return ClientView(items=served, rooms=[room for room, _ in sections], not_included=not_included(items))
