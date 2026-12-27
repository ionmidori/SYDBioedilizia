"""Which price-book items and packages a room may contain (P0.3, F-05).

Bathroom items (BAG-*) belong to a bathroom, kitchen items (CUC-*) to a kitchen
(or a living room with an open kitchen); a room of type "altro" may hold both,
and a unit with no room type ("Generale", a chat without rooms) is not
constrained. Read by the InsightEngine schema (the model is not offered the
wrong items) and by the expansion (a wrong item that still arrives is quoted by
hand). Pure: no I/O.

To review with the SYD technician's answers on the packages (decision D2,
docs/PLANS/2026-12-03-decisioni-tecnico-pacchetti.md).
"""
from collections.abc import Iterable, Mapping

from src.schemas.assembly_library import Assembly

# SKU prefix → (the domain's name in the team's messages, the room types it belongs to).
SKU_DOMAINS: Mapping[str, tuple[str, frozenset[str]]] = {
    "BAG-": ("bagno", frozenset({"bagno", "altro"})),
    "CUC-": ("cucina", frozenset({"cucina", "soggiorno", "altro"})),
}


def _domain(sku: str) -> tuple[str, frozenset[str]] | None:
    return next((domain for prefix, domain in SKU_DOMAINS.items() if sku.startswith(prefix)), None)


def sku_domain(sku: str) -> str | None:
    """The room the SKU is made for ("bagno", "cucina"), None for an item of any room."""
    domain = _domain(sku)
    return domain[0] if domain is not None else None


def sku_allowed(sku: str, room_type: str | None) -> bool:
    """Whether the SKU may be quoted in a room of this type (no type: always)."""
    domain = _domain(sku)
    return room_type is None or domain is None or room_type in domain[1]


def allowed_skus(skus: Iterable[str], room_type: str | None) -> tuple[str, ...]:
    """The SKUs a room of this type may contain, sorted, once each."""
    return tuple(sorted({sku for sku in skus if sku_allowed(sku, room_type)}))


def assembly_allowed(assembly: Assembly, room_type: str | None) -> bool:
    """Whether the package fits a room of this type: one of its `room_types`, if it names
    them, and every one of its items does."""
    if room_type is not None and assembly.room_types is not None and room_type not in assembly.room_types:
        return False
    return all(sku_allowed(item.sku, room_type) for phase in assembly.phases for item in phase.skus)


def excluded_domains(room_type: str | None) -> list[tuple[str, str]]:
    """(prefix, domain name) of the items a room of this type may not contain."""
    if room_type is None:
        return []
    return [(prefix, name) for prefix, (name, rooms) in SKU_DOMAINS.items() if room_type not in rooms]
