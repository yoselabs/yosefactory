"""Run a child command to its end, or to its time limit: the one place the factory starts a process it must be able to stop."""

from __future__ import annotations

import os
import signal
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ["Ran", "run"]

type Ran = tuple[int | None, str]


def run(argv: Sequence[str], cwd: Path, *, env: Mapping[str, str] | None = None, timeout: float | None = None) -> Ran:
    """Run ``argv`` in ``cwd`` and return its exit code and everything it printed (stdout and stderr together).

    The code is ``None`` when the command ran past ``timeout``: its whole process group is killed, so nothing it started
    goes on writing, and what it printed until then is returned. A command that cannot be started is exit 127 with the
    reason as its output. Bytes that are not UTF-8 are replaced, never raised.
    """
    try:
        child = subprocess.Popen(  # noqa: S603 - the workflow's own command
            tuple(argv), cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
        )
    except OSError as exc:
        return 127, f"{argv[0]}: cannot be started ({exc})"
    try:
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
    return code, out.decode("utf-8", errors="replace")


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
