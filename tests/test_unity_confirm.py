"""The Mac confirmation script, run end to end against the fake editor: every question gets an answer line."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "src" / "yosefactory" / "unity" / "confirm.py"
FAKE = Path(__file__).resolve().parent / "fakes" / "unity"


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "game"
    (project / "ProjectSettings").mkdir(parents=True)
    (project / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.7.1f1\n", encoding="utf-8")
    (project / "Assets").mkdir()
    (project / "Assets" / "A.cs").write_text("public class A {}\n", encoding="utf-8")
    return project


def _confirm(tmp_path: Path, *args: str, **extra: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "YOSE_UNITY": str(FAKE),
        "YOSE_CONFIRM_DIR": str(tmp_path / "confirm"),
        "YOSE_CONFIRM_TIMEOUT": "30",
        "YOSE_CONFIRM_PAUSE": "1",
        **extra,
    }
    done = subprocess.run((sys.executable, str(SCRIPT), *args), check=False, capture_output=True, text=True, env=env, timeout=120)
    answers: dict[str, str] = {}
    for file in (tmp_path / "confirm").glob("*/answers.txt"):
        for line in file.read_text(encoding="utf-8").splitlines():
            answers.setdefault(line.split(" ", 1)[0], line)
    return done, answers


def test_every_question_is_answered_and_the_project_is_left_alone(tmp_path: Path) -> None:
    project = _project(tmp_path)
    before = sorted(str(p.relative_to(project)) for p in project.rglob("*"))

    done, answers = _confirm(tmp_path, str(project), FAKE_UNITY_SLEEP="2")

    assert done.returncode == 0, done.stderr
    assert sorted(answers, key=lambda q: int(q[1:])) == [f"Q{n}" for n in range(1, 11)]
    assert "6000.7.1f1" in answers["Q1"]
    assert "exit 0" in answers["Q3"]
    assert "[Exiting batchmode successfully now!]" in answers["Q3"]
    assert "exit A 0, exit B 0" in answers["Q4"]
    assert "while the first runs: yes" in answers["Q5"]
    assert "second exit 1" in answers["Q5"]
    assert "another Unity instance" in answers["Q5"]
    assert "exit 1" in answers["Q6"]
    assert "[error CS]" in answers["Q6"]
    assert "left behind: yes" in answers["Q7"]
    assert "next run exit 1" in answers["Q7"]  # the fake never clears a stale lock; what real Unity does is the question
    assert 'total="3"' in answers["Q9"]
    assert sorted(str(p.relative_to(project)) for p in project.rglob("*")) == before
    assert answers["Q1"] in done.stdout


def test_a_subset_runs_only_the_questions_named(tmp_path: Path) -> None:
    done, answers = _confirm(tmp_path, str(_project(tmp_path)), YOSE_CONFIRM_ONLY="6")

    assert done.returncode == 0, done.stderr
    assert sorted(answers) == ["Q1", "Q2", "Q6"]


def test_a_folder_that_is_not_a_unity_project_is_refused(tmp_path: Path) -> None:
    done, answers = _confirm(tmp_path, str(tmp_path))

    assert done.returncode == 2
    assert answers == {}


def test_help_prints_usage_and_starts_nothing_and_an_unknown_flag_is_refused(tmp_path: Path) -> None:
    done, answers = _confirm(tmp_path, "--help")
    assert done.returncode == 0
    assert "usage: confirm.py" in done.stdout
    assert answers == {}
    assert not (tmp_path / "confirm").exists()
    assert _confirm(tmp_path, "--no-such-flag")[0].returncode == 2
