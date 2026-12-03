"""The evals run on Vertex, like production: the Gemini API with a key is an error (3 Dec 2026).

scripts/run-evals.mjs copies the backend of the Cloud Run service; this check also covers
tests/evals/run_evals.py launched by hand. Same rule as scripts/run-evals-lib.mjs (vertexProblem).
"""
from collections.abc import Mapping


def vertex_problem(environ: Mapping[str, str]) -> str | None:
    """Why `environ` would not run the evals on Vertex like production; None when it does."""
    flag = environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower()
    if flag not in ("true", "1"):
        return ("GOOGLE_GENAI_USE_VERTEXAI is not true: the evals must run on Vertex like production, "
                "never on the Gemini API.")
    missing = [name for name in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION") if not environ.get(name)]
    return f"Vertex without {' and '.join(missing)}." if missing else None
