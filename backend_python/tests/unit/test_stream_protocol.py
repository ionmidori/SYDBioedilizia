"""
Tests for the AI SDK v6 UI message stream wrapper.

Focus: the `start` lifecycle frame must be able to carry a stable `messageId`
so the client adopts the backend-assigned id (eliminating the post-turn id
swap that caused message re-mount flicker).
"""
import asyncio
import contextvars
import json

import anyio
import pytest
from src.utils import stream_protocol
from src.utils.stream_protocol import KEEPALIVE_FRAME, stream_notice, stream_text, to_ui_message_stream


async def _empty_source():
    # An async generator that yields nothing (valid empty turn).
    if False:  # pragma: no cover
        yield {}


async def _text_source(text: str):
    async for chunk in stream_text(text):
        yield chunk


def _parse_frames(frames):
    """Turn raw `data: {...}\n\n` SSE frames into parsed chunk dicts."""
    parsed = []
    for f in frames:
        line = f.strip()
        if line.startswith("data: "):
            payload = line[len("data: "):]
            if payload != "[DONE]":
                parsed.append(json.loads(payload))
    return parsed


@pytest.mark.asyncio
async def test_start_frame_carries_message_id_when_provided():
    frames = [f async for f in to_ui_message_stream(_empty_source(), message_id="assist-123")]
    chunks = _parse_frames(frames)

    start = chunks[0]
    assert start["type"] == "start"
    assert start["messageId"] == "assist-123"


@pytest.mark.asyncio
async def test_start_frame_omits_message_id_when_absent():
    frames = [f async for f in to_ui_message_stream(_empty_source())]
    chunks = _parse_frames(frames)

    start = chunks[0]
    assert start["type"] == "start"
    assert "messageId" not in start


@pytest.mark.asyncio
async def test_text_turn_still_brackets_and_finishes_with_message_id():
    frames = [f async for f in to_ui_message_stream(_text_source("Ciao"), message_id="m9")]
    types = [c["type"] for c in _parse_frames(frames)]

    assert types[0] == "start"
    assert "text-start" in types and "text-delta" in types and "text-end" in types
    assert types[-1] == "finish"


@pytest.mark.asyncio
async def test_notice_is_a_transient_data_part_with_level_code_and_message():
    chunks = [c async for c in stream_notice("VIDEO_SKIPPED", "Un video allegato non è leggibile.")]

    assert chunks == [
        {
            "type": "data-notice",
            "data": {
                "type": "notice",
                "level": "warning",
                "code": "VIDEO_SKIPPED",
                "message": "Un video allegato non è leggibile.",
            },
            "transient": True,
        }
    ]


@pytest.mark.asyncio
async def test_notice_passes_through_the_ui_message_stream():
    async def source():
        async for c in stream_notice("VIDEO_SKIPPED", "x"):
            yield c

    frames = [f async for f in to_ui_message_stream(source(), message_id="m1")]

    assert any(c["type"] == "data-notice" for c in _parse_frames(frames))


# ── Keep-alive (9 Dec 2026: a 75 s quote tool left the stream silent for ~100 s
# and Safari on iPhone ended the request with "Load failed") ─────────────────


async def _silent_then_text(pause_s: float):
    """A turn whose tool runs for `pause_s` seconds before the reply."""
    yield {"type": "data-status", "data": {"type": "status", "message": "..."}, "transient": True}
    await asyncio.sleep(pause_s)
    async for chunk in stream_text("Ecco il preventivo."):
        yield chunk


async def test_a_silent_tool_gets_keepalive_comments_the_sdk_ignores():
    frames = [f async for f in to_ui_message_stream(_silent_then_text(0.35), keepalive_s=0.1)]

    keepalives = [f for f in frames if f == KEEPALIVE_FRAME]
    assert len(keepalives) >= 2
    assert all(not f.startswith("data:") for f in keepalives), "a comment, never a chunk"
    # The chunks the SDK reads are exactly those of a turn without pauses.
    fast = [f async for f in to_ui_message_stream(_silent_then_text(0), keepalive_s=0.1)]
    assert _parse_frames(frames) == _parse_frames(fast)
    assert frames[-1] == "data: [DONE]\n\n"


async def test_no_keepalive_while_chunks_keep_coming():
    frames = [f async for f in to_ui_message_stream(_silent_then_text(0), keepalive_s=5)]
    assert KEEPALIVE_FRAME not in frames


async def test_an_error_after_a_silence_still_ends_with_an_error_frame():
    async def failing():
        await asyncio.sleep(0.25)
        raise RuntimeError("tool exploded")
        yield {}  # pragma: no cover

    frames = [f async for f in to_ui_message_stream(failing(), keepalive_s=0.1)]
    types = [c["type"] for c in _parse_frames(frames)]
    assert KEEPALIVE_FRAME in frames
    assert types == ["start", "error", "finish"]


async def test_closing_the_stream_during_a_silence_closes_the_source():
    state = {"closed": False}

    async def hangs():
        try:
            yield {"type": "data-status", "data": {}, "transient": True}
            await asyncio.Event().wait()
            yield {}  # pragma: no cover
        finally:
            state["closed"] = True

    stream = to_ui_message_stream(hangs(), keepalive_s=0.05)
    async with asyncio.timeout(5):
        async for frame in stream:
            if frame == KEEPALIVE_FRAME:
                break
        await stream.aclose()
    assert state["closed"], "the turn behind the stream must wind down at once"


async def test_the_source_runs_in_one_context_across_its_chunks():
    """The source is read by one task: what it sets in a context variable (the
    ADK runner's tracing spans) is still there at its next chunk."""
    var: contextvars.ContextVar[str] = contextvars.ContextVar("span", default="none")
    seen: list[str] = []

    async def source():
        var.set("turn")
        yield {"type": "data-status", "data": {}, "transient": True}
        await asyncio.sleep(0.15)  # across a keep-alive
        seen.append(var.get())
        yield {"type": "data-status", "data": {}, "transient": True}

    _ = [f async for f in to_ui_message_stream(source(), keepalive_s=0.05)]
    assert seen == ["turn"]


async def test_a_response_cancelled_by_anyio_still_lets_the_turn_wind_down(caplog):
    """Starlette (ASGI 2.3) cancels the response with anyio when the client
    leaves, and anyio cancels again every await of the closing frame: the turn
    must still wind down to its end, and a failure there must be logged."""
    state = {"closed": False}

    async def hangs():
        try:
            yield {"type": "data-status", "data": {}, "transient": True}
            await asyncio.Event().wait()
            yield {}  # pragma: no cover
        finally:
            await asyncio.sleep(0.05)  # ADK sealing the session
            state["closed"] = True
            raise RuntimeError("Session not found")

    with anyio.CancelScope() as scope:
        async for frame in to_ui_message_stream(hangs(), keepalive_s=0.05):
            if frame == KEEPALIVE_FRAME:
                scope.cancel()
    assert scope.cancelled_caught
    assert stream_protocol._winding_down, "anyio interrupted the wait: the pump is held until it ends"

    async with asyncio.timeout(5):
        while not state["closed"] or stream_protocol._winding_down:
            await asyncio.sleep(0.01)
    assert any("winding down the turn failed" in r.getMessage() for r in caplog.records)
