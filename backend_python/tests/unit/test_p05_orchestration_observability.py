"""Deterministic orchestration, telemetry, video triage & cleanup tests for PR P0.5."""
from __future__ import annotations

import importlib
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.adk.agents.run_config import ToolThreadPoolConfig
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from src.adk import adk_orchestrator
from src.adk.filters import StreamingOutputGuard
from src.core import tracing
from src.core.chat_timing import start_turn
from src.core.config import settings
from src.services.insight_engine import _usage_counts
from src.vision import triage, video_triage

# ── F-10 / F-18: Compaction, RunConfig, status_msg, adaptive holdback ────────


def test_compaction_defaults_above_quote_base_prompt():
    assert settings.ADK_COMPACTION_TOKEN_THRESHOLD == 28000
    assert settings.ADK_COMPACTION_EVENT_RETENTION == 12


def test_run_config_sets_max_llm_calls_and_tool_thread_pool():
    cfg = adk_orchestrator._RUN_CONFIG
    assert cfg.max_llm_calls == 12
    assert isinstance(cfg.tool_thread_pool_config, ToolThreadPoolConfig)


def test_suggest_quote_items_has_dedicated_italian_status_message():
    msg = adk_orchestrator._tool_status_message("suggest_quote_items")
    assert "suggest_quote_items" not in msg
    assert "preventivo" in msg.lower()


def test_streaming_guard_uses_short_holdback_on_clean_text_and_safe_holdback_on_suspicious_tail():
    guard = StreamingOutputGuard()
    clean = "Ecco la proposta per il bagno: demolizione, impermeabilizzazione e posa del nuovo pavimento in gres. "
    released = guard.feed(clean + "continua")
    # Clean Italian text releases much earlier than 120 chars (~36 char holdback).
    tail_held = len(clean) + len("continua") - len(released)
    assert released.endswith(" ")
    assert 30 <= tail_held < 80

    # Suspicious prefix in tail escalates back to safe holdback so paths never leak.
    guard2 = StreamingOutputGuard()
    prefix = "Perfetto, ho verificato i dati della stanza e ho trovato questo dettaglio: "
    r1 = guard2.feed(prefix + 'Errore: File "/app/progetto/moduli/calcolo.py",')
    r2 = guard2.feed(" line 42 in calcola")
    assert "calcolo.py" not in (r1 + r2)
    assert guard2.tripped


# ── F-19: otel_export silent on SUCCESS, WARNING on FAILURE ──────────────────


class _StubExporter(SpanExporter):
    def __init__(self, result: SpanExportResult) -> None:
        self.result = result

    def export(self, spans):
        return self.result

    def shutdown(self):
        return None


def test_otel_export_logs_warning_only_on_failure(caplog):
    provider = TracerProvider()
    span = provider.get_tracer("test").start_span("s")
    span.end()

    with caplog.at_level(logging.INFO, logger="src.core.tracing"):
        ok_exp = tracing.LoggingSpanExporter(_StubExporter(SpanExportResult.SUCCESS))
        assert ok_exp.export([span]) is SpanExportResult.SUCCESS
    ok_records = [r for r in caplog.records if getattr(r, "event", None) == "otel_export"]
    assert ok_records == []

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="src.core.tracing"):
        fail_exp = tracing.LoggingSpanExporter(_StubExporter(SpanExportResult.FAILURE))
        assert fail_exp.export([span]) is SpanExportResult.FAILURE
    fail_records = [r for r in caplog.records if getattr(r, "event", None) == "otel_export"]
    assert len(fail_records) == 1
    assert fail_records[0].levelno == logging.WARNING


# ── F-16: Internal LLM cost & token tracking on current_turn() ───────────────


def test_turn_timing_tracks_internal_llm_costs_without_polluting_primary_agent(caplog):
    turn = start_turn("sess-cost")
    turn.llm_started("call-1", "quote", "gemini-3.8-flash")
    turn.llm_finished(
        "call-1",
        prompt_tokens=1000,
        cached_tokens=500,
        thoughts_tokens=0,
        output_tokens=100,
    )
    turn.add_internal_llm(
        service="insight_engine",
        model="gemini-3.8-flash",
        duration_ms=420.5,
        prompt_tokens=2000,
        cached_tokens=1000,
        thoughts_tokens=200,
        output_tokens=300,
    )

    with caplog.at_level(logging.INFO, logger="src.core.chat_timing"):
        turn.emit(outcome="ok")

    records = [r for r in caplog.records if getattr(r, "event", None) == "chat_turn_timing"]
    assert len(records) == 1
    rec = records[0]
    assert rec.primary_agent == "quote"
    assert rec.n_llm_calls == 1
    assert rec.n_internal_llm_calls == 1
    assert rec.internal_cost_usd > 0
    assert rec.estimated_cost_usd > rec.internal_cost_usd
    assert rec.prompt_tokens_total == 3000
    assert rec.cached_tokens_total == 1500
    assert rec.internal_llm_calls[0]["agent"] == "insight_engine"


def test_insight_engine_usage_counts_includes_cached_tokens():
    resp = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=4000,
            cached_content_token_count=2500,
            thoughts_token_count=300,
            candidates_token_count=500,
        )
    )
    counts = _usage_counts(resp)
    assert counts["cached_tokens"] == 2500


