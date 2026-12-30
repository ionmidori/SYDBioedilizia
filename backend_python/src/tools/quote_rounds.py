"""
What the last `suggest_quote_items` call left behind, read from the chat history:
the rooms its completeness gate asked about and the rooms the client talked
about since. The quote tool uses it to leave out a room without works instead of
asking about it again and again.

The gate writes one line per room (`gate_line`) and the same function reads it
back here: one format, one place.
"""
from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.services.photo_doubts import asks_about_photo
from src.services.photo_question_store import OpenPhotoQuestion
from src.services.quote_step import REGISTER_TOOL
from src.services.reply_reading import short_answer


def gate_line(label: str, questions: str) -> str:
    """The gate's line for one room: its label and what is missing."""
    return f"{_gate_prefix(label)} {questions}"


def _gate_prefix(label: str) -> str:
    return f"**{label}**:"


# A line written by gate_line: "**<label>**: ...".
_GATE_LINE = re.compile(r"^\*\*([^*\n]+)\*\*:", re.MULTILINE)


@dataclass(frozen=True)
class LastRound:
    asked: frozenset[str]  # labels of the rooms the last call's gate asked about
    talked: frozenset[str | None]  # rooms (by id) of the client's messages after that call
    reply: str = field(default="", compare=False, repr=False)  # that call's reply


def _quote_call_ids(history: list[dict[str, Any]]) -> set[str]:
    return {
        call["id"]
        for m in history if m.get("role") == "assistant"
        for call in m.get("tool_calls") or []
        if isinstance(call, dict) and call.get("name") == REGISTER_TOOL and isinstance(call.get("id"), str)
    }


def _reply_text(content: str) -> str:
    """The tool's reply as it wrote it. The orchestrator saves the result as ADK
    returns it, a `str` wrapped as {"result": ...} and JSON-encoded."""
    try:
        decoded = json.loads(content)
    except ValueError:
        return content
    return str(decoded.get("result", "")) if isinstance(decoded, dict) else content


def last_quote_call_index(history: list[dict[str, Any]]) -> int | None:
    """The position of the last quote call's reply in the history (None: there was none)."""
    calls = _quote_call_ids(history)
    return next(
        (i for i in range(len(history) - 1, -1, -1)
         if history[i].get("role") == "tool" and history[i].get("tool_call_id") in calls),
        None,
    )


def client_messages_since(history: list[dict[str, Any]], *, failed: Collection[str]) -> list[dict[str, Any]]:
    """The client's messages the last quote call did not read (all of them when there was none).
    A call answered with one of the `failed` replies read nothing: the one before it counts."""
    calls = _quote_call_ids(history)
    last = next(
        (i for i in range(len(history) - 1, -1, -1)
         if history[i].get("role") == "tool" and history[i].get("tool_call_id") in calls
         and _reply_text(str(history[i].get("content") or "")) not in failed),
        -1,
    )
    return [m for m in history[last + 1:] if m.get("role") == "user"]


def answer_messages(history: list[dict[str, Any]], *, failed: Collection[str]) -> list[dict[str, Any]]:
    """SYD's last reply and the client's short answer to it, when that reply asks about a photo
    and the answer is the only message no quote call read, with no attachment; else nothing."""
    unread = client_messages_since(history, failed=failed)
    if len(unread) != 1:
        return []
    answer = unread[0]
    if answer.get("attachments") or answer.get("photos") or not short_answer(str(answer.get("content") or "")):
        return []
    before = next(i for i, m in enumerate(history) if m is answer)
    reply = next(
        (m for m in reversed(history[:before]) if m.get("role") == "assistant" and m.get("content")), None,
    )
    if reply is None or not asks_about_photo(str(reply["content"])):
        return []  # the answer to something else: today's path
    return [reply, answer]


def answer_owners(history: list[dict[str, Any]], room: str, *, failed: Collection[str]) -> dict[int, str]:
    """The question and its answer, as messages of the one room asked (by `id(message)`)."""
    return dict.fromkeys(map(id, answer_messages(history, failed=failed)), room)


def waiting_rooms(questions: Sequence[OpenPhotoQuestion], status: str | None, words: str) -> set[str]:
    """The rooms whose question about the photo this message may answer: a short answer, while
    the quote is still the draft the question came with."""
    if status != "draft" or not short_answer(words):
        return set()
    return {question.section_key for question in questions}


def last_round(history: list[dict[str, Any]], owner: Mapping[int, str | None]) -> LastRound | None:
    """The last quote call of the history (None: there was none). `owner` is the
    room of each message by `id(message)` (`room_mentions.message_rooms`)."""
    last = last_quote_call_index(history)
    if last is None:
        return None
    reply = _reply_text(str(history[last].get("content") or ""))
    return LastRound(
        asked=frozenset(_GATE_LINE.findall(reply)),
        talked=frozenset(owner.get(id(m)) for m in history[last + 1:] if m.get("role") == "user"),
        reply=reply,
    )
