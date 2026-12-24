"""ADK model objects built from the Gemini model registry (src/core/models.py)."""
from __future__ import annotations

from google.adk.models.google_llm import Gemini
from google.genai import types

from src.adk.latency_plugin import count_model_request
from src.core.models import ModelRole, build_retry_options, get_model_id


def build_adk_model(role: ModelRole) -> Gemini:
    """Model ID + retry policy for an ADK agent, resolved from settings. ADK adds
    the retry policy to these HTTP options; the hook counts every attempt."""
    http_options = types.HttpOptions(async_client_args={"event_hooks": {"request": [count_model_request]}})
    return Gemini(
        model=get_model_id(role),
        retry_options=build_retry_options(role),
        client_kwargs={"http_options": http_options},
    )
