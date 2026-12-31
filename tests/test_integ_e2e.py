from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from yosefactory.slots import Pool
from yosefactory.usage import ledger_path

from .test_land import ON, _git

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / "workflows"

MK = r"""
set -euo pipefail
W="$1"; SLOTS="$2"; PY="$3"; REAL_UV="$4"
mkdir -p "$W/bin" "$W/ctl/prompts" "$W/ctl/gh"
cat >"$W/bin/just" <<SH
#!/usr/bin/env bash
case "\${1:-}" in
  install|bootstrap) echo "fake just \$1: ok"; exit 0;;
  --evaluate) sed -n 's/^yose_slots *:= *"\{0,1\}\([0-9]*\)"\{0,1\}.*/\1/p' justfile | grep . || exit 1;;
  check) exec "$W/bin/uv" run just check;;
  *) echo "fake just: no recipe \$1" >&2; exit 1;;
esac
SH
cat >"$W/bin/uv" <<SH
#!/usr/bin/env bash
CTL="$W/ctl"
if [ "\${1:-}" = run ] && [ "\${2:-}" = just ] && [ "\${3:-}" = check ]; then
  started="\$(date +%Y-%m-%dT%H:%M:%S%z)"
  G="\$(git rev-parse --absolute-git-dir)/gate-logs"; mkdir -p "\$G"
  F="\$(git rev-parse --path-format=absolute --git-common-dir)/objects/gate_fail"  # a sandboxed gate sees no control folder
  n=\$(cat "\$F" 2>/dev/null || echo 0)
  export PYTHONDONTWRITEBYTECODE=1
  if [ "\$n" -gt 0 ]; then
    echo \$((n-1)) >"\$F"
    echo "lint: E501 line too long (forced failure, \$n left)" >"\$G/test.log"
    st=FAIL; state=failed; code=1
  elif "$PY" -m pytest -q -p no:cacheprovider tests >"\$G/test.log" 2>&1; then st=pass; state=ok; code=0
  else st=FAIL; state=failed; code=1; fi
  printf '{"run":"fake-%s","started":"%s","state":"%s","seconds":1,"steps":{"test":{"step":"test","status":"%s",\
"why":"exit %s","seconds":1,"log":"%s"}}}\n' "\$\$" "\$started" "\$state" "\$st" "\$code" "\$G/test.log" >"\$G/summary.json"
  exit \$code
fi
if [ "\${1:-}" = run ] && [ "\${2:-}" = pytest ]; then shift 2; export PYTHONDONTWRITEBYTECODE=1; exec "$PY" -m pytest "\$@"; fi
exec "$REAL_UV" "\$@"
SH
cat >"$W/bin/gh" <<SH
#!/usr/bin/env bash
CTL="$W/ctl"
printf '%s\n' "\$*" >>"\$CTL/gh.calls"; env >"\$CTL/gh.env"
if [ "\$1 \$2" = "pr view" ]; then f="\$CTL/gh/\$(echo "\$3" | tr / _)"; [ -f "\$f" ] && cat "\$f" && exit 0; exit 1; fi
if [ "\$1 \$2" = "pr create" ]; then
  while [ \$# -gt 0 ]; do case "\$1" in --head) head="\$2";; --body-file) cp "\$2" "\$CTL/gh/body.md";; esac; shift; done
  n=\$(ls "\$CTL/gh" | grep -c yose_ || true); url="https://example.invalid/pr/\$((n+1))"
  echo "\$url" >"\$CTL/gh/\$(echo "\$head" | tr / _)"; echo "\$url"; exit 0
fi
exit 1
SH
cat >"$W/bin/claude" <<SH
#!/usr/bin/env bash
CTL="$W/ctl"
n=\$(ls "\$CTL/prompts" | grep -c stdin || true)
cat >"\$CTL/prompts/\$n.stdin"
P="\$CTL/prompts/\$n.stdin"
echo '{"type":"system","subtype":"init","session_id":"s-'\$n'","model":"claude-fake"}'
[ ! -f "\$CTL/claude_sleep" ] || { echo started >"\$CTL/claude_started"; sleep "\$(cat "\$CTL/claude_sleep")"; }
f=\$(cat "\$CTL/claude_fail" 2>/dev/null || echo 0)
if [ "\$f" -gt 0 ]; then echo \$((f-1)) >"\$CTL/claude_fail"; echo "fake claude: forced crash" >&2; exit 1; fi
mkdir -p .yose
if head -n1 "\$P" | grep -q '^# Reproduce'; then
  printf 'from calc import add\n\n\ndef test_add_adds():\n    assert add(2, 3) == 5\n' >tests/test_add.py
  echo 'tests/test_add.py::test_add_adds' >.yose/repro.txt
elif head -n1 "\$P" | grep -q '^# Fix the bug'; then
  sed -i.bak 's/return a - b  # bug/return a + b/' calc.py; rm -f calc.py.bak
  printf '# Make add add\n\n## Cause\ncalc.py:2\n\n## Fix\nplus\n\n## Proof\n1 passed\n\n## Not verified\nnothing\n' >.yose/pr.md
else
  grep -q 'def mul' calc.py || printf '\n\ndef mul(a, b):\n    return a * b\n' >>calc.py
  printf 'from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n' >tests/test_mul.py
  printf '# Add mul\n\n## What and why\ncalc.py: mul\n\n## Proof\n1 passed\n\n## Not verified\nnothing\n' >.yose/pr.md
fi
[ ! -f "\$CTL/claude_noresult" ] || exit 0
echo '{"type":"result","subtype":"success","result":"built","session_id":"s-'\$n'","is_error":false,"num_turns":2,\
"duration_ms":1234,"total_cost_usd":0.25,"usage":{"input_tokens":100,"cache_read_input_tokens":1000,"cache_creation_input_tokens":50,"output_tokens":10}}'
SH
printf '#!/bin/sh\necho "the fake codex must not be reached" >&2; exit 97\n' >"$W/bin/codex"
chmod +x "$W"/bin/*
git init -q --bare -b main "$W/origin.git"
git init -q -b main "$W/repo"; cd "$W/repo"
git config user.name op; git config user.email op@localhost
mkdir tests
printf 'def add(a, b):\n    return a - b  # bug\n\n\ndef sub(a, b):\n    return a - b\n' >calc.py
printf 'from calc import sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2\n' >tests/test_calc.py
printf 'yose_slots := "%s"\n\ninstall:\n    true\n\ncheck:\n    true\n' "$SLOTS" >justfile
printf '__pycache__/\n.cache/\n' >.gitignore
git add -A; git commit -qm init; git remote add origin "$W/origin.git"; git push -q -u origin main 2>/dev/null
"""


