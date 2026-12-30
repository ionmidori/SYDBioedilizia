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


# What may answer a question SYD asked ("tutte", "no, una sola", "non lo so"): short, no
# question of its own, and none of these.
_SHORT_ANSWER_CHARS = 60
_NOT_AN_ANSWER = re.compile(
    r"\baggiung"  # new work
    r"|\banche\s+(?:(?:il|lo|la|i|gli|le)\s+|l['’]\s*)(?!altr|port[ae]|finestr|infiss|serrament)\w"
    r"|\b(?:togli|rimuov|elimin|cancell)\w*"  # something to take out
    r"|\b(?:invia|manda|spedisc|spedit)\w*"  # a request to send
    r"|^\W*(?:ti\s+ringrazio|grazie(?:\s+mille)?|ciao|arrivederci)\W*$",  # thanks alone
    re.IGNORECASE,
)


def short_answer(text: str) -> bool:
    """A message that can only be the answer to what SYD asked."""
    text = text.strip()
    return 0 < len(text) <= _SHORT_ANSWER_CHARS and "?" not in text and not _NOT_AN_ANSWER.search(text)


# "Togli la cucina", "elimina il bagno dal preventivo", "leva il paraschizzi", "senza
# paraschizzi", "la cucina non la voglio più", "il top non mi interessa". Not "non togliere
# la cucina" nor "non voglio più cambiare nulla" (a verb after "più") nor "levigatura".
# "La cucina non la facciamo più" only with its pronoun: "non facciamo più in tempo" removes nothing.
_REMOVAL = re.compile(
    r"(?<!\bnon )\b(?:togli\w*|rimuov\w*|elimin\w*|cancell\w*|lev(?:a|are|ate|alo|ala|ali|ale|iamo|o)|senza)\b"
    r"|\bnon\s+(?:l[aoie]\s+)?(?:voglio|vogliamo|serve)\s+più\b(?!\s+\w+(?:are|ere|ire)\b)"
    r"|\bnon\s+(?:mi|ci)\s+serv(?:e|ono)\s+più\b"
    r"|\bv(?:a|anno)\s+tolt[aoie]\b"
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
# Every repetition is bounded: the text is the client's (up to 50,000 characters), and an
# open one backtracks on "la la la…" for minutes.
_ROOM = (
    r"(?<!\w)(?:(?:(?:anche|pure|proprio|tutt[ao]|il|lo|la|i|gli|le|quell[ao]|mi[ao]|nostr[ao]|parte|stanza)\s{1,5}"
    r"|l['’]\s{0,5})){0,5}<\d{1,4}>"
)
_ALL_ITS_WORKS = (
    r"(?:tutto|(?:tutt[ie]\s+)?(?:i\s+lavori|le\s+(?:lavorazioni|opere|voci))|la\s+sezione)\s+"
    r"(?:(?:di|in|del|dello|della|dal|dallo|dalla|nel|nello|nella)\s+|(?:d|n)ell['’]\s*|dall['’]\s*)"
)
_ROOMS = rf"(?:{_ALL_ITS_WORKS})?{_ROOM}(?:\s{{0,5}}(?:,|\be\b|\bed\b)\s{{0,5}}{_ROOM}){{0,10}}"
_FROM_THE_QUOTE = r"da(?:l|lla)\s+(?:preventivo|richiesta|bozza|conto)"
# What may follow: "vecchia", "in legno", "bianca" make it another request.
_THEN = (
    rf"(?=\s*(?:$|[,.;:!?)]|(?:{_FROM_THE_QUOTE}|e|ed|ma|per\s+(?:ora|favore|adesso|il\s+momento)"
    r"|perch[eé]|poi|grazie)\b))"
)
_REMOVE = r"(?:togli|rimuov|elimin|cancell|lev(?=a|i|ate))\w*"
_REMOVE_IT = r"(?:togli|rimuov|elimin|cancell|lev)\w*l[aoei]"
_NO_MORE = (
    r"non\s+(?:(?:l[aoie]\s+)?(?:voglio|vogliamo|faccio|facciamo|serve|servono)\s+più"
    r"|(?:mi|ci)\s+(?:serve|servono)\s+più|(?:mi|ci)\s+interessa(?:no)?(?:\s+più)?)"
)
_LEAD = r"(?:(?:per\s+favore|puoi|potete|potresti|vorrei|invece|anzi|poi|allora)[\s,]{1,5}){0,4}"
_TAKES_OUT = re.compile(
    rf"\b(?:{_REMOVE}(?:\s+via)?|senza)\s+(?P<object>{_ROOMS}){_THEN}"
    rf"|(?P<subject>{_ROOMS})[\s,:]{{1,5}}{_LEAD}"
    rf"(?:{_REMOVE_IT}|l[aoei]\s+{_REMOVE}|va(?:nno)?\s+tolt[aoie]|{_NO_MORE}){_THEN}",
    re.IGNORECASE,
)
# "Non dovete togliere la cucina", "se togli la cucina quanto viene": before the request, in its clause.
_NOT_A_REQUEST = re.compile(r"\b(?:non|mai|né|se|perch[eé])\b", re.IGNORECASE)
_BEFORE = re.compile(r"[,.;:!?\n]|\bma\b", re.IGNORECASE)
_CLAUSE_CHARS = 200  # how far back it is looked for: the whole sentence, at each match, is quadratic
# "Puoi togliere la cucina?" asks it; "e se togliete la cucina?" asks about it.
_POLITE = re.compile(r"\b(?:puoi|potete|potresti|potreste|possiamo|riesci|riuscite)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"[^.;!?\n]*[.;!?\n]?")
# "Toglila", "non la voglio più", "togli quella stanza": all the message, naming no room.
_IT = rf"(?:{_REMOVE_IT}|{_REMOVE}\s+(?:quest|quell)a\s+stanza|{_NO_MORE})"
_TAKES_IT_OUT = re.compile(rf"\W*{_LEAD}{_IT}(?:\s+{_FROM_THE_QUOTE})?(?:[\s,]+grazie)?\W*", re.IGNORECASE)
_THIS_ROOM = re.compile(rf"{_FROM_THE_QUOTE}|\bquesta\s+stanza\b", re.IGNORECASE)
_TAKES_BACK = re.compile(
    r"\b(?:lasci|tien|tenet|mantien|mantenet|rimett)\w*l[aoei]\b|\banzi,?\s+no\b|\bripensat\w*", re.IGNORECASE
)


def names_taken_out(text: str, names: Sequence[str]) -> set[str]:
    """The rooms among `names` that the text takes out of the quote, whole."""
    order = sorted(names, key=len, reverse=True)  # "bagno ospiti" before "bagno"
    for i, name in enumerate(order):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", f"<{i}>", text, flags=re.IGNORECASE)
    out: set[str] = set()
    for sentence in _SENTENCE.findall(text):
        if "<" not in sentence or (sentence.endswith("?") and not _POLITE.search(sentence)):
            continue
        for match in _TAKES_OUT.finditer(sentence):
            if _NOT_A_REQUEST.search(_BEFORE.split(sentence[max(0, match.start() - _CLAUSE_CHARS):match.start()])[-1]):
                continue
            numbers = map(int, re.findall(r"<(\d+)>", match["object"] or match["subject"]))
            out |= {order[n] for n in numbers if n < len(order)}
    return out


def takes_it_out(text: str) -> bool:
    """The whole message is "toglila", "non la voglio più": what it is about is not said."""
    return bool(_TAKES_IT_OUT.fullmatch(text))


def takes_this_room_out(text: str) -> bool:
    """"Toglila dal preventivo", "togli questa stanza": the room it was typed in. "Toglila" alone
    may be about anything SYD just proposed."""
    return takes_it_out(text) and bool(_THIS_ROOM.search(text))


def takes_removal_back(text: str) -> bool:
    """"Anzi no, lasciala"."""
    return bool(_TAKES_BACK.search(text))
