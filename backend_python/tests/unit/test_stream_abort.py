"""
Audit F-13: a client that goes away mid-turn must not leave an orphan
function_call in the ADK session.

The orchestrator passes an abort signal to `Runner.run_async`, sets it when the
stream is closed and closes the chain down to the runner at once. ADK 2.15
seals an aborted invocation (each open call answered with an
INVOCATION_ABORTED response) only when the signal is set: a plain
GeneratorExit leaves the call open. The second test pins that ADK contract.
"""
import asyncio
import contextlib
from collections.abc import AsyncGenerator
from contextlib import aclosing
from unittest.mock import AsyncMock, MagicMock, patch

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types
from tests.unit.adk_event_fakes import user_message
from tests.unit.test_adk_orchestrator import _make_request_and_user, _make_text_event, _setup_mocks

# Longer than the output guard's holdback, so the text reaches the client at once.
_LONG_TEXT = "Sto preparando le voci del tuo preventivo per il bagno, un momento. " * 4


class _Probe:
    """A runner that yields one text event, then hangs like a slow tool call."""

    def __init__(self) -> None:
        self.abort_signal: asyncio.Event | None = None
        self.started = False
        self.closed = False
        self.aborted_when_closed: bool | None = None

    async def run_async(self, **kwargs) -> AsyncGenerator:
        self.abort_signal = kwargs.get("abort_signal")
        try:
            self.started = True
            yield _make_text_event(_LONG_TEXT)
            await asyncio.Event().wait()
        finally:
            self.closed = True
            self.aborted_when_closed = self.abort_signal is not None and self.abort_signal.is_set()


@patch("src.adk.adk_orchestrator._project_rooms", new=AsyncMock(return_value=[]))
@patch("src.core.config.settings")
@patch("src.adk.adk_orchestrator.get_conversation_repository")
@patch("src.adk.adk_orchestrator.get_session_service")
async def test_closing_the_stream_aborts_the_runner_before_closing_it(
    mock_get_session, mock_get_repo, mock_settings
):
    from src.adk.adk_orchestrator import ADKOrchestrator

    _setup_mocks(mock_get_session, mock_get_repo, mock_settings)
    probe = _Probe()
    orch = ADKOrchestrator.__new__(ADKOrchestrator)
    orch.runner = MagicMock()
    orch.runner.run_async = probe.run_async
    req, user = _make_request_and_user()

    stream = orch.stream_chat(req, user)
    async with asyncio.timeout(10):
        async for chunk in stream:
            if probe.started and "text-delta" in chunk:
                break
        await stream.aclose()  # what Starlette does when the client goes away

    assert isinstance(probe.abort_signal, asyncio.Event)
    assert probe.closed, "the runner must be closed with the stream, not left to the GC"
    assert probe.aborted_when_closed, "the signal must be set before the runner closes"


class _FailingClose(_Probe):
    """A runner whose wind-down fails, e.g. ADK sealing a session already gone."""

    async def run_async(self, **kwargs) -> AsyncGenerator:
        self.calls = getattr(self, "calls", 0) + 1
        self.abort_signal = kwargs.get("abort_signal")
        try:
            self.started = True
            yield _make_text_event(_LONG_TEXT)
            await asyncio.Event().wait()
        finally:
            self.closed = True
            raise RuntimeError("Session not found")


@patch("src.adk.adk_orchestrator._project_rooms", new=AsyncMock(return_value=[]))
@patch("src.core.config.settings")
@patch("src.adk.adk_orchestrator.get_conversation_repository")
@patch("src.adk.adk_orchestrator.get_session_service")
async def test_a_failed_wind_down_after_the_client_left_is_not_an_error(
    mock_get_session, mock_get_repo, mock_settings
):
    """No session recovery, no error chunk, no circuit-breaker failure while closing."""
    from src.adk.adk_orchestrator import ADKOrchestrator

    _setup_mocks(mock_get_session, mock_get_repo, mock_settings)
    probe = _FailingClose()
    orch = ADKOrchestrator.__new__(ADKOrchestrator)
    orch.runner = MagicMock()
    orch.runner.run_async = probe.run_async
    req, user = _make_request_and_user()
    breaker = MagicMock()
    breaker.before_call = AsyncMock(return_value=True)
    breaker.on_failure = AsyncMock()
    breaker.on_success = AsyncMock()

    with patch("src.adk.adk_orchestrator.vertex_ai_breaker", breaker):
        stream = orch.stream_chat(req, user)
        async with asyncio.timeout(10):
            async for chunk in stream:
                if probe.started and "text-delta" in chunk:
                    break
            await stream.aclose()  # must not raise

    assert probe.closed
    assert probe.calls == 1, "no session recovery while the turn is aborting"
    breaker.on_failure.assert_not_called()


class _CallsSlowTool(BaseLlm):
    model: str = "scripted"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        call = types.FunctionCall(name="slow_tool", args={}, id="call-1")
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


async def test_adk_seals_an_open_tool_call_when_the_abort_signal_is_set():
    async def slow_tool() -> str:
        await asyncio.sleep(30)
        return "done"

    agent = LlmAgent(name="quote", model=_CallsSlowTool(), tools=[FunctionTool(slow_tool)])
    service = InMemorySessionService()
    session = await service.create_session(app_name="abort", user_id="u1")
    runner = Runner(app_name="abort", agent=agent, session_service=service)
    abort_signal = asyncio.Event()

    async with asyncio.timeout(10), aclosing(runner.run_async(
        user_id="u1", session_id=session.id, new_message=user_message("rifare il bagno"),
        abort_signal=abort_signal,
    )) as events:
        async for event in events:
            if event.get_function_calls():
                abort_signal.set()
                break

    stored = await service.get_session(app_name="abort", user_id="u1", session_id=session.id)
    assert stored is not None
    sealed = [
        e for e in stored.events
        if e.error_code == "INVOCATION_ABORTED"
        and any(r.name == "slow_tool" for r in e.get_function_responses())
    ]
    assert sealed, "the open slow_tool call must be answered INVOCATION_ABORTED"


async def test_adk_seals_an_open_tool_call_when_the_turn_is_cancelled():
    """Starlette with uvicorn (ASGI spec 2.3) cancels the response task when the
    client leaves. When the cancellation lands inside a running tool, ADK seals
    the call by itself; the abort signal covers the close (aclose) path."""
    tool_started = asyncio.Event()

    async def slow_tool() -> str:
        tool_started.set()
        await asyncio.sleep(30)
        return "done"

    agent = LlmAgent(name="quote", model=_CallsSlowTool(), tools=[FunctionTool(slow_tool)])
    service = InMemorySessionService()
    session = await service.create_session(app_name="abort", user_id="u1")
    runner = Runner(app_name="abort", agent=agent, session_service=service)

    async def consume() -> None:
        async with aclosing(runner.run_async(
            user_id="u1", session_id=session.id, new_message=user_message("rifare il bagno"),
        )) as events:
            async for _ in events:
                pass

    task = asyncio.create_task(consume())
    async with asyncio.timeout(10):
        await tool_started.wait()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    stored = await service.get_session(app_name="abort", user_id="u1", session_id=session.id)
    assert stored is not None
    assert any(
        e.error_code == "INVOCATION_ABORTED" and any(r.name == "slow_tool" for r in e.get_function_responses())
        for e in stored.events
    )
