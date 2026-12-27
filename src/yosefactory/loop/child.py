"""One launch of one run, as its own process: ``python -m yosefactory.loop.child <run dir>``.

It holds the run's kernel lock for as long as it lives, so "is this run alive" has one answer that a dead process cannot fake,
and a second launch of the same run gives up at once (exit 75). It then runs the command in ``spec.json`` (``yose run ...``) and
writes what that printed to ``result.json`` with an atomic replace: a result is either whole or absent.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import IO

from any_lease import Leases

from yosefactory.loop import tree
from yosefactory.loop.files import BUSY, read_json, write_json

__all__ = ["main"]

_TAIL = 1500
_NOTE_EVERY_S = 0.2  # an agent started and orphaned inside one such gap is missed; the loop's own look is the second net


def _printed(stdout: str) -> dict[str, object] | None:
    for text in (stdout, stdout.strip().rsplit("\n", 1)[-1]):
        try:
            raw: object = json.loads(text)
        except ValueError:
            continue
        if isinstance(raw, dict):
            return {str(k): v for k, v in raw.items()}
    return None


def _result(launch: object, code: int, stdout: str, log: str, events: Path | None = None) -> dict[str, object]:
    # 0 done, 1 failed or stuck, 75 waiting: the run answered. 2 is a refusal: it never started.
    printed = _printed(stdout) if code in {0, 1, 2, 75} else None
    kind = ""
    if printed is not None and printed.get("state") == "refused":
        kind = str(printed.get("kind", ""))  # the refusal's own name for itself, not any text that quotes one
        log = f"{printed.get('reason', '')}\n{log}"
        printed = None
    if printed is None or not isinstance(printed.get("state"), str):
        last = log.strip().rsplit("\n", 1)[-1]  # a launch that died before it could answer: the exception that ended it
        state = "no_slot" if kind in {"NoFreeSlotError", "SlotReusedError"} or "NoFreeSlotError" in last else "error"
        return {"launch": launch, "state": state, "detail": f"yose run exited {code}: {log[-_TAIL:]}".strip()}
    failed = str(printed.get("failed_node") or "")
    outputs = printed.get("outputs")
    detail = str(outputs.get(failed, "")) if isinstance(outputs, dict) else ""
    if printed.get("parked"):
        detail = f"{detail}\nWhat it left uncommitted is on branch {printed['parked']}.".strip()
    waiting_on = ""
    if printed["state"] == "waiting":
        waiting_on = str(printed.get("waiting_on") or ("owner" if events is not None and _asked(events) else "quota"))
    return {
        "launch": launch,
        "state": printed["state"],
        "wake_at": printed.get("wake_at"),
        "waiting_on": waiting_on,
        "failed_node": failed,
        "detail": detail[-_TAIL:],
    }


def _asked(events: Path) -> bool:
    """Whether the run's latest start was followed by a question to the owner (its event file says so; the result does not yet)."""
    asked = False
    try:
        lines = events.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            row: object = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            if row.get("type") == "run" and row.get("state") == "start":
                asked = False
            asked = asked or row.get("type") == "question"
    return asked


def _run(command: list[str], printed: IO[str], log: IO[str]) -> int:
    """Run the command to its end, noting what runs under it, and end whatever it leaves behind (an agent that outlived it)."""
    noted: dict[str, object] = {}
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=printed, stderr=log) as run:
        while True:
            with contextlib.suppress(OSError):
                noted.update(tree.note(run.pid))
            try:
                code = run.wait(timeout=_NOTE_EVERY_S)
            except subprocess.TimeoutExpired:
                continue
            tree.end(noted, signal.SIGKILL, spare=os.getpid())
            return code


def main(argv: list[str]) -> int:
    run_dir = Path(argv[0])
    spec = read_json(run_dir / "spec.json")
    if spec is None:
        return 2
    command = spec.get("argv")
    held = Leases(Path(str(spec["leases"]))).try_claim(f"run/{spec['run_id']}", label="yose loop run")
    if held is None or not isinstance(command, list):
        return BUSY
    with held:
        # A stop signals the whole group. The command gets it too and ends itself (the runner stops its agent first); this process
        # must outlive it, because the lock it holds is how the loop knows the run is still shutting down.
        signal.signal(signal.SIGTERM, lambda _signum, _frame: None)
        log_path = run_dir / "out.log"
        start = log_path.stat().st_size if log_path.exists() else 0
        # Output goes to files, not pipes: a pipe would keep this process reading until the last thing the run started let go of it.
        printed_path = run_dir / "printed.json"
        with log_path.open("a", encoding="utf-8") as log, printed_path.open("w", encoding="utf-8") as printed:
            code = _run([str(a) for a in command], printed, log)
        with log_path.open(encoding="utf-8", errors="replace") as log:
            log.seek(start)
            written = log.read()
        stdout = printed_path.read_text(encoding="utf-8", errors="replace")
        write_json(
            run_dir / "result.json",
            _result(spec.get("launch"), code, stdout, written, Path(str(spec["events"])) if spec.get("events") else None),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
