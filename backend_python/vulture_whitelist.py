"""Vulture whitelist for intentional framework/protocol symbols.

Vulture scans this file alongside ``src/`` and ``main.py`` (see ``[tool.vulture]``
in ``pyproject.toml``). Keep entries minimal and document why each symbol is
required so real dead code is never silently hidden.
"""
# ruff: noqa

# BatchWriter.__aexit__(self, exc_type, exc, tb) — required by Python's async
# context manager protocol (src/db/batching.py).
tb  # type: ignore[name-defined]
