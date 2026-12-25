"""
What the client wants from the chat: a rendering, a quote or only an analysis, read
from the words alone. None until they say it: "voglio ridipingere" is a work, not a
request to see it.

Read by the gate that keeps a turn away from the `design` agent (`src/adk/render_gate.py`).
A reading missed there costs at most one more model call, never a lost request.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum


class PathChoice(StrEnum):
    RENDER = "render"
    QUOTE = "quote"
    ANALYSIS = "analysis"


# The client asks to see or imagine the result. Not "immagino sia da rifare", nor "ecco le immagini".
_RENDER = re.compile(
    r"\brender\w*|\bvisualizz\w*|\bimmagin(?:ar\w*|iamo)\b|\banteprim\w*|\b3d\b|\bredesign\b"
    r"|\b(?:fammi|farmi|fateci|fatemi|farci|vorrei|vorremmo|voglio|vogliamo|piacerebbe)\s+vedere\b(?!\s+il\s+preventivo)"
    r"|\bcome\s+(?:verr|sar|star|diventer|apparir)ebbe(?:ro)?\b|\b(?:delle|qualche|alcune|altre)\s+ide[ae]\b",
    re.IGNORECASE,
)
_QUOTE = re.compile(r"\bpreventiv\w*", re.IGNORECASE)
_ANALYSIS = re.compile(r"\b(?:solo|soltanto)\s+(?:l['’]\s*|un['’]\s*)?analisi\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:non|niente|nessun\w*|senza)\b", re.IGNORECASE)
_CLAUSE_END = re.compile(r"[,.;:!?\n]|\bma\b", re.IGNORECASE)
_CLAUSE_CHARS = 80  # how far back a negation is looked for

# The question of the router and the agents: "1. Rendering 2. Preventivo (3. Solo analisi)".
_MENU = re.compile(r"\b1\.[^\n]*(?:render|visualizz)", re.IGNORECASE)
_MENU_ANSWER = re.compile(
    r"\W*(?:(?:il|la|l['’]|opzione|numero|scelgo)\W+){0,3}"
    r"(?:(?P<render>1|uno|prim[ao])|(?P<quote>2|due|second[ao])|(?P<analysis>3|tre|terz[ao]))"
    r"(?:\W+(?:grazie|per favore))?\W*",
    re.IGNORECASE,
)
_YES = re.compile(r"\W*(?:s[iì]|ok(?:ay)?|certo|volentieri|va bene|perfetto|procedi|vai|d['’]accordo)\b", re.IGNORECASE)
_YES_WORDS = 4  # "sì, volentieri grazie"; a longer message says something else


def _asked(pattern: re.Pattern[str], words: str) -> bool:
    """The words ask for it at least once without a negation in the same clause."""
    return any(
        not _NEGATION.search(_CLAUSE_END.split(words[max(0, m.start() - _CLAUSE_CHARS):m.start()])[-1])
        for m in pattern.finditer(words)
    )


def _offers_render(reply: str) -> bool:
    """The reply ends offering a rendering, and only that: its last question, and what follows."""
    question = reply.rfind("?")
    if question < 0:
        return False
    offer = reply[max(reply.rfind(mark, 0, question) for mark in ".!?\n") + 1:]
    return bool(_RENDER.search(offer)) and not _QUOTE.search(offer)


def _answered(reply: str, words: str) -> PathChoice | None:
    """The choice made by answering SYD: the number of its question, or a yes to a rendering."""
    if _MENU.search(reply):
        answer = _MENU_ANSWER.fullmatch(words)
        choice = PathChoice(answer.lastgroup) if answer and answer.lastgroup else None
        # The question without a photo has two options.
        return None if choice is PathChoice.ANALYSIS and not _ANALYSIS.search(reply) else choice
    if _YES.match(words) and len(re.findall(r"\w+", words)) <= _YES_WORDS and _offers_render(reply):
        return PathChoice.RENDER
    return None


def path_choice(talk: Iterable[tuple[str, str]]) -> PathChoice | None:
    """The client's latest choice. `talk`: each client message with SYD's reply before it,
    oldest first. Asking for both is asking to see it; refusing the rendering takes it back."""
    choice: PathChoice | None = None
    for reply, words in talk:
        if _asked(_RENDER, words):
            choice = PathChoice.RENDER
        elif _asked(_QUOTE, words):
            choice = PathChoice.QUOTE
        elif _asked(_ANALYSIS, words):
            choice = PathChoice.ANALYSIS
        elif (answer := _answered(reply, words)) is not None:
            choice = answer
        elif choice is PathChoice.RENDER and _RENDER.search(words):
            choice = None  # named only to refuse it
    return choice
