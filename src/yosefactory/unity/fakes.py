"""Builders for tests of the Unity code: a folder Unity would open, and an Editor bound to the fake Unity command in ``tests/fakes``."""

from __future__ import annotations

import os
from pathlib import Path

from yosefactory.unity.editor import EDITOR_ENV, PROBE, Editor, editor_for, find_project

__all__ = ["FAKE", "make_editor", "make_project"]

FAKE = Path(__file__).resolve().parents[3] / "tests" / "fakes" / "unity"  # only there in a checkout: these builders are for its tests


def make_project(root: Path, *, probe: bool = False) -> Path:
    """A minimal Unity project folder at ``root``; with ``probe``, a stand-in probe file where the Editor code looks for it."""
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


def make_editor(root: Path, scenario: str = "ok") -> Editor:
    """An Editor for the project at ``root`` that starts the fake; ``scenario`` picks what the fake does."""
    project = find_project(root)
    env = {"PATH": os.environ.get("PATH", ""), EDITOR_ENV: str(FAKE), "FAKE_UNITY": scenario}
    return Editor(project, editor_for(project, env), env, root / "Logs" / "yose", "osxuniversal")
