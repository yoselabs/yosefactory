"""``python -m yosefactory.loop``: run the loop, look at it, stop it, and add tickets to the local ticket file."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_lease import Leases

from yosefactory.loop import AlreadyRunningError, LocalTracker, Store, build, load, request_stop

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["main", "status"]


def status(repo: Path) -> dict[str, object]:
    """Whether a loop runs here, whether it tripped, and every ticket it knows with its state and why it waits."""
    state = repo / ".yose"
    leases = Leases(state / "leases")
    store = Store(state / "loop" / "loop.sqlite")
    try:
        rows: list[dict[str, object]] = [
            {**asdict(w), "run_id": w.run_id, "alive": leases.probe_claim(f"run/{w.run_id}").held} for w in store.all()
        ]
        return {"loop": "running" if leases.probe_claim("loop").held else "not running", "tripped": store.meta("tripped"), "tickets": rows}
    finally:
        store.close()


def _retry(repo: Path, ticket: str) -> str:
    store = Store(repo / ".yose" / "loop" / "loop.sqlite")
    try:
        work = store.get(ticket)
        if work is None or work.state not in ("parked", "done", "lost"):
            return f"{ticket}: nothing to retry"
        store.put(replace(work, fingerprint=""))  # reads as changed text: the next look starts a new run of it
        store.set_meta("streak", "0")
        store.set_meta("tripped", "")
        return f"{ticket}: starts again as a new run when it is ready in the tracker"
    finally:
        store.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m yosefactory.loop", description=__doc__)
    sub = parser.add_subparsers(dest="verb", required=True)

    def verb(name: str, text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text)
        p.add_argument("--repo", default=".")
        return p

    run = verb("run", "run the loop until it is stopped")
    run.add_argument("--workflow")
    run.add_argument("--label")
    run.add_argument("--base")
    run.add_argument("--max-parallel", type=int)
    run.add_argument("--budget-usd", type=float)
    run.add_argument("--once", action="store_true", help="end when nothing is held and nothing is ready")
    run.add_argument("--no-ui", action="store_true", help="do not start the UI server beside the loop")
    run.add_argument("--ui-port", type=int, default=8765)
    verb("status", "what the loop holds and why each ticket waits")
    stop = verb("stop", "stop the loop; its runs resume at the next start")
    stop.add_argument("--drain", action="store_true", help="let the running runs finish first and start nothing new")
    verb("retry", "start a parked ticket again as a new run").add_argument("ticket")
    verb("reset", "let a tripped loop take new tickets again")
    add = verb("add", "add a ticket to the local ticket file")
    add.add_argument("title")
    add.add_argument("--body", default="")
    add.add_argument("--acceptance", default="")
    add.add_argument("--label", default="factory")
    return parser


_DIRECT = Path(__file__).resolve().parents[3] / "workflows" / "direct.yaml"  # beside the factory's own source


def _run(repo: Path, args: argparse.Namespace) -> object:
    config = load(
        repo, workflow=args.workflow, label=args.label, base=args.base, max_parallel=args.max_parallel, budget_usd=args.budget_usd
    )
    if not config.workflow:  # nothing named: the factory's own direct workflow, the default the comparison kept
        if not _DIRECT.is_file():
            message = f"no workflow: pass --workflow or set workflow in .yose/loop.toml ({_DIRECT} is not there)"
            raise SystemExit(message)
        config = replace(config, workflow=str(_DIRECT))
    ui = None
    try:
        loop = build(repo, config)
        if not args.no_ui and not args.once:  # the UI server lives and ends with the loop: one command starts the factory
            ui = subprocess.Popen((sys.executable, "-I", "-m", "yosefactory.serve", str(repo), "--port", str(args.ui_port)))
        return {"ended": loop.run(once=args.once)}
    except AlreadyRunningError:
        sys.stderr.write(f"a loop already runs in {repo}\n")
        raise SystemExit(75) from None
    finally:
        if ui is not None:
            ui.terminate()
            ui.wait()


def _stop(repo: Path, args: argparse.Namespace) -> object:
    mode = "drain" if args.drain else "now"
    request_stop(repo, mode)
    return {"asked": mode}


def _reset(repo: Path, _args: argparse.Namespace) -> object:
    store = Store(repo / ".yose" / "loop" / "loop.sqlite")
    store.set_meta("streak", "0")
    store.set_meta("tripped", "")
    store.close()
    return {"tripped": ""}


def _add(repo: Path, args: argparse.Namespace) -> object:
    tracker = LocalTracker(repo / ".yose" / "tickets.json")
    return {"added": tracker.add(args.title, args.body, acceptance=args.acceptance, labels=(args.label,))}


_VERBS: dict[str, Callable[[Path, argparse.Namespace], object]] = {
    "run": _run,
    "status": lambda repo, _: status(repo),
    "stop": _stop,
    "retry": lambda repo, args: {"retry": _retry(repo, args.ticket)},
    "reset": _reset,
    "add": _add,
}


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    out = _VERBS[args.verb](Path(args.repo).resolve(), args)
    sys.stdout.write(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
