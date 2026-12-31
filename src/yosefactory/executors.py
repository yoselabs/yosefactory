from __future__ import annotations

import fcntl
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import proc, repo_box
from yosefactory.checks.watch import queue_event
from yosefactory.place import env_for
from yosefactory.prior import gate
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from any_workflow import Node

__all__ = ["one_check_at_a_time", "proc", "shell"]

_TAIL = 4000
_GATE_ARGVS = (("just", "check"), ("uv", "run", "just", "check"))
_TASK_DATA = re.compile(r"(?:--[A-Za-z0-9][A-Za-z0-9_-]*=)?\{task\}")
_SCRIPT_OPTION = re.compile(r"(?:-[a-z]*[cerp][a-z]*|--(?:eval|evaluate|command|execute|expression|print|run))", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\{(?:task|slot|run|home)\}")


_SHELLS = ("bash", "sh")


_LOCK_POLL = 0.5
_HOLDER_CHARS = 120


def _lock_holder(path: Path) -> dict[str, object]:
    try:
        who, pid, since = path.read_text(encoding="utf-8", errors="replace").splitlines()[:3]
        return {"who": "".join(c for c in who if c.isprintable())[:_HOLDER_CHARS], "pid": int(pid), "since": float(since)}
    except (OSError, ValueError):
        return {"who": "another check"}


@contextmanager
def one_check_at_a_time(who: str = "", waiting: Callable[[dict[str, object]], None] | None = None) -> Generator[None]:
    path = Path(os.environ.get("YOSE_CHECK_LOCK") or Path.home() / ".yose" / "check.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    began, told = time.time(), None
    with path.open("a+", encoding="utf-8") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                holder = _lock_holder(path)
                if waiting is not None and holder != told:
                    waiting({"state": "waiting", "for": "check lock", "since": began, "holder": holder})
                    told = holder
                time.sleep(_LOCK_POLL)
        try:
            lock.seek(0)
            lock.truncate()
            lock.write(f"{who or 'a check'}\n{os.getpid()}\n{time.time()}\n")
            lock.flush()
            yield
        finally:
            lock.seek(0)
            lock.truncate()
            fcntl.flock(lock, fcntl.LOCK_UN)


def _says_waiting(node: Node, ctx: Context) -> Callable[[dict[str, object]], None] | None:
    events = ctx.events
    if events is None:
        return None

    def say(queue: dict[str, object]) -> None:
        events.write("gate", **queue_event(node.id, ctx.attempt, queue, at=time.time()))

    return say


def shell(node: Node, ctx: Context) -> Outcome:
    if node.kind == "gate" or tuple(node.argv) in _GATE_ARGVS:
        with one_check_at_a_time(f"run {ctx.run}", _says_waiting(node, ctx)):
            return _shell(node, ctx)
    return _shell(node, ctx)


def _shell(node: Node, ctx: Context) -> Outcome:

    for index, arg in enumerate(node.argv):
        if "{task}" in arg and (
            index == 0
            or not _TASK_DATA.fullmatch(arg)
            or _SCRIPT_OPTION.fullmatch(node.argv[index - 1])
            or _SCRIPT_OPTION.fullmatch(arg.split("=", 1)[0])
        ):
            return Outcome(
                ok=False,
                output='{task} must be a data argument, never a program or interpreter script. Use [bash, -c, \'echo "$1"\', _, "{task}"].',
            )
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run, "{home}": str(ctx.home or ctx.slot)}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)
    if argv in _GATE_ARGVS:
        return gate(node, ctx)
    env = {**env_for("tool", os.environ), "YOSE_RECEIPTS": json.dumps(dict(ctx.receipts))}
    started = time.monotonic()
    code, output = repo_box.run(
        argv, ctx.slot, options=repo_box.LaunchOptions(env=env, timeout=node.timeout_s, slot=ctx.slot, place=ctx.place, home=ctx.home)
    )
    stopped = f"\n(stopped: ran past its {node.timeout_s}s limit)" if code is None else ""
    script = node.argv[1:2] if node.argv[0] in _SHELLS else node.argv[:1]
    workflow_script = bool(script and script[0].startswith("{home}/"))
    note = "Ran as a plain step without a base comparison.\n" if node.kind == "gate" and not workflow_script else ""
    output = note + output[-(_TAIL - len(note) - len(stopped)) :] + stopped
    if ctx.events:
        ctx.events.write(
            "tool",
            node=node.id,
            attempt=ctx.attempt,
            id=f"{node.id}-{ctx.attempt}",
            text=" ".join(argv),
            done=True,
            ok=code == 0,
            exit=code,
            ms=round((time.monotonic() - started) * 1000),
            out=output,
        )
    return Outcome(ok=code == 0, output=output)
