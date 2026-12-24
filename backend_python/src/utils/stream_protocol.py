
import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from src.utils.stream_waiting import WAITING_AFTER_SECONDS, WAITING_MESSAGE, WaitingNotice

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────────────────────
# AI SDK v6 — UI Message Stream protocol
#
# The frontend runs `@ai-sdk/react` v3 / `ai` v6, whose `DefaultChatTransport`
# parses the response with `parseJsonEventStream` against `uiMessageChunkSchema`.
# That means it expects Server-Sent Events:
#
#     data: {"type":"start"}\n\n
#     data: {"type":"text-start","id":"0"}\n\n
#     data: {"type":"text-delta","id":"0","delta":"Ciao"}\n\n
#     data: {"type":"text-end","id":"0"}\n\n
#     data: {"type":"finish"}\n\n
#     data: [DONE]\n\n
#
# The previous implementation emitted the AI SDK *v5* data-stream protocol
# (`0:"text"\n`, header `x-vercel-ai-data-stream: v1`). v6 cannot parse it: the
# lines are not SSE `data:` lines, so the EventSourceParser silently drops them
# and the streamed assistant reply never enters `useChat` state (it only showed
# up after a refresh, rendered from Firestore history). This module now emits the
# v6 protocol so streaming works as designed.
#
# Custom/ADK data (status, interrupts, ui widgets, artifacts, reasoning, tool
# activity) is emitted as **transient** `data-*` chunks: v6 delivers them to the
# `onData` callback but does NOT add them to `message.parts`, so message
# rendering stays text-only (matching prior behaviour) while the frontend can
# still react to them.
# ──────────────────────────────────────────────────────────────────────────────

# Single text part id reused for every text-delta within one assistant turn so
# the v6 reducer concatenates them into a single text part.
TEXT_PART_ID = "0"

_DONE = "data: [DONE]\n\n"


def _sse(chunk: dict[str, Any]) -> str:
    """Serialize one UI message chunk as an SSE `data:` event."""
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"


def text_delta_chunk(text: str) -> dict[str, Any]:
    """A v6 `text-delta` chunk (lifecycle handled by `to_ui_message_stream`)."""
    return {"type": "text-delta", "id": TEXT_PART_ID, "delta": text}


# Fixed id: the v6 reducer updates a data part in place when type + id match, so
# successive retractions replace each other instead of piling up.
REDACT_PART_ID = "redact"


def redact_chunk(text: str) -> dict[str, Any]:
    """Retract the text already streamed for this assistant message.

    With token streaming, the final output guardrails (Model Armor, leak
    filter) run after part of the text has been shown. When they replace the
    reply, this NON-transient `data-redact` part lands in `message.parts` and
    the message renders its `text` instead of the streamed text parts
    ("stream-then-verify"). The persisted message already holds the safe text.
    """
    return {"type": "data-redact", "id": REDACT_PART_ID, "data": {"text": text}}


async def stream_text(text: str) -> AsyncGenerator[dict[str, Any], None]:
    """Yield a v6 `text-delta` chunk (lifecycle handled by `to_ui_message_stream`)."""
    if text:
        yield {"type": "text-delta", "id": TEXT_PART_ID, "delta": text}


async def stream_error(error: str) -> AsyncGenerator[dict[str, Any], None]:
    """Yield a v6 `error` chunk."""
    yield {"type": "error", "errorText": error}


