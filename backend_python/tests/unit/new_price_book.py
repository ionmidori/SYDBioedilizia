"""The price books of card L4, for tests: the bundled one and the one before it."""
from typing import Any

from src.services import price_book
from src.services.price_book_update import load_update

# The lines card L4 takes out of the price book, as the bundled one had them.
_RETIRED: list[dict[str, Any]] = [
    {"sku": "DEM-006", "description": "Rimozione sanitari completi (WC + bidet + lavabo)", "unit": "ps",
     "unit_price": 120.0, "category": "Demolizioni", "subcategory": "Sanitari", "vat_agevolata": True,
     "min_qty": 1.0, "max_qty": 10.0, "tags": ["demolizione", "sanitari", "bagno", "wc"], "range_min": 110.0,
     "range_max": 140.0},
    {"sku": "MUR-001", "description": "Costruzione tramezzi in cartongesso (lastra singola, senza isolamento)",
     "unit": "mq", "unit_price": 45.0, "category": "Opere Murarie", "subcategory": "Partizioni",
     "vat_agevolata": True, "min_qty": 1.0, "max_qty": 500.0, "tags": ["muratura", "cartongesso", "tramezzi"],
     "range_min": 40.0, "range_max": 60.0},
    {"sku": "IMP-ID-002", "description": "Fornitura e posa piatto doccia con scarico a pavimento e piletta",
     "unit": "cad", "unit_price": 320.0, "category": "Impianto Idraulico", "subcategory": "Doccia",
     "vat_agevolata": True, "min_qty": 1.0, "max_qty": 5.0, "tags": ["idraulico", "doccia", "piatto"],
     "range_min": 270.0, "range_max": 420.0},
    {"sku": "BAG-SAN-001", "description": "Fornitura e posa sanitari completi (WC, bidet, lavabo con colonna)",
     "unit": "ps", "unit_price": 550.0, "category": "Bagno", "subcategory": "Sanitari", "vat_agevolata": True,
     "min_qty": 1.0, "max_qty": 10.0, "tags": ["bagno", "sanitari", "wc", "bidet", "lavabo"], "range_min": 410.0,
     "range_max": 820.0},
    {"sku": "BAG-BOX-001", "description": "Fornitura e posa box doccia in vetro temperato (80x80 o su misura)",
     "unit": "cad", "unit_price": 650.0, "category": "Bagno", "subcategory": "Doccia", "vat_agevolata": True,
     "min_qty": 1.0, "max_qty": 5.0, "tags": ["bagno", "doccia", "box", "vetro"], "range_min": 490.0,
     "range_max": 980.0},
    {"sku": "BAG-IMP-001",
     "description": "Impermeabilizzazione piano doccia/vasca con guaina liquida e tessuto non tessuto",
     "unit": "mq", "unit_price": 55.0, "category": "Bagno", "subcategory": "Impermeabilizzazione",
     "vat_agevolata": True, "min_qty": 1.0, "max_qty": 30.0,
     "tags": ["bagno", "impermeabilizzazione", "guaina", "doccia"], "range_min": 40.0, "range_max": 80.0},
    {"sku": "INF-FIN-001", "description": "Fornitura e posa finestra PVC doppio vetro basso-emissivo (60x120 cm)",
     "unit": "cad", "unit_price": 420.0, "category": "Infissi", "subcategory": "Finestre", "vat_agevolata": True,
     "min_qty": 1.0, "max_qty": 30.0, "tags": ["infisso", "finestra", "PVC", "doppio vetro"], "range_min": 320.0,
     "range_max": 630.0},
    {"sku": "INF-FIN-002",
     "description": "Fornitura e posa finestra alluminio taglio termico triplo vetro (60x120 cm)", "unit": "cad",
     "unit_price": 680.0, "category": "Infissi", "subcategory": "Finestre", "vat_agevolata": True, "min_qty": 1.0,
     "max_qty": 30.0, "tags": ["infisso", "finestra", "alluminio", "triplo vetro"], "range_min": 510.0,
     "range_max": 1020.0},
    {"sku": "INF-POR-001", "description": "Fornitura e posa porta interna battente con telaio e maniglia (80x210)",
     "unit": "cad", "unit_price": 380.0, "category": "Infissi", "subcategory": "Porte interne",
     "vat_agevolata": False, "min_qty": 1.0, "max_qty": 20.0, "tags": ["infisso", "porta", "battente", "interna"],
     "range_min": 280.0, "range_max": 570.0},
    {"sku": "TERM-RAD-001", "description": "Sostituzione radiatore in alluminio (compreso smaltimento vecchio)",
     "unit": "cad", "unit_price": 220.0, "category": "Riscaldamento", "subcategory": "Radiatori",
     "vat_agevolata": True, "min_qty": 1.0, "max_qty": 20.0, "tags": ["riscaldamento", "radiatore", "termosifone"],
     "range_min": 160.0, "range_max": 330.0},
    {"sku": "TERM-CAL-001", "description": "Sostituzione caldaia a condensazione (posa, collaudo, fumi max 5 ml)",
     "unit": "cad", "unit_price": 1200.0, "category": "Riscaldamento", "subcategory": "Caldaie",
     "vat_agevolata": True, "min_qty": 1.0, "max_qty": 3.0, "tags": ["riscaldamento", "caldaia", "condensazione"],
     "range_min": 900.0, "range_max": 1800.0},
]


def new_book() -> list[dict[str, Any]]:
    """The new codes beside the old ones, which stay until the script retires them."""
    return [*price_book.seed_items(), *(dict(item) for item in _RETIRED)]


def old_book() -> list[dict[str, Any]]:
    """The price book before card L4, as an admin still has it saved."""
    update = load_update()
    new = {n.item.sku for n in update.new_items}
    was = {c.sku: c.was.model_dump(exclude_unset=True) for c in update.price_changes}
    return [{**item, **was.get(item["sku"], {})} for item in new_book() if item["sku"] not in new]
