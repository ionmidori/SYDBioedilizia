"""Elementi che il render deve conservare (audit F-04).

Vengono da due fonti: quelli che il design agent ha confermato in chat (fase
«DA MANTENERE») e le scelte «tieni» / «riusa» della scheda della stanza. La lista
entra nel prompt di Architect e del modello immagine: va pulita e limitata.
"""

import logging
from collections.abc import Sequence

from google.api_core.exceptions import GoogleAPIError
from pydantic import ValidationError

from src.repositories.spec_store import CHAT_SPEC_KEY, get_spec_store
from src.schemas.room import DEFAULT_ROOM_ID
from src.services.assembly_library import load_library, package_elements

logger = logging.getLogger(__name__)

MAX_KEEP_ELEMENTS = 12
MAX_KEEP_ELEMENT_CHARS = 80

_KEPT_ACTIONS = ("keep", "reuse")


def clean_keep_elements(*groups: Sequence[str] | None) -> list[str]:
    """Le voci dei gruppi in ordine (prima i gruppi precedenti): su una riga, senza
    spazi ai bordi né vuote, al massimo ``MAX_KEEP_ELEMENT_CHARS`` caratteri, senza doppioni
    (maiuscole ignorate), al massimo ``MAX_KEEP_ELEMENTS``."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group or ():
            # Una voce è una frase: a capo e spazi ripetuti diventano uno spazio.
            text = " ".join(str(raw).split())[:MAX_KEEP_ELEMENT_CHARS].strip()
            key = text.casefold()
            if not text or key in seen:
                continue
            seen.add(key)
            cleaned.append(text)
            if len(cleaned) == MAX_KEEP_ELEMENTS:
                return cleaned
    return cleaned


async def kept_element_labels(project_id: str, room_id: str | None) -> list[str]:
    """Le etichette degli elementi che il cliente tiene o riusa sulla scheda della
    stanza (senza stanza: la sezione «Generale», o la chat finché nessuna stanza ha
    una scheda). Se la scheda non si legge il render parte lo stesso: lista vuota."""
    try:
        specs = await get_spec_store().load_all(project_id)
    except (GoogleAPIError, ValidationError) as exc:
        logger.warning(
            "Scheda della stanza non leggibile per il render: nessun elemento dalla scheda",
            extra={"error": type(exc).__name__},
        )
        return []
    spec = specs.get(room_id) if room_id else specs.get(DEFAULT_ROOM_ID) or specs.get(CHAT_SPEC_KEY)
    if spec is None:
        return []
    kept = [choice.element for choice in spec.element_choices if choice.action in _KEPT_ACTIONS]
    if not kept:
        return []
    library = load_library()
    elements = package_elements(spec, library) if library is not None else {}
    return [elements[element].label if element in elements else element for element in kept]
