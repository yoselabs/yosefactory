"""A slot's noted processes are found again by a reader whose environment differs from the one that noted them."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from yosefactory import writers

if TYPE_CHECKING:
    from pathlib import Path

# What macOS prints, recorded: `ps -o lstart=` pads the day of the month, `sysctl -n kern.boottime` is a struct and a date.
MAC_PS = "Sun Dec  6 09:03:14 2026\n"
MAC_SYSCTL = "{ sec = 1797000000, usec = 492811 } Thu Dec  3 21:20:00 2026\n"
NOTE = "import sys, pathlib\nfrom yosefactory import writers\nwriters.note(pathlib.Path(sys.argv[1]), int(sys.argv[2]))\n"


@pytest.fixture
def sleeper() -> subprocess.Popen[bytes]:
    return subprocess.Popen(("sleep", "30"), start_new_session=True)


def _end(child: subprocess.Popen[bytes]) -> None:
    os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def test_a_row_noted_in_another_time_zone_and_language_is_still_the_same_process(tmp_path: Path, sleeper: subprocess.Popen[bytes]) -> None:
    """The runner notes a child with its own environment; the loop, a later run or a test reads it with another."""
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        there = {**os.environ, "TZ": "Asia/Tokyo", "LC_ALL": "C", "LANG": "C"}
        subprocess.run((sys.executable, "-c", NOTE, str(slot), str(sleeper.pid)), check=True, env=there)
        os.environ["TZ"] = "America/New_York"
        try:
            assert writers.alive(slot) == (sleeper.pid,)
        finally:
            del os.environ["TZ"]
    finally:
        _end(sleeper)
    assert writers.alive(slot) == ()


def test_the_macos_answers_are_read_and_both_are_asked_in_fixed_terms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def run(argv: tuple[str, ...], *, env: dict[str, str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        asked.append((argv, env))
        return subprocess.CompletedProcess(argv, 0, MAC_SYSCTL if argv[0] == "sysctl" else MAC_PS, "")

    real_read = type(tmp_path).read_text

    def no_proc(self: Path, *args: object, **kwargs: object) -> str:
        if str(self).startswith("/proc/"):
            raise FileNotFoundError(self)  # macOS has no /proc
        return real_read(self, *args, **kwargs)  # pyrefly: ignore[bad-argument-type]

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(type(tmp_path), "read_text", no_proc)
    writers._boot.cache_clear()
    try:
        assert writers._boot() == "1797000000"
        assert writers._born(4242) == "1796547794"  # Sun Dec 6 09:03:14 2026 UTC
        slot = tmp_path / "slot-1"
        slot.mkdir()
        writers.note(slot, 4242)
        assert (tmp_path / "slot-1.writers").read_text(encoding="utf-8") == "4242 1797000000 1796547794\n"
        assert writers._read(slot) == [(4242, "1796547794")]  # read back by the same rules: the row is kept
    finally:
        writers._boot.cache_clear()
        writers._mine.discard(4242)
    assert asked
    assert all((env["LC_ALL"], env["TZ"]) == ("C", "UTC") for _, env in asked)


def test_a_row_from_before_start_times_were_fixed_keeps_its_slot_busy_while_the_group_lives(
    tmp_path: Path, sleeper: subprocess.Popen[bytes]
) -> None:
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} {writers._boot()} So 27 Dez 16:03:14 2026\n", encoding="utf-8")
        assert writers.alive(slot) == (sleeper.pid,)
    finally:
        _end(sleeper)
    assert writers.alive(slot) == ()