async def test_quote_change_check_records_internal_llm_usage():
    from src.schemas.quote import QuoteItem
    from src.services.quote_change_check import asks_quote_change

    turn = start_turn("sess-qcc")
    fake_resp = SimpleNamespace(
        text='{"verdict": "change", "reason": "aggiunge doccia"}',
        usage_metadata=SimpleNamespace(
            prompt_token_count=500,
            cached_content_token_count=100,
            thoughts_token_count=0,
            candidates_token_count=30,
        ),
    )
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)
    item = QuoteItem(
        sku="PAV-001",
        description="Posa pavimento",
        unit="m²",
        qty=10.0,
        unit_price=50.0,
        total=500.0,
    )

    with patch("src.services.quote_change_check.get_genai_client", return_value=fake_client):
        await asks_quote_change("aggiungi box doccia", "", [item], [], [], recent=[], room="Bagno")

    assert any(c.agent == "quote_change_check" for c in turn.internal_llm_calls)


async def test_quote_room_scope_records_internal_llm_usage():
    from src.services.quote_room_scope import classify_room_scope

    turn = start_turn("sess-qrs")
    fake_resp = SimpleNamespace(
        text='{"messages": [{"index": 0, "kind": "rooms", "rooms": ["Bagno"], "new_places": []}]}',
        usage_metadata=SimpleNamespace(
            prompt_token_count=400,
            cached_content_token_count=0,
            thoughts_token_count=0,
            candidates_token_count=20,
        ),
    )
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)

    with patch("src.services.quote_room_scope.get_genai_client", return_value=fake_client):
        await classify_room_scope(["rifaccio il bagno"], ["Bagno"], last_reply="", recent=[])

    assert any(c.agent == "quote_room_scope" for c in turn.internal_llm_calls)


async def test_measure_room_records_internal_llm_usage():
    from src.vision.measure_room import measure_room_from_photo

    turn = start_turn("sess-mr")
    payload = json.dumps({
        "room_type": "bagno",
        "estimated_floor_mq": 6.0,
        "estimated_walls_mq": 18.0,
        "estimated_ceiling_mq": 6.0,
        "estimated_perimeter_ml": 10.0,
        "estimated_height_m": 2.7,
        "scale_reference": "porta standard 210cm",
        "confidence_score": 0.85,
        "measurement_notes": "ok",
    })
    fake_resp = SimpleNamespace(
        text=payload,
        candidates=[],
        usage_metadata=SimpleNamespace(
            prompt_token_count=800,
            cached_content_token_count=0,
            thoughts_token_count=50,
            candidates_token_count=120,
        ),
    )
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)

    with patch("src.vision.measure_room.get_genai_client", return_value=fake_client):
        await measure_room_from_photo(b"\xff\xd8\xff\xe0", "image/jpeg")

    assert any(c.agent == "measure_room" for c in turn.internal_llm_calls)


# ── F-09: video_triage uses response_text() + timeout ────────────────────────


async def test_video_triage_reads_code_execution_output_when_response_text_empty():
    payload = json.dumps({
        "roomType": "bathroom",
        "currentStyle": "modern",
        "keyFeatures": ["shower", "tile floor"],
        "condition": "good",
        "renovationNotes": "Replace tiles",
        "audioTranscript": "Voglio rifare il bagno",
    })
    part = SimpleNamespace(text=None, code_execution_result=SimpleNamespace(output=payload))
    fake_resp = SimpleNamespace(
        text="",
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
    )
    fake_file = SimpleNamespace(
        name="files/v1",
        uri="https://example.com/v1",
        mime_type="video/mp4",
        state=SimpleNamespace(name="ACTIVE"),
    )
    fake_client = MagicMock()
    fake_client.aio.files.upload = AsyncMock(return_value=fake_file)
    fake_client.aio.files.delete = AsyncMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)

    with (
        patch.object(video_triage, "get_genai_client", return_value=fake_client),
        patch.object(video_triage.asyncio, "wait_for", wraps=video_triage.asyncio.wait_for) as wait_spy,
    ):
        result = await video_triage.analyze_video_with_gemini("fake-video.mp4")

    assert result["success"] is True
    assert result["roomType"] == "bathroom"
    assert wait_spy.called


# ── F-19: real mime_type in triage.py & dead code removed ────────────────────


async def test_triage_passes_real_mime_type_to_blob():
    fake_resp = SimpleNamespace(
        text=json.dumps({
            "roomType": "kitchen",
            "currentStyle": "modern",
            "keyFeatures": ["island"],
            "condition": "good",
            "renovationNotes": "ok",
        })
    )
    fake_client = MagicMock()
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_resp)

    with patch.object(triage, "get_genai_client", return_value=fake_client):
        await triage.analyze_media_triage(b"\x89PNG\r\n", "image/png")

    contents = fake_client.aio.models.generate_content.call_args.kwargs["contents"]
    blob = contents[0].parts[1].inline_data
    assert blob.mime_type == "image/png"


@pytest.mark.parametrize("dead_module", ["src.vision.analyze", "src.vision.web_architect"])
def test_orphan_vision_modules_are_removed(dead_module: str):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(dead_module)


def test_post_turn_internal_llm_usage_still_emits_structured_log(caplog):
    from src.core.chat_timing import record_genai_usage

    turn = start_turn("sess-post")
    turn.emit(outcome="ok")

    fake_resp = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=600,
            cached_content_token_count=200,
            thoughts_token_count=0,
            candidates_token_count=40,
        )
    )
    with caplog.at_level(logging.INFO, logger="src.core.chat_timing"):
        record_genai_usage("room_brief", "gemini-3.5-flash-lite", 180.0, fake_resp)

    records = [r for r in caplog.records if getattr(r, "event", None) == "internal_llm_call_timing"]
    assert len(records) == 1
    assert records[0].agent == "room_brief"
    assert records[0].post_turn is True
    assert records[0].prompt_tokens == 600
    assert records[0].cached_tokens == 200
