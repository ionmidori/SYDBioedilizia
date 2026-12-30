"""
Gemini model registry (src/core/models.py, src/adk/model_factory.py).

Model IDs live only in settings; code resolves them by role. These tests pin
the resolution rules and guard against hardcoded IDs creeping back in.
"""
import ast
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError
from src.adk.model_factory import build_adk_model
from src.core import models
from src.core.config import Settings, settings
from src.core.models import (
    ModelRole,
    build_generate_content_config,
    build_retry_options,
    build_thinking_config,
    get_model_id,
    get_model_profile,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def clean_registry(monkeypatch):
    """Registry settings reset to 'nothing configured' except the fallback."""
    monkeypatch.setattr(settings, "CHAT_MODEL_VERSION", "fallback-model")
    for role in ("ROUTER", "TRIAGE", "DESIGN", "QUOTE", "VISION", "ARCHITECT", "INSIGHT", "SUMMARIZER", "CHANGE_CHECK", "ROOM_SCOPE"):
        monkeypatch.setattr(settings, f"MODEL_{role}", None)
        monkeypatch.setattr(settings, f"THINKING_LEVEL_{role}", None)
    monkeypatch.setattr(settings, "MODEL_IMAGE", "image-model")
    monkeypatch.setattr(settings, "MODEL_TRANSCRIBE", "transcribe-model")
    monkeypatch.setattr(settings, "TRANSCRIBE_TIMEOUT_SECONDS", 30.0)
    monkeypatch.setattr(settings, "TRANSCRIBE_RETRY_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS", None)
    monkeypatch.setattr(settings, "LLM_RETRY_ATTEMPTS", None)
    monkeypatch.setattr(settings, "LLM_RETRY_ATTEMPTS_QUOTE", None)
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS_QUOTE", None)
    monkeypatch.setattr(settings, "LLM_MAX_OUTPUT_TOKENS", None)
    return monkeypatch


def test_text_roles_fall_back_to_chat_model(clean_registry):
    dedicated = {
        ModelRole.IMAGE: "image-model",
        ModelRole.TRANSCRIBE: "transcribe-model",
    }
    for role in ModelRole:
        expected = dedicated.get(role, "fallback-model")
        assert get_model_id(role) == expected


def test_transcribe_role_never_falls_back_to_chat_model(clean_registry):
    assert get_model_id(ModelRole.TRANSCRIBE) == "transcribe-model"
    profile = get_model_profile(ModelRole.TRANSCRIBE)
    assert profile.thinking_level is None
    assert profile.timeout_seconds == settings.TRANSCRIBE_TIMEOUT_SECONDS
    assert profile.retry_attempts == settings.TRANSCRIBE_RETRY_ATTEMPTS
    retry = build_retry_options(ModelRole.TRANSCRIBE)
    assert retry is not None
    assert retry.attempts == 2


def test_transcribe_settings_defaults_and_bounds():
    assert Settings.model_fields["MODEL_TRANSCRIBE"].default == "gemini-3.5-transcribe"
    assert Settings.model_fields["TRANSCRIBE_LOCATION"].default == "eu"
    assert Settings.model_fields["TRANSCRIBE_MAX_SECONDS"].default == 60
    assert Settings.model_fields["TRANSCRIBE_MAX_BYTES"].default == 5 * 1024 * 1024
    assert Settings.model_fields["TRANSCRIBE_TIMEOUT_SECONDS"].default == 30.0
    assert Settings.model_fields["TRANSCRIBE_RETRY_ATTEMPTS"].default == 2

    with pytest.raises(ValidationError):
        Settings(TRANSCRIBE_LOCATION="europe-west1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Settings(TRANSCRIBE_MAX_SECONDS=5)
    with pytest.raises(ValidationError):
        Settings(TRANSCRIBE_TIMEOUT_SECONDS=0)


def test_transcribe_client_uses_dedicated_vertex_location(clean_registry):
    clean_registry.setattr(settings, "GOOGLE_GENAI_USE_VERTEXAI", True)
    clean_registry.setattr(settings, "GOOGLE_CLOUD_PROJECT", "proj")
    clean_registry.setattr(settings, "GOOGLE_CLOUD_LOCATION", "global")
    clean_registry.setattr(settings, "TRANSCRIBE_LOCATION", "eu")
    with patch("src.core.models.genai.Client") as client_cls:
        first = models.get_transcribe_client()
        second = models.get_transcribe_client()
    assert first is second
    client_cls.assert_called_once_with(vertexai=True, project="proj", location="eu")


def test_transcribe_client_uses_api_key_when_vertex_disabled(clean_registry):
    clean_registry.setattr(settings, "GOOGLE_GENAI_USE_VERTEXAI", False)
    with patch("src.core.models.genai.Client") as client_cls:
        models.get_transcribe_client()
    client_cls.assert_called_once_with(api_key=settings.api_key)


def test_get_client_for_role_routes_transcribe_to_dedicated_client(clean_registry):
    main_client = MagicMock(name="main")
    transcribe_client = MagicMock(name="transcribe")
    with (
        patch("src.core.models.get_genai_client", return_value=main_client),
        patch("src.core.models.get_transcribe_client", return_value=transcribe_client),
    ):
        assert models.get_client_for_role(ModelRole.TRANSCRIBE) is transcribe_client
        assert models.get_client_for_role(ModelRole.ROUTER) is main_client
        assert models.get_client_for_role(ModelRole.IMAGE) is main_client


async def test_validate_configured_models_checks_transcribe_on_its_own_client(clean_registry):
    clean_registry.setattr(settings, "MODEL_TRANSCRIBE", "transcribe-model")
    main_client = MagicMock()
    main_client.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="m"))
    transcribe_client = MagicMock()
    transcribe_client.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="t"))
    with (
        patch("src.core.models.get_genai_client", return_value=main_client),
        patch("src.core.models.get_transcribe_client", return_value=transcribe_client),
    ):
        problems = await models.validate_configured_models()
    assert problems == []
    transcribe_models = [c.kwargs["model"] for c in transcribe_client.aio.models.get.await_args_list]
    assert transcribe_models == ["transcribe-model"]
    main_models = [c.kwargs["model"] for c in main_client.aio.models.get.await_args_list]
    assert "transcribe-model" not in main_models


