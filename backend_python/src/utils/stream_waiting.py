"""
When to tell the client that SYD is still working.

The model can stay silent for many seconds before its first word. After
`WAITING_AFTER_SECONDS` without a chunk the stream says so once per wait; the
model is never interrupted. While a tool runs nothing is added: the client
already has that tool's own status.
"""
from __future__ import annotations

from collections.abc import Mapping

WAITING_AFTER_SECONDS = 3.0
WAITING_MESSAGE = "Ci sto ancora lavorando…"


class WaitingNotice:
    """Follows the chunks of one turn and says how long until the notice is due."""

    def __init__(self, after_s: float = WAITING_AFTER_SECONDS) -> None:
        self._after_s = after_s
        self._left_s: float | None = after_s
        self._running_tools: set[str] = set()

    def due_in(self) -> float | None:
        """Seconds of silence left before the notice; None when none is due."""
        return None if self._running_tools else self._left_s

    def observe(self, chunk: Mapping[str, object]) -> None:
        """A chunk arrived: the wait is over and the next one starts from zero."""
        self._left_s = self._after_s
        data = chunk.get("data")
        if not isinstance(data, Mapping):
            return
        call_id = str(data.get("toolCallId"))
        if chunk.get("type") == "data-tool_call":
            self._running_tools.add(call_id)
        elif chunk.get("type") == "data-tool_result":
            self._running_tools.discard(call_id)

    def waited(self, seconds: float) -> None:
        """`seconds` more went by without a chunk."""
        if self._left_s is not None:
            self._left_s -= seconds

    def said(self) -> None:
        """The notice went out: no other until the next chunk."""
        self._left_s = None
