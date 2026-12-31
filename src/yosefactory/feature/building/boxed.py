from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_slot import Check

from yosefactory import repo_box
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

__all__ = ["BoxedChecks", "BoxedPreparer", "Run", "boxed_run", "refused"]

type Run = Callable[[tuple[str, ...], Path], tuple[int, str]]

_REFUSED = 126
_TAIL = 3000


def refused(code: int | None) -> bool:
    return code is None or code == _REFUSED


def boxed_run(role: str, timeout_s: float, ambient: Mapping[str, str] | None = None, tracker: Path | None = None) -> Run:
    def run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
        env = env_for(role, os.environ if ambient is None else ambient)
        code, output = repo_box.run(argv, cwd, repo_box.LaunchOptions(env=env, timeout=timeout_s, tracker=tracker))
        return (_REFUSED if code is None else code), output

    return run


@dataclass(frozen=True, slots=True)
class BoxedChecks:
    run: Run

    def __call__(self, argv: Sequence[str]) -> Callable[[Path], tuple[bool, str]]:
        command = tuple(argv)

        def check(tree: Path) -> tuple[bool, str]:
            code, output = self.run(command, tree)
            if refused(code):
                return False, f"not run: no box for repository commands ({output[-_TAIL:]})"
            return code == 0, output[-_TAIL:]

        return check


@dataclass(frozen=True, slots=True, kw_only=True)
class BoxedPreparer:
    run: Run
    prepare_argv: tuple[str, ...] = ()
    ready_argv: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    probe: bool = True

    def _group(self, argv: tuple[str, ...], path: Path) -> Check:
        if not argv:
            return Check(ok=True)
        code, output = self.run(argv, path)
        if refused(code):
            return Check(ok=False, kind="environment", output=output[-_TAIL:])
        return Check(ok=code == 0, output=output[-_TAIL:])

    def prepare(self, path: Path) -> Check:
        return self._group(self.prepare_argv, path)

    def ready(self, path: Path) -> Check:
        return self._group(self.ready_argv, path)