def test_role_override_wins(clean_registry):
    clean_registry.setattr(settings, "MODEL_QUOTE", "quote-model")
    assert get_model_id(ModelRole.QUOTE) == "quote-model"
    assert get_model_id(ModelRole.ROUTER) == "fallback-model"


def test_architect_role_defaults_to_chat_model_with_low_thinking():
    """Production defaults: architect runs on fast CHAT_MODEL_VERSION (3.5 Flash-Lite)
    with low thinking, decoupled from MODEL_VISION (3.8 Flash)."""
    profile = get_model_profile(ModelRole.ARCHITECT)
    assert profile.model == settings.CHAT_MODEL_VERSION
    assert profile.thinking_level == "low"
    assert build_thinking_config(ModelRole.ARCHITECT) == types.ThinkingConfig(
        thinking_level=types.ThinkingLevel.LOW
    )


def test_nothing_configured_means_no_generation_config(clean_registry):
    # The request must go out exactly as without a config (no behavior change).
    assert build_generate_content_config(ModelRole.ROUTER) is None
    assert build_retry_options(ModelRole.ROUTER) is None


def test_thinking_level_is_mapped_case_insensitively(clean_registry):
    clean_registry.setattr(settings, "THINKING_LEVEL_ROUTER", "Minimal")
    assert build_thinking_config(ModelRole.ROUTER) == types.ThinkingConfig(
        thinking_level=types.ThinkingLevel.MINIMAL
    )


def test_invalid_thinking_level_is_rejected(clean_registry):
    clean_registry.setattr(settings, "THINKING_LEVEL_QUOTE", "turbo")
    with pytest.raises(ValueError, match="THINKING_LEVEL_QUOTE"):
        build_thinking_config(ModelRole.QUOTE)


def test_chat_limits_apply_to_chat_roles_only(clean_registry):
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS", 12.5)
    clean_registry.setattr(settings, "LLM_MAX_OUTPUT_TOKENS", 1024)
    config = build_generate_content_config(ModelRole.TRIAGE)
    assert config is not None
    assert config.http_options is not None
    assert config.http_options.timeout == 12500  # milliseconds
    assert config.max_output_tokens == 1024
    assert get_model_profile(ModelRole.VISION).timeout_seconds is None


def test_retry_only_for_transient_errors(clean_registry):
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 2)
    retry = build_retry_options(ModelRole.ROUTER)
    assert retry is not None
    assert retry.attempts == 2
    assert set(retry.http_status_codes or []) == {408, 429, 500, 502, 503, 504}
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 1)
    assert build_retry_options(ModelRole.ROUTER) is None


