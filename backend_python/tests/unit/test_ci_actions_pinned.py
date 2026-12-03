"""Every action a workflow uses is pinned to a full commit SHA.

A tag can be moved to other code; on `pull_request_target` the Semantic PR Validator
started to fail at startup with the only action still used by tag (3 Dec 2026).
Local actions (`./...`) and Docker images are exempt.
"""
import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
USES = re.compile(r"^\s*-?\s*uses:\s*(?P<ref>\S+)", re.MULTILINE)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def test_every_workflow_action_is_pinned_to_a_commit_sha() -> None:
    loose = [
        f"{path.name}: {match['ref']}"
        for path in sorted(WORKFLOWS.glob("*.y*ml"))
        for match in USES.finditer(path.read_text(encoding="utf-8"))
        if not match["ref"].startswith(("./", "docker://")) and not PINNED.match(match["ref"])
    ]
    assert loose == []