async def stream_tool_call(
    tool_call_id: str,
    tool_name: str,
    args: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    """
    Tool invocation, emitted as a transient data part.

    Kept transient (not a real v6 `tool-input-available` part) so it does not
    alter the assistant message during streaming — tool details are rendered
    from Firestore history (toolInvocations) after the turn, as before.
    """
    yield {
        "type": "data-tool_call",
        "data": {"type": "tool_call", "toolCallId": tool_call_id, "toolName": tool_name, "args": args},
        "transient": True,
    }


async def stream_tool_result(
    tool_call_id: str,
    result: Any,
) -> AsyncGenerator[dict[str, Any], None]:
    """Tool result, emitted as a transient data part (see `stream_tool_call`)."""
    yield {
        "type": "data-tool_result",
        "data": {"type": "tool_result", "toolCallId": tool_call_id, "result": result},
        "transient": True,
    }


async def stream_data(
    data: dict[str, Any] | list[Any] | str | int | float | bool,
) -> AsyncGenerator[dict[str, Any], None]:
    """
    Arbitrary ADK event payload (e.g. HITL interrupts) as a transient data part.

    `data` is the original event object (it carries its own `type`, e.g.
    `{"type": "interrupt", "payload": {...}}`) so the frontend `onData` handler
    receives the exact shape it already expects.
    """
    yield {"type": "data-event", "data": data, "transient": True}


def _status_chunk(message: str) -> dict[str, Any]:
    return {"type": "data-status", "data": {"type": "status", "message": message}, "transient": True}


async def stream_status(message: str) -> AsyncGenerator[dict[str, Any], None]:
    """Status update as a transient `data-status` chunk."""
    yield _status_chunk(message)


async def stream_notice(code: str, message: str, level: str = "warning") -> AsyncGenerator[dict[str, Any], None]:
    """Something the user should know about this turn that is not an error (the
    reply still arrives), e.g. an attached video that could not be read.
    Transient `data-notice` chunk; `code` is machine-readable, `message` Italian."""
    yield {
        "type": "data-notice",
        "data": {"type": "notice", "level": level, "code": code, "message": message},
        "transient": True,
    }


async def stream_active_room(room_id: str) -> AsyncGenerator[dict[str, Any], None]:
    """The agent made another room active (`select_room`): the client moves its
    room chip there, so the next turns are sent for that room. Transient
    `data-active_room` chunk."""
    yield {
        "type": "data-active_room",
        "data": {"type": "active_room", "roomId": room_id},
        "transient": True,
    }


async def stream_ui_widget(widget_data: dict[str, Any]) -> AsyncGenerator[dict[str, Any], None]:
    """
    UiWidget event (ADK 1.27+ `render_ui_widget`) as a transient `data-ui_widget` chunk.
    """
    yield {
        "type": "data-ui_widget",
        "data": {
            "type": "ui_widget",
            "widget_id": widget_data.get("id", ""),
            "provider": widget_data.get("provider", "syd"),
            "payload": widget_data.get("payload", {}),
        },
        "transient": True,
    }


async def stream_artifact_event(artifact_data: dict[str, Any]) -> AsyncGenerator[dict[str, Any], None]:
    """
    Artifact delta event (ADK 1.27+ `save_artifact`) as a transient `data-artifact` chunk.
    """
    yield {
        "type": "data-artifact",
        "data": {
            "type": "artifact",
            "filename": artifact_data.get("filename", ""),
            "version": artifact_data.get("version", 0),
        },
        "transient": True,
    }


async def stream_reasoning(step_data: dict[str, Any]) -> AsyncGenerator[dict[str, Any], None]:
    """
    Reasoning step (CoT) as a transient `data-reasoning` chunk.

    🛡️ SECURITY: redacts `tool_args` for sensitive tools.
    """
    safe_data = step_data.copy()
    SENSITIVE_TOOLS = ["submit_lead", "submit_lead_data", "store_user_data", "update_profile"]
    if safe_data.get("tool_name") in SENSITIVE_TOOLS:
        safe_data["tool_args"] = {"REDACTED": "*** PII HIDDEN ***"}
    yield {
        "type": "data-reasoning",
        "data": {"type": "reasoning", "data": safe_data},
        "transient": True,
    }


# SSE comment line: the AI SDK's parser (eventsource-parser) drops it without
# dispatching an event, so nothing reaches `useChat`; it only keeps bytes on
# the wire. A long tool call (a quote: 75 s, 9 Dec 2026) left the stream
# silent for ~100 s and Safari on iPhone ended the request with "Load failed".
KEEPALIVE_FRAME = ": keep-alive\n\n"
KEEPALIVE_INTERVAL_SECONDS = 15.0

# Chunks of `source`; None once it has ended (its outcome is on the task).
type _Chunks = asyncio.Queue[dict[str, Any] | None]


# Pumps still winding down after the stream was cancelled (held until they end).
_winding_down: set[asyncio.Task[None]] = set()


async def _pump(source: AsyncGenerator[dict[str, Any], None], queue: _Chunks) -> None:
    """Read `source` to the end in ONE task (its context variables and the ADK
    runner's spans stay in one context) and hand every chunk over.

    Never blocks: the queue is unbounded, so a client that reads slowly no
    longer pauses the turn; it runs to its end (bounded, 180 s) and its reply is
    saved, while the chunks (small) wait here."""
    async with aclosing(source):
        async for chunk in source:
            queue.put_nowait(chunk)


def _source_error(pump: asyncio.Task[None]) -> BaseException | None:
    """What `source` raised, read from its finished task (also marks it retrieved)."""
    return asyncio.CancelledError() if pump.cancelled() else pump.exception()


def _wound_down(pump: asyncio.Task[None]) -> None:
    _winding_down.discard(pump)
    error = _source_error(pump)
    if error is not None and not isinstance(error, asyncio.CancelledError):
        logger.warning(
            "chat_turn_aborted: winding down the turn failed",
            extra={"event": "chat_turn_aborted"}, exc_info=error,
        )


async def _stop(pump: asyncio.Task[None]) -> BaseException | None:
    """Cancel the pump (`source` is closed in it), wait for it, and return what
    `source` raised while winding down, if anything."""
    pump.cancel()
    try:
        await asyncio.wait({pump})
    except asyncio.CancelledError:
        # The client left and Starlette cancelled the response with anyio, which
        # cancels again every await of this frame: the pump winds down on its
        # own, held here until it ends, its failure logged.
        if not pump.done():
            _winding_down.add(pump)
            pump.add_done_callback(_wound_down)
        raise
    error = _source_error(pump)
    return None if isinstance(error, asyncio.CancelledError) else error


async def to_ui_message_stream(
    source: AsyncGenerator[dict[str, Any], None],
    message_id: str | None = None,
    keepalive_s: float = KEEPALIVE_INTERVAL_SECONDS,
    waiting_s: float = WAITING_AFTER_SECONDS,
) -> AsyncGenerator[str, None]:
    """
    Wrap a stream of v6 UI message chunk dicts as a serialized SSE byte stream,
    injecting the required lifecycle frames:

    - a leading `start` chunk (carrying `messageId` when provided, so the AI SDK
      adopts the backend-assigned id — `state.message.id = chunk.messageId` — and
      keeps the streamed message on the same identity as its persisted Firestore
      row; without it the post-turn id swap re-mounts the bubble and flickers),
    - `text-start` / `text-end` brackets around any run of `text-delta` chunks,
    - a trailing `finish` chunk and the `[DONE]` sentinel,
    - a keep-alive comment after every `keepalive_s` seconds without a chunk
      (a tool running), so the connection never stays silent,
    - one status "still working" for each wait of `waiting_s` seconds with no tool
      running (a slow model), without closing the text part (`WaitingNotice`).

    `source` is read in a task of its own, so waiting for its next chunk can
    time out without cancelling it. Errors raised by `source` are surfaced as a
    v6 `error` chunk and the stream is closed cleanly. On client disconnect
    (GeneratorExit or cancellation) nothing is yielded, avoiding "async
    generator ignored GeneratorExit" runtime errors, and `source` is closed
    right away (not later by the garbage collector), so the chat turn behind it
    winds down while the abort signal is set; an error it raises while winding
    down is raised from here, as when it was closed in this frame.
    """
    text_open = False
    start_chunk: dict[str, Any] = {"type": "start"}
    if message_id:
        start_chunk["messageId"] = message_id
    yield _sse(start_chunk)
    queue: _Chunks = asyncio.Queue()
    pump = asyncio.create_task(_pump(source, queue), name="ui_message_stream_source")
    pump.add_done_callback(lambda _: queue.put_nowait(None))
    closing = True
    waiting = WaitingNotice(waiting_s)
    try:
        try:
            while True:
                due_s = waiting.due_in()
                notice_first = due_s is not None and due_s <= keepalive_s
                timeout_s = due_s if notice_first else keepalive_s
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=timeout_s)
                except TimeoutError:
                    if notice_first:
                        waiting.said()
                        yield _sse(_status_chunk(WAITING_MESSAGE))
                    else:
                        waiting.waited(keepalive_s)
                        yield KEEPALIVE_FRAME
                    continue
                if item is None:
                    error = _source_error(pump)
                    if error is not None:
                        raise error
                    break
                waiting.observe(item)
                if item.get("type") == "text-delta":
                    if not text_open:
                        yield _sse({"type": "text-start", "id": TEXT_PART_ID})
                        text_open = True
                    yield _sse(item)
                else:
                    if text_open:
                        yield _sse({"type": "text-end", "id": TEXT_PART_ID})
                        text_open = False
                    yield _sse(item)
            if text_open:
                yield _sse({"type": "text-end", "id": TEXT_PART_ID})
                text_open = False
            closing = False
            yield _sse({"type": "finish"})
            yield _DONE
        except Exception as exc:  # noqa: BLE001 — convert any error into a clean v6 error frame
            closing = False
            logger.error("Error while streaming UI message: %s", exc, exc_info=True)
            if text_open:
                yield _sse({"type": "text-end", "id": TEXT_PART_ID})
            yield _sse({"type": "error", "errorText": "Errore durante la generazione della risposta."})
            yield _sse({"type": "finish"})
            yield _DONE
    finally:
        failure = await _stop(pump)
        if closing and failure is not None:
            raise failure
