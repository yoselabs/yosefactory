"""How a checkout is made ready to work in: the project's own command, else the first usual one the checkout has."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from yosefactory import proc
from yosefactory.place import env_for

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.place import Place

__all__ = ["install_command", "recipes"]


def recipes(folder: Path) -> set[str]:
    """The recipes ``just`` offers in ``folder`` (imports included); empty when there is no justfile or no ``just``."""
    code, output = proc.run(("just", "--summary"), folder, env=env_for("check", os.environ), timeout=60)
    return set(output.split()) if code == 0 else set()


def install_command(place: Place, folder: Path) -> tuple[str, ...]:
    """How this project makes a checkout ready: ``[run] install`` of its ``yose.toml``, else the first of ``just install``,
    ``just bootstrap`` and ``uv sync`` that the checkout has; empty when it has none of them (nothing to install)."""
    if place.install:
        return place.install
    have = recipes(folder)
    for recipe in ("install", "bootstrap"):
        if recipe in have:
            return ("just", recipe)
    return ("uv", "sync") if (folder / "uv.lock").is_file() else ()
