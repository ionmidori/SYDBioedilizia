"""
What a message says, read from its text alone: the courtesies that close a
request ("non ho altro da aggiungere") are no change; "togli la cucina" asks to
remove something; "grazie" or "ok" alone says nothing new.

Read by the step of the quote (`src/services/quote_step.py`), the quote tool and the room brief. Readers of the
ADK session events (last reply, tool calls, the client's words) are in
`src/adk/turn_reading.py`.
"""
from __future__ import annotations

import re

# A clause that only closes the request ("non ho altro da aggiungere", "è tutto"): left
# out before the change check, its "non"/"aggiungere" are no "not yet" and no more work.
# Whole clauses only: "non ho altro tempo" or "è tutto sbagliato" are no courtesy.
_CLAUSE = re.compile(r"[,.;!]+")
_COURTESY = re.compile(
    r"non ho (più )?(altro|nient['’ ]?altro|niente( altro)?)( da (aggiungere|dire|chiedere))?"
    r"|non (c['’]è|serve|mi serve) (più )?(altro|nient['’ ]?altro|niente( altro)?)"
    r"|nient['’ ]?altro|niente altro|(è|e['’]) tutto",
    re.IGNORECASE,
)


def without_courtesies(text: str) -> str:
    return ", ".join(c for c in (c.strip() for c in _CLAUSE.split(text)) if c and not _COURTESY.fullmatch(c))


# A whole message that carries no fact and asks nothing by itself.
_ACKNOWLEDGEMENT = re.compile(
    r"^\W*(ok(ay)?|s[iì]|no|grazie( mille)?|perfetto|va bene|certo|procedi|vai|d'accordo|esatto|giusto)\W*$",
    re.IGNORECASE,
)


def is_acknowledgement(text: str) -> bool:
    return bool(_ACKNOWLEDGEMENT.match(text))


# "Togli la cucina", "elimina il bagno dal preventivo", "leva il paraschizzi", "senza
# paraschizzi", "la cucina non la voglio più", "il top non mi interessa". Not "non togliere
# la cucina" nor "non voglio più cambiare nulla" (a verb after "più") nor "levigatura".
# "La cucina non la facciamo più" only with its pronoun: "non facciamo più in tempo" removes nothing.
_REMOVAL = re.compile(
    r"(?<!\bnon )\b(?:togli\w*|rimuov\w*|elimin\w*|cancell\w*|lev(?:a|are|ate|alo|ala|ali|ale|iamo|o)|senza)\b"
    r"|\bnon\s+(?:l[aoie]\s+)?(?:voglio|serve)\s+più\b(?!\s+\w+(?:are|ere|ire)\b)"
    r"|\bnon\s+l[aoie]\s+(?:faccio|facciamo)\s+più\b"
    r"|\bnon\s+(?:mi|ci)\s+interessa(?:no)?\b",
    re.IGNORECASE,
)


def asks_removal(text: str) -> bool:
    """The client asks to take something out of the quote."""
    return bool(_REMOVAL.search(without_courtesies(text)))


# "Toglila", "non la voglio più": the clause says what to remove only with a pronoun.
_PRONOUN_REMOVAL = re.compile(
    r"^(?:(?:togli|elimina|rimuovi|cancella|leva)l[ao]|non\s+l[ao]\s+(?:voglio|faccio|facciamo)\s+più)\b",
    re.IGNORECASE,
)


def removal_clauses(text: str) -> list[str]:
    """The clauses that ask to remove something, not the ones beside them: "togli la vasca, la
    cucina va bene" is about the bathtub only. "La cucina, toglila" is one request: the clause
    before the pronoun comes with it."""
    clauses = [c for c in (c.strip() for c in _CLAUSE.split(text)) if c]
    return [
        f"{clauses[i - 1]}, {clause}" if i and _PRONOUN_REMOVAL.match(clause) else clause
        for i, clause in enumerate(clauses) if asks_removal(clause)
    ]
