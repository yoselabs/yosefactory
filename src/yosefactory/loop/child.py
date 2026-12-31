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
from yosefactory.loop.files import BUSY, document

__all__ = ["main"]

_TAIL = 1500
_NOTE_EVERY_S = 0.2


def _printed(stdout: str) -> dict[str, object] | None:
    for text in (stdout, stdout.strip().rsplit("\n", 1)[-1]):
        try:
            raw: object = json.loads(text)
        except ValueError:
            continue
        if isinstance(raw, dict):
            entries: dict[object, object] = raw
            return {str(k): v for k, v in entries.items()}
    return None


def _result(launch: object, code: int, stdout: str, log: str, events: Path | None = None) -> dict[str, object]:

    printed = _printed(stdout) if code in {0, 1, 2, 75} else None
    kind = ""
    if printed is not None and printed.get("state") == "refused":
        kind = str(printed.get("kind", ""))
        if kind == "WorkflowChangedError" and printed.get("digest"):
            return {"launch": launch, "state": "changed", "detail": str(printed["digest"])[:128]}
        log = f"{printed.get('reason', '')}\n{log}"
        printed = None
    if printed is None or not isinstance(printed.get("state"), str):
        last = log.strip().rsplit("\n", 1)[-1]
        state = "no_slot" if kind in {"NoFreeSlotError", "SlotReusedError"} or "NoFreeSlotError" in last else "error"
        return {"launch": launch, "state": state, "detail": f"yose run exited {code}: {log[-_TAIL:]}".strip()}
    failed = str(printed.get("failed_node") or "")
    outputs = printed.get("outputs")
    entries: dict[object, object] = outputs if isinstance(outputs, dict) else {}
    detail = str(entries.get(failed, ""))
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
    spec = document(run_dir / "spec.json").get()
    if spec is None:
        return 2
    command = spec.get("argv")
    held = Leases(Path(str(spec["leases"]))).try_claim(f"run/{spec['run_id']}", label="yose loop run")
    if held is None or not isinstance(command, list):
        return BUSY
    with held:
        signal.signal(signal.SIGTERM, lambda _signum, _frame: None)
        log_path = run_dir / "out.log"
        start = log_path.stat().st_size if log_path.exists() else 0

        printed_path = run_dir / "printed.json"
        with log_path.open("a", encoding="utf-8") as log, printed_path.open("w", encoding="utf-8") as printed:
            arguments: list[object] = command
            code = _run([str(a) for a in arguments], printed, log)
        with log_path.open(encoding="utf-8", errors="replace") as log:
            log.seek(start)
            written = log.read()
        stdout = printed_path.read_text(encoding="utf-8", errors="replace")
        events = Path(str(spec["events"])) if spec.get("events") else None
        document(run_dir / "result.json").write(_result(spec.get("launch"), code, stdout, written, events))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
