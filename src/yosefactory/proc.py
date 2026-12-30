from __future__ import annotations

import os
import signal
import subprocess
from typing import TYPE_CHECKING

from yosefactory import writers
from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ["Ran", "run"]

type Ran = tuple[int | None, str]


def run(
    argv: Sequence[str], cwd: Path, *, env: Mapping[str, str] | None = None, timeout: float | None = None, slot: Path | None = None
) -> Ran:

    if argv and argv[0] == "git":
        env = for_repo(env)
    try:
        child = subprocess.Popen(tuple(argv), cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        return 127, f"{argv[0]}: cannot be started ({exc})"
    try:
        if slot is not None:
            writers.note(slot, child.pid)
        out, _ = child.communicate(timeout=timeout)
        code: int | None = child.returncode
    except subprocess.TimeoutExpired:
        _kill_group(child.pid)
        out, _ = child.communicate()
        code = None
    except BaseException:
        _kill_group(child.pid)
        child.wait()
        raise
    finally:
        if slot is not None and child.poll() is not None:
            _kill_group(child.pid)
            writers.forget(slot, child.pid)
    return code, out.decode("utf-8", errors="replace")


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
