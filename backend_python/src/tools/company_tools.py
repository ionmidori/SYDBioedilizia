"""
Company tools (Phase 141): what the agents read about SYD Bioedilizia beyond
the SCHEDA SYD block, decided by code on the company info, never by the model.

- `company_section`: the text of one section of the company info (garanzie,
  pagamenti, ..., the FAQ, Chi siamo), with the FAQ linked to it. A section
  with no text and no FAQ answers SEZIONE_VUOTA: the information is missing
  and the prompt tells the user so, with phone and email (user rule 4).
- `service_area`: SERVITA / NON_SERVITA for a place, on the list of comuni of
  the company info (user rule 1). The model may name the comune a district
  belongs to (Garbatella → Roma): the list still decides.
- `customer_limits`: the "limiti" section, the daily allowances a customer may
  know (uploads, chat messages, renders, quote preparations), built from the
  quota tables (src/tools/quota.py) so it never drifts from what the routes
  and tools enforce, plus what this customer has left. Only
  the allowances: never the per-minute rate limits, admin overrides, what
  happens when the quota store fails, or any other control (owner, 19 Dec 2026:
  nothing an abuser can use).

Fixed answers are constants: the prompt (src/prompts/components/company.py)
branches on them, and tests/unit/test_company_prompts.py keeps the two in step.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from datetime import datetime

from src.adk.company_context import ABOUT_SLUG, FAQ_SLUG, LIMITS_SLUG, blocks_to_text, section_is_empty
from src.schemas.company_info import CompanyInfo, FaqItem
from src.tools.quota import (
    QUOTA_LIMITS_ANONYMOUS,
    QUOTA_LIMITS_AUTHENTICATED,
    QUOTA_LIMITS_WEEKLY,
    QuotaUsage,
    format_reset_it,
)

SECTION_EMPTY = "SEZIONE_VUOTA"
SECTION_UNKNOWN = "SEZIONE_INESISTENTE"
AREA_SERVED = "SERVITA"
AREA_NOT_SERVED = "NON_SERVITA"

_FAQ_ALIASES = frozenset({FAQ_SLUG, "domande-frequenti"})
_LIMITS_ALIASES = frozenset({
    LIMITS_SLUG, "limiti-di-caricamento", "limiti-di-caricamento-e-render", "limiti-giornalieri",
})

# The allowances a customer is told, in this order, with their names.
CUSTOMER_UPLOADS: tuple[tuple[str, str], ...] = (
    ("upload_image", "Foto"),
    ("upload_document", "Documenti PDF"),
    ("upload_video", "Video"),
)
# Both tiers have a chat allowance; render and quote are for registered users only.
CHAT_TOOL = ("chat_turn", "Messaggi in chat")
RENDER_TOOL = "generate_render"
QUOTE_TOOL = ("save_quote", "Preparazioni o modifiche del preventivo")
LIMITS_LEFT_LABEL = "RIMASTI A QUESTO UTENTE"
LIMITS_LEFT_UNAVAILABLE = "dato non disponibile ora: non indicare un numero"


def _plain(text: str) -> str:
    """Lowercase, no accents."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _plain(text)).strip("-")


def _faq_text(items: list[FaqItem]) -> str:
    return "\n".join(f"D: {f.question}\nR: {blocks_to_text(f.answer).replace(chr(10), ' ')}" for f in items)


def _all_faq(info: CompanyInfo) -> str:
    parts = ["SEZIONE: Domande frequenti"]
    for category in info.faq_categories:
        items = [f for f in info.faq if f.category == category.name]
        if items:
            parts.append(f"\n{category.name}:\n{_faq_text(items)}")
    return "\n".join(parts)


def _about(info: CompanyInfo) -> str:
    about = info.about
    excellences = "\n".join(f"- {e.title}: {e.text}" for e in about.excellences)
    parts = [
        f"SEZIONE: {about.title} — {about.subtitle}",
        blocks_to_text(about.intro),
        f"{about.philosophy_title}\n{blocks_to_text(about.philosophy)}",
        f"{about.excellences_title}\n{excellences}" if excellences else "",
        f"{about.services_title} {about.services_subtitle}\n{blocks_to_text(about.services_intro)}",
        f"{about.why_title}\n{blocks_to_text(about.why_choose)}",
    ]
    return "\n\n".join(p for p in parts if p.strip())


def company_section(info: CompanyInfo, sezione: str) -> str:
    """The text of a section of the company info, or SEZIONE_VUOTA / SEZIONE_INESISTENTE."""
    asked = _slug(sezione)
    if asked in _FAQ_ALIASES:
        return _all_faq(info)
    if asked == ABOUT_SLUG:
        return _about(info)
    section = next((s for s in info.sections if asked in (s.slug, _slug(s.title))), None)
    if section is None:
        available = [s.slug for s in info.sections] + [FAQ_SLUG, ABOUT_SLUG, LIMITS_SLUG]
        return f"{SECTION_UNKNOWN}: «{sezione.strip()}». Sezioni disponibili: {', '.join(available)}"
    if section_is_empty(info, section.slug):
        who = info.identity
        return (
            f"{SECTION_EMPTY}: la sezione «{section.title}» non ha contenuti nella scheda. "
            f"Telefono: {who.phone} · Email: {who.email}"
        )
    text = f"SEZIONE: {section.title}\n{blocks_to_text(section.blocks)}".rstrip()
    linked = [f for f in info.faq if f.section_slug == section.slug]
    if linked:
        text += f"\n\nFAQ collegate:\n{_faq_text(linked)}"
    return text


def is_limits_section(sezione: str) -> bool:
    """The "limiti" pseudo-section, served by `customer_limits` (it needs the caller)."""
    return _slug(sezione) in _LIMITS_ALIASES


