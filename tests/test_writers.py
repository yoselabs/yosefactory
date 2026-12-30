from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from typing import TYPE_CHECKING

import pytest

from yosefactory import writers

if TYPE_CHECKING:
    from pathlib import Path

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


def _identity(slot: Path, pid: int) -> tuple[str, str]:
    writers.note(slot, pid)
    line = (slot.parent / f"{slot.name}.writers").read_text(encoding="utf-8").splitlines()[-1]
    _, boot, born = line.split(" ", 2)
    writers.forget(slot, pid)
    return boot, born


def _reread(slot: Path) -> list[tuple[int, str]]:
    writers.forget(slot, 0)
    lines = (slot.parent / f"{slot.name}.writers").read_text(encoding="utf-8").splitlines()
    return [(int(pid), born) for pid, _boot, born in (line.split(" ", 2) for line in lines)]


def test_the_macos_answers_are_read_and_both_are_asked_in_fixed_terms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def run(argv: tuple[str, ...], *, env: dict[str, str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        asked.append((argv, env))
        return subprocess.CompletedProcess(argv, 0, MAC_SYSCTL if argv[0].endswith("sysctl") else MAC_PS, "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(writers, "_BOOT_ID", tmp_path / "no-proc")
    monkeypatch.setattr(writers, "_boot_known", [])
    try:
        boot, born = _identity(tmp_path / "probe", 4242)
        assert boot == "1797000000"
        assert born == "1796547794", "Sun Dec 6 09:03:14 2026 UTC"
        slot = tmp_path / "slot-1"
        slot.mkdir()
        writers.note(slot, 4242)
        assert (tmp_path / "slot-1.writers").read_text(encoding="utf-8") == "4242 1797000000 1796547794\n"
        assert _reread(slot) == [(4242, "1796547794")], "read back by the same rules: the row is kept"
    finally:
        writers.forget(tmp_path / "slot-1", 4242)
    assert asked
    assert next(argv[0] for argv, _ in asked if argv[0].endswith("sysctl")) == "/usr/sbin/sysctl", "by its path, not through PATH"
    assert all((env["LC_ALL"], env["TZ"]) == ("C", "UTC") for _, env in asked)


def test_a_row_from_before_start_times_were_fixed_keeps_its_slot_busy_while_the_group_lives(
    tmp_path: Path, sleeper: subprocess.Popen[bytes]
) -> None:
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        boot, _ = _identity(tmp_path / "probe", sleeper.pid)
        (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} {boot} So 27 Dez 16:03:14 2026\n", encoding="utf-8")
        assert writers.alive(slot) == (sleeper.pid,)
    finally:
        _end(sleeper)
    assert writers.alive(slot) == ()


def _no_boot_lookup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(writers, "_BOOT_ID", tmp_path / "no-proc")
    monkeypatch.setattr(writers, "_SYSCTL", (str(tmp_path / "no-sysctl"),))
    monkeypatch.setattr(writers, "_boot_known", [])


def test_a_reader_that_cannot_tell_the_boot_still_sees_a_live_process_and_asks_again_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeper: subprocess.Popen[bytes]
) -> None:
    slot = tmp_path / "slot-1"
    slot.mkdir()
    try:
        subprocess.run((sys.executable, "-c", NOTE, str(slot), str(sleeper.pid)), check=True)
        noted = (tmp_path / "slot-1.writers").read_text(encoding="utf-8").split()[1]
        assert noted not in {"?", "-"}, "the runner knew"
        with monkeypatch.context() as blind:
            _no_boot_lookup(blind, tmp_path)
            assert _identity(tmp_path / "probe", sleeper.pid)[0] == "?"
            assert writers.alive(slot) == (sleeper.pid,), 'not known is "may be alive": the slot stays taken'
        monkeypatch.setattr(writers, "_boot_known", [])
        assert _identity(tmp_path / "probe", sleeper.pid)[0] == noted, "the failed lookup was not remembered"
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
        _, born = _identity(tmp_path / "probe", sleeper.pid)
        for unknown in ("?", "-"):
            (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} {unknown} {born}\n", encoding="utf-8")
            assert writers.alive(slot) == (sleeper.pid,)
        (tmp_path / "slot-1.writers").write_text(f"{sleeper.pid} another-boot {born}\n", encoding="utf-8")
        assert writers.alive(slot) == (), "a known other boot: the number belongs to some other process now"
    finally:
        _end(sleeper)


def test_groups_noted_at_the_same_time_are_all_remembered(tmp_path: Path) -> None:
    """A lost update would hide a live child, and the slot would be leased again under it."""
    slot = tmp_path / "slot-1"
    slot.mkdir()
    children = [subprocess.Popen(("sleep", "30"), start_new_session=True) for _ in range(8)]
    try:
        threads = [threading.Thread(target=writers.note, args=(slot, child.pid)) for child in children]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert set(writers.alive(slot)) == {child.pid for child in children}
    finally:
        for child in children:
            _end(child)


def test_a_group_is_recorded_before_ps_is_asked_about_it(
    tmp_path: Path, sleeper: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runner killed while ps is slow must still have left the child on record."""
    slot = tmp_path / "slot-1"
    slot.mkdir()
    seen: list[tuple[int, ...]] = []

    def slow_born(pid: int) -> str:
        seen.append(tuple(pgid for pgid, _ in writers._read(slot)))  # noqa: SLF001
        return ""

    monkeypatch.setattr(writers, "_born", slow_born)
    try:
        writers.note(slot, sleeper.pid)
        assert seen == [(sleeper.pid,)]
        assert writers.alive(slot) == (sleeper.pid,)
    finally:
        _end(sleeper)
