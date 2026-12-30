"""The whole factory in one pass, through its command line, with a fake agent: no model, no network.

A task goes in, the ``direct`` workflow runs in a slot, the runner is killed while the agent works and is started again, the
checks pass, the change is published as a pull request and landed into a local origin, and what happened is in the usage
ledger and the run's event file. The fakes are the three programs at the edge: ``claude``, ``uv`` (the gate) and ``gh``.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from yosefactory.usage import ledger_path

WORKFLOW = Path(__file__).parent.parent / "workflows" / "direct.yaml"
TASK = "add(2, 3) returns -1"
RUN = "ticket-1"
RESULT = {
    "type": "result",
    "result": "built",
    "session_id": "s1",
    "is_error": False,
    "num_turns": 1,
    "total_cost_usd": 0.02,
    "usage": {"input_tokens": 120, "output_tokens": 30},
}
# The agent: the first time it is started it says so and hangs (the test kills the runner then); after that it does the work.
CLAUDE = f"""\
#!{sys.executable}
import json, pathlib, sys, time
sys.stdin.read()
home = pathlib.Path.home()
marker = pathlib.Path(__file__).parent / "started"  # beside itself: HOME is hidden from an agent
if not marker.exists():
    marker.write_text("1")
    time.sleep(600)
pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n")
pathlib.Path("tests/test_add.py").write_text("from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n")
pathlib.Path(".yose/pr.md").write_text("# Make add return the sum\\n\\n## Cause\\ncalc.py:2 subtracts\\n")
print(json.dumps({RESULT!r}))
"""
UV = """\
#!/bin/sh
# `uv run just check` is the gate: run every test and leave the summary blueprint would.
export PYTHONDONTWRITEBYTECODE=1
shift
started="$(date +%Y-%m-%dT%H:%M:%S%z)"
dir="$(git rev-parse --absolute-git-dir)/gate-logs"; mkdir -p "$dir"
if python -m pytest -q -p no:cacheprovider >"$dir/tests.log" 2>&1; then state=ok status=pass; else state=failed status=FAIL; fi
printf '{"run":"r","started":"%s","state":"%s","steps":{"tests":{"step":"tests","status":"%s","why":"pytest","log":"%s"}}}' \\
  "$started" "$state" "$status" "$dir/tests.log" >"$dir/summary.json"
[ "$state" = ok ]
"""
# GitHub, kept beside the bare origin: a created pull request gets refs/pull/1/head there, as GitHub gives it.
GH = f"""\
#!{sys.executable}
import json, pathlib, subprocess, sys
home, args = pathlib.Path.home(), sys.argv[1:]
origin, pull = home.parent / "origin.git", home / "pull.json"
def git(*a):
    return subprocess.run(("git", *a), cwd=origin, check=True, capture_output=True, text=True).stdout.strip()
if args[:2] == ["pr", "view"]:
    sys.exit(1)
if args[:2] == ["pr", "create"]:
    head, title = args[args.index("--head") + 1], args[args.index("--title") + 1]
    sha = git("rev-parse", f"refs/heads/{{head}}")
    git("update-ref", "refs/pull/1/head", sha)
    here = {{"full_name": "o/r"}}
    pull.write_text(json.dumps({{"state": "open", "draft": False, "title": title, "base": {{"ref": "main", "repo": here}},
                                "head": {{"ref": head, "sha": sha, "repo": here}}}}))
    print("https://example.test/pr/1")
elif args[0] == "api" and args[1].endswith("/pulls/1"):
    print(pull.read_text())
elif args[0] == "api" and "/reviews" in args[1]:
    print("[]")
elif args[0] == "api":
    with (home / "gh-posts.txt").open("a") as log:
        log.write(" ".join(args[1:]) + "\\n")