class World:
    def __init__(self, root: Path, slots: int = 1) -> None:
        self.root, self.repo, self.ctl = root, root / "repo", root / "ctl"
        real_uv = shutil.which("uv") or "/usr/bin/false"
        subprocess.run(("bash", "-c", MK, "mk", str(root), str(slots), sys.executable, real_uv), check=True, capture_output=True)
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}", "XDG_STATE_HOME": str(root / "state")}
        self._started: list[subprocess.Popen[str]] = []

    def argv(self, run_id: str, workflow: str = "direct", task: str = "Add a mul(a, b) function to calc.py") -> list[str]:
        file = str(WORKFLOWS / f"{workflow}.yaml")
        return [
            sys.executable,
            "-m",
            "yosefactory",
            "run",
            "--workflow",
            file,
            "--repo",
            str(self.repo),
            "--task",
            task,
            "--run-id",
            run_id,
        ]

    def run(self, run_id: str, workflow: str = "direct", **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self.argv(run_id, workflow), cwd=ROOT, env={**self.env, **env}, capture_output=True, text=True, timeout=120, check=False
        )

    def start(self, run_id: str, *, keep: bool = False) -> subprocess.Popen[str]:

        out = subprocess.PIPE if keep else subprocess.DEVNULL
        child = subprocess.Popen(self.argv(run_id), cwd=ROOT, env=self.env, stdout=out, stderr=out, text=True)
        self._started.append(child)
        return child

    def close(self) -> None:

        for child in self._started:
            if child.poll() is None:
                child.kill()
            child.wait()
        for pid in _left_under(self.root):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)

    def knob(self, name: str, value: object = "") -> None:
        folder = self.repo / ".git" / "objects" if name == "gate_fail" else self.ctl
        (folder / name).write_text(str(value), encoding="utf-8")

    def wait_for(self, name: str, seconds: float = 30) -> None:
        end = time.monotonic() + seconds
        while not (self.ctl / name).exists():
            assert time.monotonic() < end, f"{name} never appeared"
            time.sleep(0.05)

    def usage(self) -> list[dict[str, object]]:

        rows = [json.loads(line) for line in ledger_path(self.repo, self.env).read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row.get("kind") not in {"gate", "run"}]

    def events(self, run_id: str) -> list[dict[str, object]]:
        return [json.loads(line) for line in (self.repo / ".yose" / "events" / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()]

    def pushed(self) -> set[str]:
        out = subprocess.run(
            ("git", "branch", "--format=%(refname:short)"), cwd=self.root / "origin.git", capture_output=True, text=True, check=True
        )
        return set(out.stdout.split())


def _left_under(root: Path) -> list[int]:

    here = str(root.resolve())
    found: list[int] = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            cwd = str((entry / "cwd").readlink())
            argv = (entry / "cmdline").read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if int(entry.name) != os.getpid() and (cwd == here or cwd.startswith(here + os.sep) or here in argv):
            found.append(int(entry.name))
    return found


def _number(value: object) -> float:
    assert isinstance(value, (int, float)), value
    return value


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    made = World(tmp_path / "w")
    try:
        yield made
    finally:
        made.close()


def _typed(done: subprocess.CompletedProcess[str]) -> None:

    assert "Traceback" not in done.stderr, done.stderr[-600:]
    assert "internal error" not in done.stderr, done.stderr[-300:]


def test_direct_ends_in_a_pushed_branch_and_one_draft_pr(world: World) -> None:
    done = world.run("d1")
    result = json.loads(done.stdout)
    assert done.returncode == 0, done.stderr[-800:]
    assert result["state"] == "done", done.stderr[-800:]
    assert [name for name, _, _ in result["ran"]] == ["install", "seal", "implement", "scope", "checks", "publish", "note", "findings"]
    assert world.pushed() == {"main", "yose/d1"}
    assert (world.ctl / "gh.calls").read_text(encoding="utf-8").count("pr create --draft --base main --head yose/d1") == 1
    assert [(r["run"], r["node"], r["cost_usd"], r["output"]) for r in world.usage()] == [("d1", "implement", 0.25, 10)]
    assert sum(_number(e["cost_usd"]) for e in world.events("d1") if e["type"] == "end") == 0.25


def test_bugfix_ends_in_red_then_green_commits_and_one_draft_pr(world: World) -> None:
    done = world.run("b1", "bugfix")
    result = json.loads(done.stdout)
    assert done.returncode == 0, done.stderr[-800:]
    assert result["state"] == "done", done.stderr[-800:]
    assert [name for name, _, _ in result["ran"]] == [
        "install",
        "seal",
        "reproduce",
        "red",
        "fix",
        "proof",
        "checks",
        "publish",
        "note",
        "findings",
    ]
    body = (world.ctl / "gh" / "body.md").read_text(encoding="utf-8")
    assert "failing test committed (red)" in body
    assert "tests/test_add.py::test_add_adds" in body
    assert [r["node"] for r in world.usage()] == ["reproduce", "fix"]


def test_a_gate_red_twice_then_green_still_publishes(world: World) -> None:
    world.knob("gate_fail", 3)
    result = json.loads(world.run("g1").stdout)
    assert result["state"] == "done"
    assert [ok for name, _, ok in result["ran"] if name == "checks"] == [False, False, True]
    assert len(world.usage()) == 3


def test_a_runner_killed_mid_agent_resumes_and_publishes_once(world: World) -> None:
    world.knob("claude_sleep", 60)
    first = world.start("k1")
    world.wait_for("claude_started")
    first.kill()
    first.wait()
    (world.ctl / "claude_sleep").unlink()
    result = json.loads(world.run("k1").stdout)
    assert result["state"] == "done"
    assert next(name for name, _, _ in result["ran"]) == "implement"
    assert (world.ctl / "gh.calls").read_text(encoding="utf-8").count("pr create") == 1


def test_a_run_whose_agent_gave_no_result_parks_its_leftovers_and_frees_the_slot(world: World) -> None:
    world.knob("claude_noresult")
    result = json.loads(world.run("n1").stdout)
    assert (result["state"], result["failed_node"], result["parked"]) == ("failed", "implement", "yose/parked/n1")
    (world.ctl / "claude_noresult").unlink()
    assert json.loads(world.run("n2").stdout)["state"] == "done"


def test_the_same_run_id_started_twice_at_once_launches_one_agent(tmp_path: Path) -> None:
    world = World(tmp_path / "w", slots=2)
    try:
        world.knob("claude_sleep", 2)
        both = [world.start("dup", keep=True), world.start("dup", keep=True)]
        said = [p.communicate(timeout=120) for p in both]
        codes = sorted(p.returncode for p in both)
        assert codes == [0, 2], said
        refused = next(json.loads(out) for p, (out, _) in zip(both, said, strict=True) if p.returncode == 2)
        assert (refused["state"], refused["kind"]) == ("refused", "RunLiveError"), said
        assert len(list((world.ctl / "prompts").glob("*.stdin"))) == 1, said
    finally:
        world.close()


def _held_setup(world: World) -> contextlib.AbstractContextManager[None]:

    return Pool(world.repo, world.env).setting_up()


def test_two_starts_of_one_run_id_that_overlap_before_git_leave_one_going_and_one_told_so(tmp_path: Path) -> None:

    world = World(tmp_path / "w", slots=2)
    try:
        with _held_setup(world):
            first = world.start("dup", keep=True)
            time.sleep(1.5)
            second = world.run("dup")
            assert first.poll() is None
        out, err = first.communicate(timeout=120)
        assert (second.returncode, json.loads(second.stdout)["kind"]) == (2, "RunLiveError"), (second.stdout, second.stderr)
        assert (first.returncode, json.loads(out)["state"]) == (0, "done"), (out, err)
        assert len(list((world.ctl / "prompts").glob("*.stdin"))) == 1
    finally:
        world.close()


def test_two_different_runs_that_reach_git_at_the_same_moment_both_run(tmp_path: Path) -> None:

    world = World(tmp_path / "w", slots=2)
    try:
        with _held_setup(world):
            both = [world.start("one", keep=True), world.start("two", keep=True)]
            time.sleep(1.5)
            assert [p.poll() for p in both] == [None, None]
        said = [p.communicate(timeout=180) for p in both]
        assert [p.returncode for p in both] == [0, 0], said
        assert sorted(json.loads(out)["state"] for out, _ in said) == ["done", "done"], said
    finally:
        world.close()


def test_a_failed_run_does_not_exit_zero(world: World) -> None:

    world.knob("claude_fail", 2)
    done = world.run("f1")
    assert json.loads(done.stdout)["state"] == "failed"
    assert done.returncode != 0


def test_a_failed_run_says_on_stdout_why_its_node_failed(world: World) -> None:

    world.knob("claude_fail", 100)
    done = world.run("f1")
    result = json.loads(done.stdout)
    assert done.returncode != 0
    assert (result["state"], result["failed_node"]) == ("failed", "implement")
    assert "worker_failed" in result["failure"]
    assert "fake claude: forced crash" in result["failure"]


def test_an_agent_that_crashed_once_is_tried_again(world: World) -> None:

    world.knob("claude_fail", 1)
    assert json.loads(world.run("f1").stdout)["state"] == "done"


def test_no_free_slot_is_a_typed_refusal(world: World) -> None:
    world.knob("claude_sleep", 3)
    first = world.start("a")
    world.wait_for("claude_started")
    second = world.run("b")
    first.wait(timeout=120)
    assert second.returncode != 0
    _typed(second)
    assert "no free slot" in second.stdout


def test_starting_a_live_run_id_is_a_typed_refusal(world: World) -> None:
    world.knob("claude_sleep", 3)
    first = world.start("a")
    world.wait_for("claude_started")
    second = world.run("a")
    first.wait(timeout=120)
    _typed(second)
    assert "is running in slot-1" in second.stdout


@pytest.mark.parametrize("case", ["missing workflow", "bad run id", "other task", "origin gone"])
def test_an_operator_mistake_is_a_typed_refusal(world: World, case: str) -> None:
    argv = world.argv("r1")
    if case == "missing workflow":
        argv[argv.index("--workflow") + 1] = "workflows/nope.yaml"
    elif case == "bad run id":
        argv[-1] = "a/b"
    elif case == "other task":
        assert world.run("r1").returncode == 0
        argv[argv.index("--task") + 1] = "something else"
    else:
        shutil.move(world.root / "origin.git", world.root / "origin.gone")
    _typed(subprocess.run(argv, cwd=ROOT, env=world.env, capture_output=True, text=True, timeout=120, check=False))


def test_publish_gets_the_token_gh_is_authenticated_with(world: World) -> None:

    assert world.run("t1", GH_TOKEN="tok-123").returncode == 0
    assert "GH_TOKEN=tok-123" in (world.ctl / "gh.env").read_text(encoding="utf-8")


def test_the_gate_node_leaves_its_verdict_in_the_event_file(world: World) -> None:

    world.knob("gate_fail", 1)
    world.run("g1")
    assert any(e["type"] == "tool" and e["node"] == "checks" for e in world.events("g1"))


def test_an_error_over_mcp_names_its_reason(world: World) -> None:

    async def call() -> str:
        transport = StdioTransport(command=sys.executable, args=["-m", "yosefactory", "mcp"], cwd=str(ROOT), env=world.env)
        args = {"workflow": str(WORKFLOWS / "direct.yaml"), "repo": str(world.repo), "task": "t", "run_id": "a/b"}
        async with Client(transport) as client:
            result = await client.call_tool("run", args)
            return "\n".join(block.text for block in result.content if block.type == "text")

    assert "use letters, digits" in asyncio.run(call())


def test_the_command_the_docs_name_exists() -> None:

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "yose" in project.get("scripts", {})
    done = subprocess.run(("yose", "--help"), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "run" in done.stdout


def _landing_setup(world: World, *, held: bool = False) -> str:
    (world.repo / "yose.toml").write_text(ON)
    _git(world.repo, "add", "yose.toml")
    _git(world.repo, "commit", "-qm", "policy")
    _git(world.repo, "push", "-q", "origin", "main")
    gh = world.root / "bin/gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, subprocess, sys\n"
        f"ctl = pathlib.Path({str(world.ctl)!r})\norigin = {str(world.root / 'origin.git')!r}\n"
        "args = sys.argv[1:]\n"
        "with (ctl / 'gh.calls').open('a') as out: out.write(' '.join(args) + '\\n')\n"
        "state = ctl / 'pull.json'\n"
        "def git(*args): return subprocess.check_output(['git', '-C', origin, *args], text=True).strip()\n"
        "if args[:2] == ['pr', 'view']:\n"
        "    if state.exists(): print('https://example.invalid/pr/1'); sys.exit(0)\n"
        "    sys.exit(1)\n"
        "if args[:2] == ['pr', 'create']:\n"
        "    branch = args[args.index('--head') + 1]; head = git('rev-parse', branch)\n"
        "    subprocess.check_call(['git', '-C', origin, 'update-ref', 'refs/pull/1/head', head])\n"
        "    state.write_text(json.dumps(dict(number=1, state='open', draft=True, title='Run', "
        "base=dict(ref='main', repo=dict(full_name='o/r')), "
        "head=dict(ref=branch, sha=head, repo=dict(full_name='o/r')))))\n"
        "    print('https://example.invalid/pr/1'); sys.exit(0)\n"
        "if args[:2] == ['pr', 'ready']:\n"
        "    pr = json.loads(state.read_text()); pr['draft'] = False; state.write_text(json.dumps(pr)); sys.exit(0)\n"
        "if args[0] == 'api':\n"
        "    print('[]' if '/reviews?' in args[1] else state.read_text() if '/pulls/' in args[1] else '{}'); sys.exit(0)\n"
        "sys.exit(1)\n"
    )
    if held:
        agent = world.root / "bin/claude"
        agent.write_text(
            agent.read_text().replace(
                "mkdir -p .yose\n", "mkdir -p .yose src/yosefactory\nprintf 'changed\\n' >src/yosefactory/runner.py\n"
            )
        )
    return _git(world.root / "origin.git", "rev-parse", "main")


def test_a1_a_green_direct_run_lands_its_exact_gated_head_once(world: World) -> None:
    before = _landing_setup(world)
    done = world.run("land1")
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    head = _git(world.root / "origin.git", "rev-parse", "yose/land1")
    assert result["landing"]["state"] == "landed", result
    assert result["landing"]["sha"] == head
    assert _git(world.root / "origin.git", "rev-parse", "main") == head != before
    assert not json.loads((world.ctl / "pull.json").read_text())["draft"]
    calls = (world.ctl / "gh.calls").read_text()
    again = json.loads(world.run("land1").stdout)
    assert again["landing"] == result["landing"]
    assert (world.ctl / "gh.calls").read_text() == calls


def test_a2_a_direct_run_without_policy_keeps_the_draft_and_existing_github_calls(world: World) -> None:
    before = _git(world.root / "origin.git", "rev-parse", "main")
    done = world.run("off1")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["landing"]["state"] == "off"
    assert _git(world.root / "origin.git", "rev-parse", "main") == before
    calls = (world.ctl / "gh.calls").read_text().splitlines()
    assert len(calls) == 2
    assert calls[0].startswith("pr view ")
    assert calls[1].startswith("pr create --draft ")


def test_a3_a_direct_run_touching_a_factory_safety_path_is_held_as_a_draft(world: World) -> None:
    before = _landing_setup(world, held=True)
    done = world.run("held1")
    assert done.returncode == 0, done.stderr
    landing = json.loads(done.stdout)["landing"]
    assert landing["state"] == "held"
    assert any("src/yosefactory/runner.py" in reason for reason in landing["reasons"])
    assert _git(world.root / "origin.git", "rev-parse", "main") == before
    assert json.loads((world.ctl / "pull.json").read_text())["draft"]
    assert "pr ready" not in (world.ctl / "gh.calls").read_text()


def test_failed_landing_is_reported_without_failing_or_losing_the_publication(world: World) -> None:
    before = _landing_setup(world)
    gh = world.root / "bin/gh"
    gh.write_text(gh.read_text().replace("if args[:2] == ['pr', 'ready']:\n", "if args[:2] == ['pr', 'ready']:\n    sys.exit(1)\n"))
    done = world.run("fail-land")
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["state"] == "done"
    assert result["outputs"]["publish"] == "https://example.invalid/pr/1"
    assert result["landing"]["state"] == "held"
    assert "ready" in result["landing"]["detail"]
    assert _git(world.root / "origin.git", "rev-parse", "main") == before
    pr = json.loads((world.ctl / "pull.json").read_text())
    assert pr["state"] == "open"
    assert pr["draft"]
