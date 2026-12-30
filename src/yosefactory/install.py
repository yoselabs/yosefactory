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
    code, output = proc.run(("just", "--summary"), folder, env=env_for("check", os.environ), timeout=60)
    return set(output.split()) if code == 0 else set()


def install_command(place: Place, folder: Path) -> tuple[str, ...]:
    if place.install:
        return place.install
    have = recipes(folder)
    for recipe in ("install", "bootstrap"):
        if recipe in have:
            return ("just", recipe)
    return ("uv", "sync") if (folder / "uv.lock").is_file() else ()