"""


def _git(cwd: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A repository with a bug and landing switched on, cloned from a bare origin; claude, uv and gh are the fakes."""
    home, bin_dir = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = t\n\temail = t@x\n", encoding="utf-8")
    for name, text in (("claude", CLAUDE), ("uv", UV), ("gh", GH)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": os.pathsep.join((str(bin_dir), str(Path(sys.executable).parent), os.environ["PATH"])), "HOME": str(home)}
    seed = tmp_path / "seed"
    (seed / "tests").mkdir(parents=True)
    (seed / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (seed / "tests" / "test_calc.py").write_text("import calc\n\n\ndef test_it_imports():\n    assert calc.add\n", encoding="utf-8")
    (seed / "justfile").write_text("install:\n    @true\n", encoding="utf-8")
    (seed / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    (seed / "yose.toml").write_text('[run]\nwhere = "direct"\n\n[land]\nenabled = true\n', encoding="utf-8")
    _git(seed, env, "init", "-q", "-b", "main")
    _git(seed, env, "add", "-A")
    _git(seed, env, "commit", "-q", "-m", "first")
    _git(tmp_path, env, "clone", "-q", "--bare", str(seed), "origin.git")
    _git(tmp_path, env, "clone", "-q", str(tmp_path / "origin.git"), "repo")
    return tmp_path / "repo", env


def _yose(world: tuple[Path, dict[str, str]], *args: str) -> subprocess.Popen[str]:
    repo, env = world
    argv = (sys.executable, "-m", "yosefactory", *args, "--repo", str(repo))
    return subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _result(process: subprocess.Popen[str]) -> object:
    out, err = process.communicate(timeout=120)
    assert process.returncode == 0, err
    return json.loads(out)


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_task_runs_is_killed_resumes_passes_its_checks_lands_and_is_on_record(world: tuple[Path, dict[str, str]]) -> None:
    repo, env = world
    origin, home = repo.parent / "origin.git", Path(env["HOME"])
    run = ("run", "--workflow", str(WORKFLOW), "--task", TASK, "--run-id", RUN)

    # The run starts, reaches the agent, and the runner dies there (kill -9: it gets no chance to tidy up).
    first = _yose(world, *run)
    deadline = time.monotonic() + 60
    while not (repo.parent / "bin" / "started").exists():
        assert first.poll() is None, first.communicate()[1]
        assert time.monotonic() < deadline, "the agent was never started"
        time.sleep(0.05)
    first.send_signal(signal.SIGKILL)
    first.communicate(timeout=30)

    # Started again with the same id: what finished is read back, the agent step runs again in the same slot, the rest follows.
    result = _result(_yose(world, *run))
    assert isinstance(result, dict)
    assert result["state"] == "done", result
    assert [node for node, _, _ in result["ran"]] == ["implement", "scope", "checks", "publish", "findings"]  # install and seal: kept
    assert "https://example.test/pr/1" in result["outputs"]["publish"]
    head = _git(origin, env, "rev-parse", f"refs/heads/yose/{RUN}")
    assert _git(origin, env, "rev-parse", "refs/pull/1/head") == head
    assert _git(origin, env, "show", "main:calc.py").endswith("a - b")  # published, not merged yet

    # Usage: every agent launch, gate verdict and run end is a ledger row, and the usage verb sums the launches.
    # The ledger is the owner's, outside the repository, where no slot can write it.
    rows = [row for row in _lines(ledger_path(repo, env)) if row["run"] == RUN]
    launches = [row for row in rows if row.get("kind", "launch") == "launch"]
    assert (launches[-1]["node"], launches[-1]["state"], launches[-1]["cost_usd"], launches[-1]["output"]) == (
        "implement",
        "done",
        0.02,
        30,
    )
    assert [(row["node"], row["ok"]) for row in rows if row.get("kind") == "gate"] == [("scope", True), ("checks", True)]
    assert [row["state"] for row in rows if row.get("kind") == "run"] == ["done"]
    usage = _result(_yose(world, "usage"))
    assert isinstance(usage, list)
    assert sum(line["done"] for line in usage) == 1

    # Events: both starts of the run, each node, the shell steps and the agent's end are in the run's own file.
    events = _lines(repo / ".yose" / "events" / f"{RUN}.jsonl")
    assert [e["state"] for e in events if e["type"] == "run"] == ["start", "start", "end"]
    assert next(e for e in events if e["type"] == "run" and e["state"] == "end")["result"] == "done"
    ended = [e["node"] for e in events if e["type"] == "node" and e["state"] == "end" and e["ok"]]
    assert ended == ["install", "seal", "implement", "scope", "checks", "publish", "findings"]
    assert any(e["type"] == "tool" and e["node"] == "publish" and e["exit"] == 0 for e in events)
    assert any(e["type"] == "end" and e["node"] == "implement" and e["cost_usd"] == 0.02 for e in events)

    # Landing: the pull request is merged on the target's tip, gated, and pushed to the origin; the policy on main allowed it.
    # The lander works in a clone of its own, never in the repository the slots live in.
    lander = repo.parent / "lander"
    _git(repo.parent, env, "clone", "-q", str(origin), str(lander))
    landed = _result(_yose((lander, env), "land", "pr", "--pr", "1", "--head", head))
    assert isinstance(landed, dict)
    assert landed["state"] == "landed", landed["detail"]
    assert _git(origin, env, "rev-parse", "main") == landed["sha"]
    assert _git(origin, env, "show", "main:calc.py").endswith("a + b")
    assert _git(origin, env, "merge-base", "--is-ancestor", head, "main") == ""
    assert "yose land: **landed**" in (home / "gh-posts.txt").read_text(encoding="utf-8")
    assert [line["state"] for line in _lines(lander / ".yose" / "land.jsonl")] == ["landed"]

    # The slot is free again for the next task.
    slots = _result(_yose(world, "slot", "status"))
    assert isinstance(slots, list)
    assert [slot["state"] for slot in slots] == ["free"] * len(slots)
