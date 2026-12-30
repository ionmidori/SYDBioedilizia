"""
What SYD asks about the windows a photo shows and the client never spoke of (1.1-bis).

Pure: the quote tool gives it the sections of its draft, `photo_question_store` keeps
what was already asked. The doubts themselves are `window_measures.window_doubts`.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.schemas.room import DEFAULT_ROOM_ID
from src.schemas.windows import StoredWindow, WindowKind
from src.services.quote_step import SEND_BUTTON, asks_to_register
from src.services.window_measures import DoubtReason, WindowDoubt, reserve_sentences, window_doubts, window_noun
from src.utils.data_sanitizer import sanitize_line

# "Prepara pure", "procedi pure": the client wants the request now, with what is there.
_PREPARE_NOW = re.compile(
    r"(?<!\bnon )\b(?:prepara(?:te|la|lo)?|procedi|procedete|registra(?:te)?)\b[^.!?\n]{0,20}?\bpure\b",
    re.IGNORECASE,
)
# SYD telling what the photo shows: "nella foto vedo 2 finestre". "Quante finestre sono?" is not it.
_FROM_THE_PHOTO = re.compile(
    r"\b(?:vedo|vediamo|si vede|si vedono|(?:nella|nelle|dalla|dalle) foto|la foto mostra|le foto mostrano)\b",
    re.IGNORECASE,
)
_A_WINDOW = re.compile(r"finestr|infiss|serrament", re.IGNORECASE)
_SEVERAL = r"\d{1,2}|due|tre|quattro|cinque|sei|sette|otto|nove|dieci"
_NOUNS: dict[WindowKind, str] = {
    "finestra": r"(?:(?<!port[ae][- ])finestr|infiss|serrament)",
    "porta_finestra": r"(?:port[ae][- ]?finestr|infiss|serrament)",
}
# A number right before the noun ("due grandi finestre"). One window seen says nothing of
# several; "una porta-finestra" already names the kind.
_COUNTED: dict[DoubtReason, str] = {DoubtReason.COUNT: _SEVERAL, DoubtReason.KIND: rf"{_SEVERAL}|un[a']?"}
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")

type PhotoSection = tuple[str, str | None, Sequence[StoredWindow], Sequence[StoredWindow]]


@dataclass(frozen=True)
class PhotoQuestion:
    section_key: str  # the room's id, or the chat's spec without rooms
    label: str | None  # None: a chat without rooms
    doubt: WindowDoubt

    @property
    def key(self) -> str:
        """What is asked once only: the section, the kind, the doubt."""
        return f"{self.section_key}:{self.doubt.kind}:{self.doubt.reason}"

    @property
    def text(self) -> str:
        where = f"In {sanitize_line(self.label)}" if self.label else "Nella foto"
        shown = self.doubt.shown
        noun = window_noun(self.doubt.kind, shown)
        if self.doubt.reason is DoubtReason.COUNT:
            return f"{where} vedo {shown} {noun}: le cambiamo tutte o una sola?"
        those = "quella" if shown == 1 else "quelle"
        return f"{where} vedo anche {shown} {noun}: cambiamo anche {those}?"


def asks_about_photo(reply: str) -> bool:
    """One of the reply's sentences is a question about windows a photo shows."""
    return any(
        "?" in sentence and _FROM_THE_PHOTO.search(sentence) and _A_WINDOW.search(sentence)
        for sentence in _SENTENCES.split(reply)
    )


def _named_by_syd(
    question: PhotoQuestion, history: Sequence[Mapping[str, object]], labels: Sequence[str]
) -> bool:
    """SYD already told the client about these windows: a sentence of one of its replies with
    what the photo shows, a number and the kind. A sentence about another room does not count."""
    counted = re.compile(
        rf"\b(?:{_COUNTED[question.doubt.reason]})\s{{0,3}}(?:\w{{1,15}}\s{{1,3}})?{_NOUNS[question.doubt.kind]}",
        re.IGNORECASE,
    )
    rooms = {label: re.compile(rf"(?<!\w){re.escape(label)}(?!\w)", re.IGNORECASE) for label in labels}
    for message in history:
        if message.get("role") != "assistant":
            continue
        for sentence in _SENTENCES.split(str(message.get("content") or "")):
            if not (_FROM_THE_PHOTO.search(sentence) and counted.search(sentence)):
                continue
            named = {label for label, pattern in rooms.items() if pattern.search(sentence)}
            if question.label in named:
                return True
            if not named and message.get("room_id") in (None, DEFAULT_ROOM_ID, question.section_key):
                return True
    return False


def photo_questions(
    sections: Sequence[PhotoSection], history: Sequence[Mapping[str, object]], words: str
) -> list[PhotoQuestion]:
    """What could be asked, numbers first. Each section: its key, its label, the rows of the
    quote and the windows its photo shows. Nothing when the client asks for the request now;
    the limit per reply is the store's."""
    if asks_to_register(words) or _PREPARE_NOW.search(words):
        return []
    questions = [
        PhotoQuestion(key, label, doubt)
        for key, label, rows, seen in sections
        for doubt in window_doubts(rows, seen)
    ]
    labels = [label for _, label, _, _ in sections if label]
    return sorted(
        (q for q in questions if not _named_by_syd(q, history, labels)),
        key=lambda q: q.doubt.reason is not DoubtReason.COUNT,
    )


def waiting_card_note(to_complete: bool, rows: Sequence[StoredWindow]) -> str:
    """How the reply points to the card while a question is open: the chat holds the card
    back until the client answers, so nothing is "below" yet. Then which windows are counted
    as standard ones (`rows`: the windows of the quote)."""
    invitation = (
        "Appena mi rispondi trovi qui sotto la scheda: completa le voci segnate «Da completare», "
        f"poi premi «{SEND_BUTTON}» per inviarla."
        if to_complete else
        f"Appena mi rispondi trovi qui sotto la scheda con il riepilogo: se è tutto giusto, premi «{SEND_BUTTON}». "
        "La richiesta parte solo allora."
    )
    counted = reserve_sentences(rows)
    return f"{invitation}\n\n{counted}" if counted else invitation


def question_note(questions: Sequence[PhotoQuestion]) -> str:
    """The questions as the end of the reply ("" when there is none)."""
    return "\n\n" + "\n".join(q.text for q in questions) if questions else ""
