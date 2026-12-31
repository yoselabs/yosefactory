from __future__ import annotations

import subprocess
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

HOLD = (
    "import sys, time\n"
    "from pathlib import Path\n"
    "from yosefactory.check_lock import one_check_at_a_time\n"
    "with one_check_at_a_time():\n"
    "    Path(sys.argv[1]).write_text('in')\n"
    "    time.sleep(float(sys.argv[2]))\n"
    "    Path(sys.argv[1]).write_text('out')\n"
)


def test_a_second_check_waits_until_the_first_has_finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YOSE_CHECK_LOCK", str(tmp_path / "check.lock"))
    first_mark, second_mark = tmp_path / "first", tmp_path / "second"
    first = subprocess.Popen([sys.executable, "-c", HOLD, str(first_mark), "3"])
    deadline = time.monotonic() + 30
    while not first_mark.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    second = subprocess.Popen([sys.executable, "-c", HOLD, str(second_mark), "0"])
    time.sleep(1)
    assert not second_mark.exists(), "a second check began while the first still held the machine"
    assert first.wait(timeout=60) == 0
    assert second.wait(timeout=60) == 0
    assert (first_mark.read_text(), second_mark.read_text()) == ("out", "out")
