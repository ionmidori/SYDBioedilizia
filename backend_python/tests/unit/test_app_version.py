"""One version for the whole repository (rule: CONTRIBUTING.md, "Versioning")."""
import json
import re
from pathlib import Path

import pytest
from src.core.version import APP_VERSION

REPO = Path(__file__).resolve().parents[3]


def test_version_is_plain_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION)


@pytest.mark.parametrize("manifest", ["package.json", "web_client/package.json"])
def test_frontend_manifests_have_the_same_version(manifest: str) -> None:
    data = json.loads((REPO / manifest).read_text(encoding="utf-8"))
    assert data["version"] == APP_VERSION


def test_latest_changelog_release_is_the_current_version() -> None:
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, flags=re.MULTILINE)
    assert releases[0] == APP_VERSION
