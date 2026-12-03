"""Evals run on Vertex, like production: the Gemini API (with a key) is an error (3 Dec 2026)."""
import pytest
from tests.evals.vertex_backend import vertex_problem

VERTEX = {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": "prod-project", "GOOGLE_CLOUD_LOCATION": "global"}


@pytest.mark.parametrize("flag", ["true", "True", "1"])
def test_vertex_like_production_passes(flag: str) -> None:
    assert vertex_problem({**VERTEX, "GOOGLE_GENAI_USE_VERTEXAI": flag}) is None


@pytest.mark.parametrize("environ", [{}, {"GOOGLE_API_KEY": "k"}, {**VERTEX, "GOOGLE_GENAI_USE_VERTEXAI": "false"}])
def test_the_gemini_api_is_refused(environ: dict[str, str]) -> None:
    problem = vertex_problem(environ)
    assert problem is not None and "Vertex" in problem


@pytest.mark.parametrize("missing", ["GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION"])
def test_vertex_without_project_or_location_is_refused(missing: str) -> None:
    environ = {k: v for k, v in VERTEX.items() if k != missing}
    problem = vertex_problem(environ)
    assert problem is not None and missing in problem
