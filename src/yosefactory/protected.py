"""The paths that decide a verdict or instruct an agent: the gate's definition, tool configuration, and what agents are told.

One list for whoever must hold a change for the owner (the landing policy, a workflow's frozen-path check). Matching folds case:
on a file system that folds case (macOS by default) ``Justfile`` or ``.Config/x`` is written over the real file.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["ANYWHERE", "PATTERNS", "protected", "touched"]

#: Shell patterns over repo paths in which ``*`` also crosses ``/``.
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
#: File names that change what the tests or the interpreter do wherever they are.
ANYWHERE = ("conftest.py", "sitecustomize.py", "usercustomize.py")


def protected(path: str) -> bool:
    """Whether a change to ``path`` (a repo path with ``/``) is the owner's to decide."""
    folded = path.casefold()
    return folded.rsplit("/", 1)[-1] in ANYWHERE or any(fnmatchcase(folded, pattern) for pattern in PATTERNS)


def touched(paths: Iterable[str]) -> tuple[str, ...]:
    """The protected ones among ``paths``, in order."""
    return tuple(path for path in paths if protected(path))
