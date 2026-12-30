"""What every fake agent CLI shares: read the scenario beside the script, record how it was called, print the stream, exit.

A scenario is ``(lines, stderr, exit code)``. ``hang`` and ``stop`` print the first line, start a child and wait to be killed.
``before`` lets a fake leave what its CLI leaves beside the stream (Codex writes a rollout file).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type Line = Mapping[str, object]
type Scenario = tuple[Sequence[Line], str, int]

WAITS = ("hang", "stop")


def play(scenarios: dict[str, Scenario], version: str, before: Callable[[str], None] | None = None) -> None:
    here = Path(sys.argv[0]).resolve().parent
    if "--version" in sys.argv:
        sys.stdout.write(version + "\n")
        return
    if sys.argv[1:2] == ["export"]:  # opencode's transcript export after a run: not a launch, and it never waits
        sys.stdout.write("{}\n")
        return
    name = (here / "scenario").read_text(encoding="utf-8").strip()
    seen = {"argv": sys.argv[1:], "cwd": str(Path.cwd()), "stdin": sys.stdin.read(), "env": dict(os.environ)}
    (here / "seen.json").write_text(json.dumps(seen), encoding="utf-8")
    lines, err, code = scenarios["answer" if name in WAITS else name]
    if before is not None:
        before(name)
    if name in WAITS:
        sys.stdout.write(json.dumps(lines[0]) + "\n")
        sys.stdout.flush()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])  # a grandchild the stop must take along
        (here / "pids").write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")
        time.sleep(300)
    for line in lines:
        sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()
    sys.stderr.write(err)
    sys.exit(code)
