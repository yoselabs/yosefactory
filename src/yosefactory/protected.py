from __future__ import annotations

from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["ANYWHERE", "PATTERNS", "protected", "touched"]


PATTERNS = (
    "justfile",
    ".justfile",
    ".config/*",
    ".github/*",
    ".claude/*",
    "pyproject.toml",
    "uv.lock",
    "uv.toml",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    "pyrefly.toml",
    ".python-version",
    "mise.toml",
    ".mise.toml",
    ".tool-versions",
    ".env",
    ".envrc",
    ".gitattributes",
    ".gitmodules",
    ".pre-commit-config.yaml",
    "agents.md",
    "claude.md",
    ".mcp.json",
    "yose.toml",
)

ANYWHERE = ("conftest.py", "sitecustomize.py", "usercustomize.py")


def protected(path: str) -> bool:
    folded = path.casefold()
    return folded.rsplit("/", 1)[-1] in ANYWHERE or any(fnmatchcase(folded, pattern) for pattern in PATTERNS)


def touched(paths: Iterable[str]) -> tuple[str, ...]:
    return tuple(path for path in paths if protected(path))
