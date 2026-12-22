"""Version of the running backend, read from `pyproject.toml`.

`pyproject.toml` ships in the Docker image (uv needs it), and the project is a
uv "virtual" one, so `importlib.metadata` has no entry for it.
"""
import tomllib
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"

APP_VERSION: str = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]
