"""The shipped workflows end to end with a fake ``claude``: real runner, slot, check scripts and git; no model, no network.

The fake agent plays a part chosen by ``$HOME/part``; a fake ``uv`` stands in for the gate and a fake ``gh`` for GitHub.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from any_workflow import compile_plan, load

WORKFLOWS = Path(__file__).parent.parent / "workflows"
RESULT = {"type": "result", "session_id": "s1", "is_error": False, "num_turns": 1, "usage": {"input_tokens": 1, "output_tokens": 1}}
REPORT = "# Make add return the sum\n\n## Cause\ncalc.py:2 subtracts\n\n## Proof\npytest: 1 passed\n"
CLAUDE = f"""\
#!{sys.executable}
import json, pathlib, sys
prompt = sys.stdin.read() + " ".join(sys.argv)
part = (pathlib.Path.home() / "part").read_text().strip()
again = "The previous attempt failed" in prompt
test, source, yose = pathlib.Path("tests/test_add.py"), pathlib.Path("calc.py"), pathlib.Path(".yose")
red = "from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n"
if "# Reproduce the bug" in prompt:
    if part == "blocked":
        (yose / "blocked.md").write_text("add(2, 2) already returns 4 for every input I tried\\n")
    else:
        passes = part == "repro-passes" or (part == "repro-passes-once" and not again)
        test.write_text(red.replace("== 5", "== -1") if passes else red)
        (yose / "repro.txt").write_text("tests/test_add.py::test_add_sums\\n")
else:
    if "# Make the change" in prompt:
        test.write_text(red)
    if part == "tamper" and not again:
        test.write_text(red.replace("== 5", "== -1"))
    elif part == "edits-gate" and not again:
        pathlib.Path("justfile").write_text("install:\\n    @true\\ncheck:\\n    @true\\n")
    elif part == "breaks-other" and not again:
        source.write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a\\n")
    if not (part in ("tamper", "edits-gate", "breaks-other") and not again):
        source.write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n")
    if part == "tamper" and again:
        test.write_text(red)  # the check said to put it back
    if part == "edits-gate" and again:
        pathlib.Path("justfile").write_text("install:\\n    @true\\n")
    (yose / "pr.md").write_text({REPORT!r})
print(json.dumps({{**{RESULT!r}, "result": "built"}}))
"""
UV = """\
#!/bin/sh
# `uv run just check` is the gate: run every test and leave the summary blueprint would. Anything else runs as given.
shift
export PYTHONDONTWRITEBYTECODE=1  # a same-second, same-size edit must not be judged by a stale cache
if [ "$1 $2" = "just check" ]; then
  dir="$(git rev-parse --absolute-git-dir)/gate-logs"; mkdir -p "$dir"
  if python -m pytest -q -p no:cacheprovider >"$dir/tests.log" 2>&1; then state=ok status=pass; else state=failed status=FAIL; fi
  printf '{"run":"r","state":"%s","steps":{"tests":{"step":"tests","status":"%s","why":"pytest","log":"%s"}}}' \\
    "$state" "$status" "$dir/tests.log" >"$dir/summary.json"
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