def _per_day(n: int) -> str:
    return f"{n} al giorno"


def _tier_lines(limits: Mapping[str, int], *, guest: bool) -> list[str]:
    lines = [f"- {label}: {_per_day(limits[tool])}" for tool, label in (*CUSTOMER_UPLOADS, CHAT_TOOL)]
    if guest:
        lines.append("- Render e preventivo: solo con un account gratuito")
    else:
        weekly = QUOTA_LIMITS_WEEKLY.get(RENDER_TOOL)
        week = f", al massimo {weekly} a settimana" if weekly else ""
        lines.append(f"- Render: {_per_day(limits[RENDER_TOOL])}{week}")
        lines.append(f"- {QUOTE_TOOL[1]}: {_per_day(limits[QUOTE_TOOL[0]])}")
    return lines


def customer_allowances(*, guest: bool) -> list[tuple[str, str]]:
    """The allowances the section reports for a tier, as (tool name, label), in
    the order it lists them: what is left is read for these."""
    shared = [*CUSTOMER_UPLOADS, CHAT_TOOL]
    return shared if guest else [*shared, (RENDER_TOOL, "Render"), QUOTE_TOOL]


def _left(label: str, usage: QuotaUsage, published: int, now: datetime | None) -> str:
    if usage.limit is None or usage.remaining is None or usage.limit != published:
        # No limit (an admin's bypass, dev mode) or a limit of its own (an admin's
        # override): said like a missing figure, so the customer never learns that
        # an account can have other limits than the published ones.
        return f"{label}: {LIMITS_LEFT_UNAVAILABLE}"
    if usage.limit <= 0:
        return f"{label}: 0"
    text = f"{label}: {usage.remaining} su {usage.limit}"
    if usage.reset_at is not None and usage.remaining < usage.limit:
        text += f" (si rinnovano {format_reset_it(usage.reset_at, now=now)})"
    return text


def customer_limits(
    *, guest: bool | None, usage: Mapping[str, QuotaUsage] | None, now: datetime | None = None
) -> str:
    """The "limiti" section: both tiers' daily allowances, then what this
    customer has left (`usage` by tool name; None when it could not be read).
    `guest` None: the tier is unknown, so no figures. A guest's line has no
    render and no quote: they are not part of the tier."""
    lines = [
        "SEZIONE: Limiti giornalieri (caricamenti, messaggi, render, preventivo)",
        "Ospite (senza account):",
        *_tier_lines(QUOTA_LIMITS_ANONYMOUS, guest=True),
        "Utente registrato (account gratuito):",
        *_tier_lines(QUOTA_LIMITS_AUTHENTICATED, guest=False),
    ]
    if guest is not None:
        lines.append(f"Questo utente è {'un ospite' if guest else 'registrato'}.")
    if guest is None or usage is None:
        lines.append(f"{LIMITS_LEFT_LABEL}: {LIMITS_LEFT_UNAVAILABLE}")
        return "\n".join(lines)
    published = QUOTA_LIMITS_ANONYMOUS if guest else QUOTA_LIMITS_AUTHENTICATED
    labelled = customer_allowances(guest=guest)
    left = [_left(label, usage[tool], published[tool], now) for tool, label in labelled if tool in usage]
    lines.append(f"{LIMITS_LEFT_LABEL}: " + ("; ".join(left) or LIMITS_LEFT_UNAVAILABLE))
    return "\n".join(lines)


def _place_key(text: str) -> str:
    """"Sant'Angelo Romano", "sant angelo romano (RM)", "Comune di X, Lazio" → comparable keys."""
    head = re.split(r"[,(]", text, maxsplit=1)[0]
    key = " ".join(re.sub(r"[^a-z0-9]+", " ", _plain(head)).split())
    return key.removeprefix("comune di ").strip()


def _squeezed(text: str) -> str:
    return _place_key(text).replace(" ", "")


def _find_place(places: list[str], name: str) -> str | None:
    """The comune called `name`: same name whatever the spaces ("Montecompatri" =
    "Monte Compatri"), or the beginning of ONE comune's name only ("Guidonia" →
    "Guidonia Montecelio"; "Monte" names several comuni: no guess). A name with
    a qualifier ("Gallicano (LU)", "Genzano, Basilicata") must match whole: its
    beginning may be a homonym outside the area."""
    key = _place_key(name)
    if not key:
        return None
    exact = next((p for p in places if _squeezed(p) == key.replace(" ", "")), None)
    if exact is not None or re.search(r"[,(]", name):
        return exact
    starting = [p for p in places if _place_key(p).startswith(key + " ")]
    return starting[0] if len(starting) == 1 else None


def service_area(info: CompanyInfo, localita: str, comune: str = "") -> str:
    """SERVITA / NON_SERVITA for a place, on the comuni (and their districts) of the company info.

    When the model names the comune the place belongs to, that comune decides
    (Garbatella → Roma; "Marano" in "Marano di Napoli" is not Marano Equo).
    """
    if not _place_key(localita):
        return "Indica la località da verificare."
    area = info.service_area
    if comune.strip():
        found = _find_place(area.places, comune)
    else:
        found = _find_place(area.places, localita)
        if found is None:
            locality = next((loc for loc in area.localities if _squeezed(loc.name) == _squeezed(localita)), None)
            found = _find_place(area.places, locality.comune) if locality is not None else None
    name = localita.strip()
    if found is None:
        return f"{AREA_NOT_SERVED}: {name} non è tra i comuni della zona servita ({area.summary})."
    return f"{AREA_SERVED}: {name} (comune di {found}) rientra nella zona servita ({area.summary})."
