"""``python -m yosefactory.unity <verb>``: the commands a project's own recipes call. Exit 0 pass, 1 fail, 3 error.

``fail`` means the change is wrong and its author should see the output; ``error`` means the run did not hold and says
nothing about the change. Checks refuse a slot that is not ready: run ``prepare`` first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from yosefactory.unity import repo, slot
from yosefactory.unity.editor import ERROR, FAIL, Editor, Outcome, UnityError, editor_for, find_project, render

EXIT = {FAIL: 1, ERROR: 3}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m yosefactory.unity")
    parser.add_argument("--project", default=".", help="the Unity project folder (the one holding ProjectSettings)")
    parser.add_argument("--target", default="", help="-buildTarget, e.g. osxuniversal; empty leaves the project's own")
    parser.add_argument("--timeout", type=float, default=3600.0)
    parser.add_argument("--workers", type=int, default=0, help="-job-worker-count; 0 leaves Unity's default")
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("state")
    verbs.add_parser("preflight")
    verbs.add_parser("prepare").add_argument("--seed-from", default="", help="a warm Library folder to copy when the slot has none")
    verbs.add_parser("compile")
    test = verbs.add_parser("test")
    test.add_argument("--platform", default="EditMode", choices=("EditMode", "PlayMode"))
    test.add_argument("--only", default="", help="-testFilter")
    shot = verbs.add_parser("shot")
    shot.add_argument("--out", required=True)
    shot.add_argument("--scene", default="")
    return parser


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")


def _report(outcome: Outcome) -> int:
    _say(render(outcome))
    _say(json.dumps(asdict(outcome)))
    return EXIT.get(outcome.verdict, 0)


def _check(args: argparse.Namespace, editor: Editor, where: Path) -> int:
    now = slot.state(editor.project, where, editor.target)
    if now != "ready":
        _say(f"unity {args.verb}: error (not-ready): the slot is {now}; run `python -m yosefactory.unity prepare` first")
        return EXIT[ERROR]
    if args.verb == "compile":
        return _report(slot.guarded(editor.project, where, "compile", lambda: editor.compile(args.timeout)))
    if args.verb == "test":
        return _report(slot.guarded(editor.project, where, "test", lambda: editor.tests(args.platform, args.timeout, only=args.only)))
    out = Path(args.out).resolve()
    return _report(slot.guarded(editor.project, where, "shot", lambda: editor.shot(out, args.timeout, scene=args.scene)))


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        project = find_project(Path(args.project))
        where = slot.state_dir(project)
        if args.verb == "preflight":
            problems = repo.preflight(project)
            _say("\n".join(problems) if problems else "unity preflight: pass")
            return 1 if problems else 0
        if args.verb == "state":
            _say(slot.state(project, where, args.target))
            return 0
        editor = Editor(project, editor_for(project, os.environ), dict(os.environ), where, args.target, args.workers)
        if args.verb != "prepare":
            return _check(args, editor, where)
        done = slot.prepare(editor, where, args.timeout, seed_from=Path(args.seed_from).resolve() if args.seed_from else None)
        _say(
            f"unity prepare: was {done.before}"
            + (", seeded" if done.seeded else "")
            + (f", set aside {done.set_aside}" if done.set_aside else "")
        )
        return _report(done.outcome) if done.outcome is not None else 0
    except UnityError as exc:
        _say(f"unity {args.verb}: error (refused): {exc}")
        return EXIT[ERROR]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