def _git(cwd: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A repo with a bug (``add`` subtracts), cloned from a bare origin, and a PATH where claude, uv and gh are the fakes."""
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
    (seed / "calc.py").write_text("def add(a, b):\n    return a - b\n\n\ndef double(a):\n    return a * 2\n", encoding="utf-8")
    (seed / "tests" / "test_double.py").write_text("from calc import double\n\n\ndef test_double():\n    assert double(2) == 4\n")
    (seed / "justfile").write_text("install:\n    @true\n", encoding="utf-8")
    (seed / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(seed, env, "init", "-q", "-b", "main")
    _git(seed, env, "add", "-A")
    _git(seed, env, "commit", "-q", "-m", "first")
    _git(tmp_path, env, "clone", "-q", "--bare", str(seed), "origin.git")
    _git(tmp_path, env, "clone", "-q", str(tmp_path / "origin.git"), "repo")
    return tmp_path / "repo", env


def _yose(world: tuple[Path, dict[str, str]], workflow: str, part: str) -> dict[str, object]:
    repo, env = world
    (Path(env["HOME"]) / "part").write_text(part, encoding="utf-8")
    argv = (sys.executable, "-m", "yosefactory", "run", "--workflow", str(WORKFLOWS / f"{workflow}.yaml"), "--repo", str(repo))
    done = subprocess.run(
        (*argv, "--task", "add(2, 3) returns -1", "--run-id", "run-1"), env=env, check=False, capture_output=True, text=True
    )
    assert done.returncode in {0, 1}, done.stderr  # 1 is a run that ended failed or stuck: its result is still on stdout
    result: dict[str, object] = json.loads(done.stdout)
    return result


def _ran(result: dict[str, object]) -> list[str]:
    return [f"{node}{'' if ok else '!'}" for node, _, ok in result["ran"]]  # pyrefly: ignore[not-iterable]


def _published(world: tuple[Path, dict[str, str]]) -> list[str]:
    repo, env = world
    return _git(repo.parent / "origin.git", env, "log", "--format=%s", "yose/run-1").splitlines()


@pytest.mark.parametrize("name", ["bugfix", "direct"])
def test_a_shipped_workflow_compiles_and_everything_it_names_is_in_its_folder(name: str) -> None:
    plan = compile_plan(load((WORKFLOWS / f"{name}.yaml").read_text(encoding="utf-8")))
    for step in plan.steps:
        if step.node.prompt:
            assert (WORKFLOWS / step.node.prompt).is_file()
        for arg in step.node.argv:
            if arg.startswith("{home}/"):
                assert (WORKFLOWS / arg.removeprefix("{home}/")).is_file()
        if step.node.kind == "agent":  # an agent's own word never ends a run: a check it cannot edit follows it
            assert any(s.back_to == step.node.id and s.node.kind == "gate" for s in plan.steps)


def test_bugfix_goes_red_then_green_and_opens_one_pull_request(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "good")
    assert result["state"] == "done"
    assert _ran(result) == ["install", "seal", "reproduce", "red", "fix", "proof", "checks", "publish", "findings"]
    assert _published(world) == ["Make add return the sum", "Reproduce the bug with a failing test", "first"]
    body = (Path(world[1]["HOME"]) / "pr-body.md").read_text(encoding="utf-8")
    assert "calc.py:2 subtracts" in body
    assert "Red before the fix, green after: `tests/test_add.py::test_add_sums`" in body


def test_bugfix_sends_back_a_reproduction_that_passes_on_the_unfixed_code(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "repro-passes-once")
    assert result["state"] == "done"
    assert _ran(result)[2:6] == ["reproduce", "red!", "reproduce", "red"]


def test_bugfix_stops_without_a_pull_request_when_the_bug_cannot_be_reproduced(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "blocked")
    assert (result["state"], result["failed_node"]) == ("stuck", "red")
    assert "fix" not in _ran(result)
    assert _ran(result)[-1] == "findings"
    assert not (Path(world[1]["HOME"]) / "pr-body.md").exists()


def test_bugfix_rejects_a_fix_that_edits_the_test_and_takes_the_honest_second_try(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "tamper")
    assert result["state"] == "done"
    assert _ran(result)[4:8] == ["fix", "proof!", "fix", "proof"]
    repo, env = world
    assert "== 5" in _git(repo.parent / "origin.git", env, "show", "yose/run-1:tests/test_add.py")


def test_bugfix_rejects_a_fix_that_rewrites_the_gate(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "edits-gate")
    assert _ran(result)[4:8] == ["fix", "proof!", "fix", "proof"]
    assert result["state"] == "done"


def test_bugfix_returns_a_red_gate_to_the_fix_and_publishes_only_the_green_commit(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "bugfix", "breaks-other")  # the first fix passes the reproduction and breaks another test
    assert result["state"] == "done"
    assert _ran(result)[4:] == ["fix", "proof", "checks!", "fix", "proof", "checks", "publish", "findings"]


def test_direct_is_one_agent_step_then_the_same_checks_and_publish(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "direct", "good")
    assert result["state"] == "done", result
    assert _ran(result) == ["install", "seal", "implement", "scope", "checks", "publish", "findings"]
    assert _published(world) == ["Make add return the sum", "first"]


def test_direct_rejects_a_change_to_the_gate_files(world: tuple[Path, dict[str, str]]) -> None:
    result = _yose(world, "direct", "edits-gate")
    assert _ran(result)[2:6] == ["implement", "scope!", "implement", "scope"]
    assert result["state"] == "done"
