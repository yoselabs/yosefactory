"""A world for trying a workflow with no model: a small repo with a bug, a bare origin, and fakes on PATH.

``claude`` runs the Python it is handed (``prompt`` and ``again`` are given, ``answer`` is read back); ``uv`` stands in for the gate
and ``gh`` for GitHub. Used by this repo's workflow tests; a workflow author can use it the same way.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from yosefactory.git_env import for_repo

__all__ = ["World", "make_world"]

CLAUDE = f"""\
#!{sys.executable}
import json, pathlib, sys
prompt = sys.stdin.read() + " ".join(sys.argv)
scope = {{"prompt": prompt, "again": "## The previous attempt failed" in prompt, "answer": "built"}}
exec((pathlib.Path(__file__).parent / "agent.py").read_text(), scope)  # beside itself: HOME is hidden from an agent
print(json.dumps({{"type": "result", "result": scope["answer"], "session_id": "s1", "is_error": False, "num_turns": 1,
                  "usage": {{"input_tokens": 1, "output_tokens": 1}}}}))
"""
UV = """\
#!/bin/sh
# `uv run just check` is the gate: run every test and leave the summary blueprint would. Anything else runs as given.
shift
export PYTHONDONTWRITEBYTECODE=1  # a same-second, same-size edit must not be judged by a stale cache
if [ "$1 $2" = "just check" ]; then
  started="$(date +%Y-%m-%dT%H:%M:%S%z)"
  dir="$(git rev-parse --absolute-git-dir)/gate-logs"; mkdir -p "$dir"
  if python -m pytest -q -p no:cacheprovider >"$dir/tests.log" 2>&1; then state=ok status=pass; else state=failed status=FAIL; fi
  printf '{"run":"r","started":"%s","state":"%s","steps":{"tests":{"step":"tests","status":"%s","why":"pytest","log":"%s"}}}' \\
    "$started" "$state" "$status" "$dir/tests.log" >"$dir/summary.json"
  [ "$state" = ok ]; exit
fi
exec python -m "$@"
"""
GH = """\
#!/bin/sh
[ "$2" = view ] && exit 1
while [ $# -gt 0 ]; do [ "$1" = --body-file ] && cp "$2" "$HOME/pr-body.md"; [ "$1" = --title ] && echo "$2" >"$HOME/pr-title"; shift; done
echo https://example.test/pr/1
"""
SEED = {
    "calc.py": "def add(a, b):\n    return a - b\n\n\ndef double(a):\n    return a * 2\n",
    "tests/test_double.py": "from calc import double\n\n\ndef test_double():\n    assert double(2) == 4\n",
    "justfile": "install:\n    @true\n",
    ".gitignore": "__pycache__/\n",
}


@dataclass(frozen=True, slots=True)
class World:
    workflows: Path
    repo: Path
    origin: Path
    home: Path
    env: dict[str, str]

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=for_repo(self.env)).stdout.strip()

    def run(self, workflow: str, agent: str, *, task: str = "add(2, 3) returns -1", run_id: str = "run-1") -> dict[str, object]:
        """Run a shipped workflow with ``agent`` (Python source) as every agent step; the run's result as ``yose run`` prints it."""
        (self.home.parent / "bin" / "agent.py").write_text(agent, encoding="utf-8")
        argv = (
            sys.executable,
            "-m",
            "yosefactory",
            "run",
            "--workflow",
            str(self.workflows / f"{workflow}.yaml"),
            "--repo",
            str(self.repo),
        )
        done = subprocess.run((*argv, "--task", task, "--run-id", run_id), env=self.env, check=False, capture_output=True, text=True)
        if done.returncode not in {0, 1, 75}:  # 1 is a run that ended failed or stuck, 75 one that waits: the result is still on stdout
            raise RuntimeError(done.stderr)
        result: dict[str, object] = json.loads(done.stdout)
        return result

    @staticmethod
    def ran(result: dict[str, object]) -> list[str]:
        """Node ids in the order they ran; a failed visit ends in ``!``."""
        return [f"{node}{'' if ok else '!'}" for node, _, ok in result["ran"]]  # pyrefly: ignore[not-iterable]

    def published(self) -> list[str]:
        """Subjects of the commits the run pushed, newest first."""
        return self.git(self.origin, "log", "--format=%s", "yose/run-1").splitlines()

    def pr_body(self) -> str:
        path = self.home / "pr-body.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""


def make_world(tmp_path: Path, workflows: Path) -> World:
    """Build the repo, its origin and the fakes under ``tmp_path``; ``workflows`` is the folder the workflow files are in."""
    home, bin_dir, seed = tmp_path / "home", tmp_path / "bin", tmp_path / "seed"
    home.mkdir()
    bin_dir.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@x\n", encoding="utf-8")
    for name, text in (("claude", CLAUDE), ("uv", UV), ("gh", GH)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": os.pathsep.join((str(bin_dir), str(Path(sys.executable).parent), os.environ["PATH"])), "HOME": str(home)}
    for name, text in SEED.items():
        (seed / name).parent.mkdir(parents=True, exist_ok=True)
        (seed / name).write_text(text, encoding="utf-8")
    made = World(workflows, tmp_path / "repo", tmp_path / "origin.git", home, env)
    made.git(seed, "init", "-q", "-b", "main")
    made.git(seed, "add", "-A")
    made.git(seed, "commit", "-q", "-m", "first")
    made.git(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    made.git(tmp_path, "clone", "-q", str(made.origin), "repo")
    return made
