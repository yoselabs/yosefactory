"""Fake gates produce the same start timestamp as gate-runner."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.fakes import UV

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("code", [0, 1])
def test_fake_gate_records_when_it_began(tmp_path: Path, code: int) -> None:
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    tools = tmp_path / "bin"
    tools.mkdir()
    # Advance the fake clock during pytest: summary.started must precede the test, not follow it.
    clock = tmp_path / "clock"
    clock.write_text("2026-12-30T10:00:00+0000")
    (tools / "date").write_text(f"#!/bin/sh\ncat '{clock}'\n")
    (tools / "python").write_text(f"#!/bin/sh\necho 2026-12-30T10:01:00+0000 > '{clock}'\nexit {code}\n")
    (tools / "uv").write_text(UV)
    for tool in tools.iterdir():
        tool.chmod(0o755)
    done = subprocess.run(
        (str(tools / "uv"), "run", "just", "check"),
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"},
        check=False,
    )
    assert done.returncode == code
    summary = json.loads((tmp_path / ".git/gate-logs/summary.json").read_text())
    assert dt.datetime.strptime(summary["started"], "%Y-%m-%dT%H:%M:%S%z") == dt.datetime(2026, 12, 30, 10, tzinfo=dt.UTC)
