"""Guard on the texts the client reads (decision of 2 Dec 2026).

To the client the quote goes to «SYD Bioedilizia»: no text the client reads, or the
model reads and may repeat, names a team, a technician, a review or an automatic
system as who handles the request. "Revisione" as a version of the quote is «versione».
The draft itself stays declared «generata automaticamente» (transparency on the AI,
decision of 3 Dec 2026: `test_draft_disclosure.py`). The admin's texts (dashboard,
admin emails, logs, identifiers in the code) keep their words.

Sources: the fixed replies of the quote tool, the step guides, the card signals,
the prompts and session block of the chat agents, the client's errors, the client's
email and PDF, the company info seed (the site's copy is pinned equal to it by
`test_company_info_seed.py`). Docstrings, comments and log calls are not read.
"""
import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
import src
from src.services.email_templates import client_quote_email
from src.services.quote_state import CLIENT_STATUS_LABEL_IT, QuoteStatus, client_status_label_it
from src.services.quote_step import SEND_BUTTON

FORBIDDEN = re.compile(
    r"\bteam\b|\btecnico\b|\brevision[ei]\b|\brevisionat\w*|\besamin\w*|sistema automatico|\brev\.",
    re.IGNORECASE,
)

SRC = Path(src.__file__).resolve().parent

# Modules whose string literals reach the client, or the model that writes to the client.
CLIENT_MODULES = (
    "tools/quote_tools.py",
    "services/quote_step.py",
    "services/card_event.py",
    "prompts/components/modes.py",
    "prompts/components/company.py",
    "prompts/components/compaction.py",
    "adk/agents.py",
    "adk/session_context.py",
    "adk/adk_orchestrator.py",
    "core/exceptions.py",
    "services/pdf_service.py",
)
_LOGGERS = frozenset({"logger", "log", "_log", "_logger"})


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _logged(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in _LOGGERS
        ):
            found.update(id(child) for child in ast.walk(node))
    return found


def _texts(path: Path) -> Iterator[tuple[int, str]]:
    """The string literals of a module, without docstrings and log calls."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = _docstrings(tree) | _logged(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
            yield node.lineno, node.value


def _json_texts(value: object, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _json_texts(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _json_texts(child, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


def _hits(texts: Iterator[tuple[object, str]]) -> list[str]:
    return [f"{where}: {match.group(0)!r} in {text[:160]!r}" for where, text in texts if (match := FORBIDDEN.search(text))]


@pytest.mark.parametrize("module", CLIENT_MODULES)
def test_no_client_text_names_a_team_or_a_review(module: str) -> None:
    assert _hits(_texts(SRC / module)) == []


def test_the_company_info_seed_names_no_team_or_review() -> None:
    seed = json.loads((SRC / "data" / "company_info.seed.json").read_text(encoding="utf-8"))
    assert _hits(_json_texts(seed)) == []


@pytest.mark.parametrize("revision", [1, 3])
def test_the_client_email_names_no_team_or_review(revision: int) -> None:
    email = client_quote_email(
        client_name="Maria", quote_number="SYD-2026-001", grand_total=1000, revision=revision,
        admin_message="Ci vediamo giovedì.",
    )
    for part in (email.subject, email.text, email.html):
        assert _hits(iter([("email", part)])) == []
    assert "Messaggio da SYD Bioedilizia" in email.text


def test_the_client_reads_the_status_without_a_team() -> None:
    labels = [*CLIENT_STATUS_LABEL_IT.values(), client_status_label_it("unknown")]
    assert _hits(iter(enumerate(labels))) == []
    assert set(CLIENT_STATUS_LABEL_IT) == set(QuoteStatus)


def test_the_send_button_names_the_request() -> None:
    assert SEND_BUTTON == "Invia richiesta"