def test_the_quote_agent_has_its_own_attempts(clean_registry):
    """Production logs 16-30 Nov 2026: the quote model sometimes stays silent and the
    20 s attempt times out, the retry answers in 2-18 s; a turn failed only when two
    attempts in a row stalled. The quote agent gets a third attempt, the others do not."""
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 2)
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS_QUOTE", 3)
    assert build_retry_options(ModelRole.QUOTE).attempts == 3
    assert build_adk_model(ModelRole.QUOTE).retry_options.attempts == 3
    for role in (ModelRole.ROUTER, ModelRole.TRIAGE, ModelRole.DESIGN):
        assert build_retry_options(role).attempts == 2


def test_without_a_quote_override_the_global_attempts_apply(clean_registry):
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 2)
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS_QUOTE", None)
    assert build_retry_options(ModelRole.QUOTE).attempts == 2


def test_one_attempt_turns_the_quote_retry_off_only(clean_registry):
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 2)
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS_QUOTE", 1)
    assert build_retry_options(ModelRole.QUOTE) is None
    assert build_retry_options(ModelRole.ROUTER) is not None


def test_the_quote_agent_has_its_own_timeout(clean_registry):
    """Production logs 2 Dec 2026: gemini-4-hydrogen answered in 10.7 s (median) to 18 s,
    with the 20 s chat timeout every attempt of a turn timed out and the turn failed
    (4 turns in a row for one user). The quote agent gets a longer timeout, the others do not;
    it wins over the chat timeout even when that one is higher."""
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS", 20.0)
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS_QUOTE", 30.0)
    assert build_generate_content_config(ModelRole.QUOTE).http_options.timeout == 30000
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS", 60.0)
    assert build_generate_content_config(ModelRole.QUOTE).http_options.timeout == 30000
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS", 20.0)
    for role in (ModelRole.ROUTER, ModelRole.TRIAGE, ModelRole.DESIGN):
        assert build_generate_content_config(role).http_options.timeout == 20000


def test_without_a_quote_timeout_the_chat_timeout_applies(clean_registry):
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS", 20.0)
    clean_registry.setattr(settings, "LLM_TIMEOUT_SECONDS_QUOTE", None)
    assert build_generate_content_config(ModelRole.QUOTE).http_options.timeout == 20000


def test_the_quote_timeout_default_and_bounds():
    """30 s x 3 attempts (~92 s with backoff) stays well under the 180 s turn limit."""
    field = Settings.model_fields["LLM_TIMEOUT_SECONDS_QUOTE"]
    assert field.default == 30.0
    assert field.default * Settings.model_fields["LLM_RETRY_ATTEMPTS_QUOTE"].default < 120
    with pytest.raises(ValidationError) as excinfo:
        Settings(LLM_TIMEOUT_SECONDS_QUOTE=0)
    assert any(err["loc"] == ("LLM_TIMEOUT_SECONDS_QUOTE",) for err in excinfo.value.errors())


def test_the_quote_attempts_default_and_bounds():
    assert Settings.model_fields["LLM_RETRY_ATTEMPTS_QUOTE"].default == 3
    with pytest.raises(ValidationError):
        Settings(LLM_RETRY_ATTEMPTS_QUOTE=0)


def test_adk_model_carries_id_and_retry(clean_registry):
    clean_registry.setattr(settings, "MODEL_ROUTER", "router-model")
    clean_registry.setattr(settings, "LLM_RETRY_ATTEMPTS", 3)
    model = build_adk_model(ModelRole.ROUTER)
    assert model.model == "router-model"
    assert model.retry_options is not None and model.retry_options.attempts == 3


def test_genai_client_uses_api_key_by_default(clean_registry):
    clean_registry.setattr(settings, "GOOGLE_GENAI_USE_VERTEXAI", False)
    with patch("src.core.models.genai.Client") as client_cls:
        models.get_genai_client()
    client_cls.assert_called_once_with(api_key=settings.api_key)


