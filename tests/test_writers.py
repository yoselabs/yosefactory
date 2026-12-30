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
        return subprocess.CompletedProcess(argv, 0, MAC_SYSCTL if argv[0].endswith("sysctl") else MAC_PS, "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(writers, "_BOOT_ID", tmp_path / "no-proc")  # macOS has no /proc
    monkeypatch.setattr(writers, "_boot_known", [])
    try:
        assert writers._boot() == "1797000000"
        assert writers._born(4242) == "1796547794"  # Sun Dec 6 09:03:14 2026 UTC
        slot = tmp_path / "slot-1"
        slot.mkdir()
        writers.note(slot, 4242)
        assert (tmp_path / "slot-1.writers").read_text(encoding="utf-8") == "4242 1797000000 1796547794\n"
        assert writers._read(slot) == [(4242, "1796547794")]  # read back by the same rules: the row is kept
    finally:
        writers._mine.discard(4242)
    assert asked
    assert next(argv[0] for argv, _ in asked if argv[0].endswith("sysctl")) == "/usr/sbin/sysctl"  # by its path, not through PATH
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


def _no_boot_lookup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """This process cannot tell which boot it is: no /proc, and no sysctl answers (a PATH without /usr/sbin did this on macOS)."""
    monkeypatch.setattr(writers, "_BOOT_ID", tmp_path / "no-proc")
    monkeypatch.setattr(writers, "_SYSCTL", (str(tmp_path / "no-sysctl"),))
    monkeypatch.setattr(writers, "_boot_known", [])


def test_a_reader_that_cannot_tell_the_boot_still_sees_a_live_process_and_asks_again_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeper: subprocess.Popen[bytes]
) -> None:
    """The row was noted by a runner that knew the boot. A reader whose lookup fails must not drop it, and must not stay blind."""
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        subprocess.run((sys.executable, "-c", NOTE, str(slot), str(sleeper.pid)), check=True)
        noted = (tmp_path / "slot-1.writers").read_text(encoding="utf-8").split()[1]
        assert noted not in {"?", "-"}  # the runner knew
        with monkeypatch.context() as blind:
            _no_boot_lookup(blind, tmp_path)
            assert writers._boot() == "?"
            assert writers.alive(slot) == (sleeper.pid,)  # not known is "may be alive": the slot stays taken
        monkeypatch.setattr(writers, "_boot_known", [])
        assert writers._boot() == noted  # the failed lookup was not remembered
        assert writers.alive(slot) == (sleeper.pid,)
    finally:
        _end(sleeper)
    assert writers.alive(slot) == ()


def test_a_row_noted_without_a_known_boot_is_kept_and_one_of_another_boot_is_dropped(
    tmp_path: Path, sleeper: subprocess.Popen[bytes]
) -> None:
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        born = writers._born(sleeper.pid)
        for unknown in ("?", "-"):
            (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} {unknown} {born}\n", encoding="utf-8")
            assert writers.alive(slot) == (sleeper.pid,)
        (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} another-boot {born}\n", encoding="utf-8")
        assert writers.alive(slot) == ()  # a known other boot: the number belongs to some other process now
    finally:
        _end(sleeper)
