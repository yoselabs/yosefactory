"""Shared fixtures: the fake world the workflow tests run in."""

from __future__ import annotations

from pathlib import Path

import pytest

from yosefactory.fakes import World, make_world

WORKFLOWS = Path(__file__).parent.parent / "workflows"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path, WORKFLOWS)