def test_genai_client_uses_vertex_when_enabled(clean_registry):
    clean_registry.setattr(settings, "GOOGLE_GENAI_USE_VERTEXAI", True)
    clean_registry.setattr(settings, "GOOGLE_CLOUD_PROJECT", "proj")
    clean_registry.setattr(settings, "GOOGLE_CLOUD_LOCATION", "europe-west1")
    with patch("src.core.models.genai.Client") as client_cls:
        models.get_genai_client()
    client_cls.assert_called_once_with(vertexai=True, project="proj", location="europe-west1")


def test_genai_client_is_a_singleton(clean_registry):
    with patch("src.core.models.genai.Client") as client_cls:
        first = models.get_genai_client()
        second = models.get_genai_client()
    assert first is second
    client_cls.assert_called_once()


async def test_validate_reports_unavailable_models(clean_registry):
    clean_registry.setattr(settings, "MODEL_QUOTE", "retired-model")

    async def fake_get(model: str, config: types.GetModelConfig):
        if model == "retired-model":
            raise genai_errors.ClientError(404, {"error": {"code": 404, "message": "not found"}})
        return SimpleNamespace(name=model)

    client = MagicMock()
    client.aio.models.get = AsyncMock(side_effect=fake_get)
    with (
        patch("src.core.models.get_genai_client", return_value=client),
        patch("src.core.models.get_transcribe_client", return_value=client),
    ):
        problems = await models.validate_configured_models()

    assert len(problems) == 1
    assert "retired-model" in problems[0]


async def test_validate_bounds_each_lookup_with_an_http_timeout(clean_registry):
    """The shared client has no HTTP timeout: an unanswered lookup hung the
    warm-up of syd-brain-00692 until the startup probe gave up."""
    clean_registry.setattr(settings, "MODEL_VALIDATION_TIMEOUT_SECONDS", 7.5)
    client = MagicMock()
    client.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="m"))
    with (
        patch("src.core.models.get_genai_client", return_value=client),
        patch("src.core.models.get_transcribe_client", return_value=client),
    ):
        await models.validate_configured_models()

    for call in client.aio.models.get.await_args_list:
        assert call.kwargs["config"] == types.GetModelConfig(http_options=types.HttpOptions(timeout=7500))


def test_agents_resolve_models_from_the_registry():
    from src.adk import agents

    assert agents.syd_orchestrator.model.model == get_model_id(ModelRole.ROUTER)
    assert agents.quote_agent.model.model == get_model_id(ModelRole.QUOTE)


# ── Guard: no hardcoded Gemini model IDs outside the registry ────────────────

_MODEL_LITERAL = re.compile(r"""["'/]gemini-[0-9a-z]""")
# config.py is the registry itself. scripts/ is covered too: operational
# scripts must resolve models through the registry like the app does.
_ALLOWED = {BACKEND_ROOT / "src" / "core" / "config.py"}


def test_no_hardcoded_gemini_model_ids():
    offenders = []
    for root in (BACKEND_ROOT / "src", BACKEND_ROOT / "scripts", BACKEND_ROOT / "main.py"):
        files = [root] if root.is_file() else root.rglob("*.py")
        for path in files:
            if path in _ALLOWED:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if _MODEL_LITERAL.search(line):
                    offenders.append(f"{path.relative_to(BACKEND_ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, (
        "Gemini model IDs must come from settings via src/core/models.py "
        "(ModelRole / get_model_id), not literals:\n" + "\n".join(offenders)
    )


def test_every_chat_agent_has_bounded_calls_and_thinking_level():
    """Production defaults: no chat agent may run without a thinking level and a
    per-call timeout (an unbounded call reached 45s on the retired preview model)."""
    from src.adk import agents

    for agent in (agents.syd_orchestrator, agents.triage_agent, agents.design_agent, agents.quote_agent):
        config = agent.generate_content_config
        assert config is not None, agent.name
        assert config.thinking_config is not None, agent.name
        assert config.http_options is not None and config.http_options.timeout, agent.name
        assert agent.model.retry_options is not None, agent.name


def test_image_generation_never_falls_back_to_a_chat_or_vision_model(clean_registry):
    """Renders use only the dedicated image model (MODEL_IMAGE): no fallback to
    CHAT_MODEL_VERSION (3.5 Flash-Lite) or MODEL_VISION (3.8 Flash)."""
    clean_registry.setattr(settings, "MODEL_VISION", "vision-model")
    assert get_model_id(ModelRole.IMAGE) == "image-model"
    assert get_model_profile(ModelRole.IMAGE).thinking_level is None
    imagen_source = (BACKEND_ROOT / "src" / "api" / "gemini_imagen.py").read_text(encoding="utf-8")
    roles_used = set(re.findall(r"ModelRole\.(\w+)", imagen_source))
    assert roles_used == {"IMAGE"}


