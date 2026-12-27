"""Shared fixtures: the fake world the workflow tests run in, and builders for the Unity tests (a project folder, a fake Editor)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from yosefactory.fakes import World, make_world
from yosefactory.unity.editor import EDITOR_ENV, PROBE, Editor, editor_for, find_project

if TYPE_CHECKING:
    from collections.abc import Callable

WORKFLOWS = Path(__file__).parent.parent / "workflows"
FAKE = Path(__file__).parent / "fakes" / "unity"


def _make_project(root: Path, *, probe: bool = False) -> Path:
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings" / "ProjectVersion.txt").write_text(
        "m_EditorVersion: 6000.7.1f1\nm_EditorVersionWithRevision: 6000.7.1f1 (abc)\n", encoding="utf-8"
    )
    (root / "Assets").mkdir()
    (root / "Assets" / "A.cs").write_text("class A {}", encoding="utf-8")
    if probe:
        (root / PROBE).parent.mkdir(parents=True)
        (root / PROBE).write_text("// probe", encoding="utf-8")
    return root


def _make_editor(root: Path, scenario: str = "ok") -> Editor:
    project = find_project(root)
    env = {"PATH": os.environ.get("PATH", ""), EDITOR_ENV: str(FAKE), "FAKE_UNITY": scenario}
    return Editor(project, editor_for(project, env), env, root / "Logs" / "yose", "osxuniversal")


@pytest.fixture
def make_project() -> Callable[..., Path]:
    """``make_project(root, probe=False)``: a folder Unity would open."""
    return _make_project


@pytest.fixture
def make_editor() -> Callable[..., Editor]:
    """``make_editor(root, scenario="ok")``: an Editor for the project at ``root`` that starts the fake."""
    return _make_editor


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path, WORKFLOWS)
