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
from collections.abc import Sequence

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
    r"|\bnon\s+l[aoie]\s+(?:faccio|facciamo)\s+più\b(?=\s*(?:$|[,.;:!?]|(?:dal|dalla|e|ma|per|grazie)\b))"
    r"|\bnon\s+(?:mi|ci)\s+interessa(?:no)?\b",
    re.IGNORECASE,
)


def asks_removal(text: str) -> bool:
    """The client asks to take something out of the quote."""
    return bool(_REMOVAL.search(without_courtesies(text)))


# ── The rooms a message takes out of the quote ────────────────────────────────
# Read strictly, the room must be what is removed: "togli il muro tra la cucina e il bagno",
# "senza toccare la cucina" or "togli la cucina vecchia" name a room and take none out.
# In doubt the room stays: a priced room dropped by mistake goes unnoticed.
_ROOM = r"(?:(?:anche|pure|tutta|tutto|il|lo|la|i|gli|le|l['’]|quella|quello)\s*)*<\d+>"
_ALL_ITS_WORKS = (
    r"(?:tutto|(?:tutt[ie]\s+)?(?:i\s+lavori|le\s+(?:lavorazioni|opere|voci))|la\s+sezione)\s+"
    r"(?:di|in|del|dello|della|dal|dallo|dalla|nel|nello|nella|(?:d|n)ell['’]|dall['’])\s*"
)
_ROOMS = rf"(?:{_ALL_ITS_WORKS})?{_ROOM}(?:\s*(?:,|\be\b|\bed\b)\s*{_ROOM})*"
_FROM_THE_QUOTE = r"da(?:l|lla)\s+(?:preventivo|richiesta|bozza)"
# What may follow: "vecchia", "in legno", "bianca" make it another request.
_THEN = rf"(?=\s*(?:$|[,.;:!?)]|(?:{_FROM_THE_QUOTE}|e|ed|ma|per\s+(?:ora|favore|adesso)|grazie)\b))"
_REMOVE = r"(?:togli|rimuov|elimin|cancell|lev(?=a|i|ate))\w*"
_REMOVE_IT = r"(?:togli|rimuov|elimin|cancell|lev)\w*l[aoei]"
_NO_MORE = (
    r"non\s+(?:(?:l[aoie]\s+)?(?:voglio|vogliamo|faccio|facciamo|serve|servono)\s+più"
    r"|(?:mi|ci)\s+(?:serve|servono)\s+più|(?:mi|ci)\s+interessa(?:no)?(?:\s+più)?)"
)
_LEAD = r"(?:(?:per\s+favore|puoi|potete|potresti|vorrei|invece|anzi|poi|allora)[\s,]+)*"
_TAKES_OUT = re.compile(
    rf"(?<!\bnon )\b(?:{_REMOVE}(?:\s+via)?|senza)\s+(?P<object>{_ROOMS}){_THEN}"
    rf"|(?P<subject>{_ROOMS})[\s,:]+{_LEAD}(?:{_REMOVE_IT}|{_NO_MORE}){_THEN}",
    re.IGNORECASE,
)
_THIS_ROOM_OUT = re.compile(rf"\W*{_LEAD}{_REMOVE_IT}\s+{_FROM_THE_QUOTE}\W*", re.IGNORECASE)


def names_taken_out(text: str, names: Sequence[str]) -> set[str]:
    """The rooms among `names` that the text takes out of the quote, whole."""
    order = sorted(names, key=len, reverse=True)  # "bagno ospiti" before "bagno"
    for i, name in enumerate(order):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", f"<{i}>", text, flags=re.IGNORECASE)
    return {
        order[int(number)]
        for match in _TAKES_OUT.finditer(text)
        for number in re.findall(r"<(\d+)>", match["object"] or match["subject"])
        if int(number) < len(order)
    }


def takes_this_room_out(text: str) -> bool:
    """"Toglila dal preventivo", all the message: the room it was typed in. "Toglila" alone may be
    about anything SYD just proposed."""
    return bool(_THIS_ROOM_OUT.fullmatch(text))
