"""
The chat says it is still working when the model stays silent
(src/utils/stream_waiting.py, used by `to_ui_message_stream`).

Production, December 2026: the quote model kept 29% of its calls silent for more
than 8 s, with nothing new on the client's screen.
"""
import asyncio
import json
from collections.abc import AsyncGenerator, Callable

import pytest
from src.utils.stream_protocol import (
    KEEPALIVE_FRAME,
    stream_status,
    stream_text,
    stream_tool_call,
    stream_tool_result,
    to_ui_message_stream,
)
from src.utils.stream_waiting import WAITING_MESSAGE, WaitingNotice

type Chunk = dict[str, object]
type Source = AsyncGenerator[Chunk, None]

_WAIT_S = 0.05
_SILENCE_S = 0.3  # several times the wait: one notice only


async def _frames(source: Source, *, keepalive_s: float = 5) -> list[str]:
    return [f async for f in to_ui_message_stream(source, keepalive_s=keepalive_s, waiting_s=_WAIT_S)]


def _chunks(frames: list[str]) -> list[Chunk]:
    return [json.loads(f.removeprefix("data: ")) for f in frames if f.startswith("data: {")]


def _is_notice(chunk: Chunk) -> bool:
    data = chunk.get("data")
    return chunk["type"] == "data-status" and isinstance(data, dict) and data["message"] == WAITING_MESSAGE


def _notices(frames: list[str]) -> int:
    return sum(_is_notice(c) for c in _chunks(frames))


async def _one_wait() -> Source:
    async for chunk in stream_status("Syd sta analizzando la tua richiesta..."):
        yield chunk
    await asyncio.sleep(_SILENCE_S)
    async for chunk in stream_text("Ecco."):
        yield chunk


async def _two_waits() -> Source:
    async for chunk in _one_wait():
        yield chunk
    await asyncio.sleep(_SILENCE_S)
    async for chunk in stream_text(" Fatto."):
        yield chunk


async def _fast() -> Source:
    async for chunk in stream_text("Ecco."):
        yield chunk


async def _tool_running() -> Source:
    async for chunk in stream_tool_call("c1", "suggest_quote_items", {}):
        yield chunk
    await asyncio.sleep(_SILENCE_S)
    async for chunk in stream_tool_result("c1", {"status": "success"}):
        yield chunk


async def _model_silent_after_the_tool() -> Source:
    async for chunk in _tool_running():
        yield chunk
    await asyncio.sleep(_SILENCE_S)
    async for chunk in stream_text("Ecco."):
        yield chunk


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(_one_wait, 1, id="one notice for one long wait"),
        pytest.param(_two_waits, 2, id="one notice for each wait"),
        pytest.param(_fast, 0, id="none when the reply is quick"),
        pytest.param(_tool_running, 0, id="none over the status of a running tool"),
        pytest.param(_model_silent_after_the_tool, 1, id="one when the model is silent after a tool"),
    ],
)
async def test_the_notice_marks_a_silent_model(source: Callable[[], Source], expected: int):
    assert _notices(await _frames(source())) == expected


async def test_the_notice_is_a_status_the_client_already_shows():
    notice = next(c for c in _chunks(await _frames(_one_wait())) if _is_notice(c))
    assert notice["transient"] is True, "it must not become part of the saved message"
    assert notice["data"] == {"type": "status", "message": WAITING_MESSAGE}


async def test_the_notice_does_not_split_the_reply():
    types = [c["type"] for c in _chunks(await _frames(_two_waits()))]
    assert types == [
        "start", "data-status", "data-status",
        "text-start", "text-delta", "data-status", "text-delta", "text-end", "finish",
    ]


async def test_the_model_is_not_interrupted():
    frames = await _frames(_one_wait())
    assert [c["delta"] for c in _chunks(frames) if c["type"] == "text-delta"] == ["Ecco."]
    assert frames[-1] == "data: [DONE]\n\n"


async def test_the_connection_is_still_kept_alive_after_the_notice():
    frames = await _frames(_one_wait(), keepalive_s=0.08)
    assert _notices(frames) == 1
    assert KEEPALIVE_FRAME in frames


async def test_a_client_that_leaves_after_the_notice_stops_the_turn():
    closed = asyncio.Event()

    async def hangs() -> Source:
        try:
            await asyncio.Event().wait()
            yield {}  # pragma: no cover
        finally:
            closed.set()

    stream = to_ui_message_stream(hangs(), keepalive_s=5, waiting_s=_WAIT_S)
    async with asyncio.timeout(5):
        async for frame in stream:
            if WAITING_MESSAGE in frame:
                break
        await stream.aclose()
    assert closed.is_set()


def test_the_wait_adds_up_across_keepalives():
    notice = WaitingNotice(after_s=3.0)
    notice.waited(2.0)
    assert notice.due_in() == pytest.approx(1.0)
    notice.waited(1.0)
    assert notice.due_in() == pytest.approx(0.0)
    notice.said()
    assert notice.due_in() is None
    notice.observe({"type": "text-delta", "id": "0", "delta": "Ciao"})
    assert notice.due_in() == 3.0