async def test_validate_checks_every_model_even_when_a_lookup_times_out(clean_registry):
    import httpx

    clean_registry.setattr(settings, "MODEL_QUOTE", "slow-model")

    async def fake_get(model: str, config: types.GetModelConfig):
        if model == "slow-model":
            raise httpx.ReadTimeout("no answer")
        return SimpleNamespace(name=model)

    client = MagicMock()
    client.aio.models.get = AsyncMock(side_effect=fake_get)
    with (
        patch("src.core.models.get_genai_client", return_value=client),
        patch("src.core.models.get_transcribe_client", return_value=client),
    ):
        problems = await models.validate_configured_models()

    assert len(problems) == 1
    assert "slow-model" in problems[0] and "could not be verified" in problems[0]
    assert client.aio.models.get.await_count == len(set(models.configured_models().values()))


async def test_validate_looks_models_up_concurrently(clean_registry):
    """One step limit covers every lookup: sequential lookups of a slow but
    healthy API would add up past it."""
    in_flight = 0
    peak = 0

    async def fake_get(model: str, config: types.GetModelConfig):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return SimpleNamespace(name=model)

    client = MagicMock()
    client.aio.models.get = AsyncMock(side_effect=fake_get)
    with (
        patch("src.core.models.get_genai_client", return_value=client),
        patch("src.core.models.get_transcribe_client", return_value=client),
    ):
        await models.validate_configured_models()

    assert peak == len(set(models.configured_models().values())) > 1


def test_the_output_cap_is_on_by_default():
    """A looping answer is billed until the model's own limit (65k) without it."""
    assert type(settings).model_fields["LLM_MAX_OUTPUT_TOKENS"].default == 8192


def test_every_model_role_has_an_explicit_max_output_tokens_cap():
    """Every ModelRole (chat and helper) resolves a bounded max_output_tokens cap."""
    expected = {
        ModelRole.ROUTER: 8192,
        ModelRole.TRIAGE: 8192,
        ModelRole.DESIGN: 8192,
        ModelRole.QUOTE: 8192,
        ModelRole.CHANGE_CHECK: 1024,
        ModelRole.TRANSCRIBE: 1024,
        ModelRole.ARCHITECT: 3072,
        ModelRole.ROOM_SCOPE: 4096,
        ModelRole.VISION: 4096,
        ModelRole.SUMMARIZER: 4096,
        ModelRole.IMAGE: 4096,
        ModelRole.INSIGHT: 8192,
    }
    assert set(expected) == set(ModelRole)
    for role, cap in expected.items():
        assert models.get_max_output_tokens(role) == cap, role


def test_every_generate_content_call_sets_max_output_tokens():
    """AST guard: every direct google-genai `generate_content` call under src/ must pass
    a `config`, and every `GenerateContentConfig(...)` in those modules must explicitly
    set `max_output_tokens` (never omitted or literal None)."""
    offenders: list[str] = []
    for path in sorted((BACKEND_ROOT / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        has_generate_content = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else (
                node.func.id if isinstance(node.func, ast.Name) else ""
            )
            if name == "generate_content":
                has_generate_content = True
                cfg_kw = next((kw for kw in node.keywords if kw.arg == "config"), None)
                if cfg_kw is None or (isinstance(cfg_kw.value, ast.Constant) and cfg_kw.value.value is None):
                    offenders.append(f"{path.relative_to(BACKEND_ROOT)}:{node.lineno}: generate_content missing config")
        if not has_generate_content:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else (
                node.func.id if isinstance(node.func, ast.Name) else ""
            )
            if name == "GenerateContentConfig":
                cap_kw = next((kw for kw in node.keywords if kw.arg == "max_output_tokens"), None)
                if cap_kw is None or (isinstance(cap_kw.value, ast.Constant) and cap_kw.value.value is None):
                    offenders.append(
                        f"{path.relative_to(BACKEND_ROOT)}:{node.lineno}: GenerateContentConfig missing max_output_tokens"
                    )
    assert not offenders, (
        "All direct generate_content helpers must set max_output_tokens via get_max_output_tokens(ModelRole.<ROLE>):\n"
        + "\n".join(offenders)
    )
