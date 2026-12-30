from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from threading import Barrier

import pytest

from yosefactory.app import Verbs
from yosefactory.case import Case, load, next_number, run_id, save_result
from yosefactory.mlflow_export import collect
from yosefactory.serve.views import cases

RESERVED: ContextVar[list[int] | None] = ContextVar("reserved_trial", default=None)


@pytest.fixture
def frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Case]:
    touch = Path.touch

    def reserve(path: Path, mode: int = 0o666, *, exist_ok: bool = True) -> None:
        touch(path, mode=mode, exist_ok=exist_ok)
        if path.suffix == ".reserve":
            numbers = RESERVED.get()
            if numbers is not None:
                numbers.append(int(path.stem))

    monkeypatch.setattr(Path, "touch", reserve)
    root = tmp_path / ".yose" / "cases"
    case = Case("abc123", "b" * 40, "fix the bug", "e", ())
    folder = root / case.id
    folder.mkdir(parents=True)
    (folder / "case.json").write_text(json.dumps(asdict(case)), encoding="utf-8")
    return root, case


def _start_trial(repo: str, case: str, trial: int) -> tuple[Path, Case, int]:
    reserved: list[int] = []
    token = RESERVED.set(reserved)
    try:
        result = asyncio.run(Verbs().case_run(case, str(Path(repo) / "missing-workflow.yaml"), repo, trial=trial))
        assert (result["state"], result["kind"]) == ("refused", "FileNotFoundError"), result
        assert reserved, "even a failed app start must reserve its trial"
        number = reserved[-1]
        root = Path(repo) / ".yose" / "cases"
        return root, load(case, root=root), number
    finally:
        RESERVED.reset(token)


def test_gaps_in_records_do_not_reuse_a_trial(frozen: tuple[Path, Case]) -> None:
    root, case = frozen
    trials = root / case.id / "trials"
    trials.mkdir()
    for number in (1, 3):
        (trials / f"{number:03d}.json").write_text("{}", encoding="utf-8")
    assert next_number(root, case) == 4


def test_simultaneous_app_starts_reserve_distinct_trials(
    tmp_path: Path, frozen: tuple[Path, Case], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, case = frozen
    start = Barrier(2)
    collision = Barrier(2)
    touch = Path.touch

    def simultaneous_touch(path: Path, mode: int = 0o666, *, exist_ok: bool = True) -> None:
        if path.name == "001.reserve" and not exist_ok:
            collision.wait(timeout=5)
        touch(path, mode=mode, exist_ok=exist_ok)

    def open_trial() -> tuple[int, str]:
        start.wait(timeout=5)
        _, opened, number = _start_trial(str(tmp_path), case.id, 0)
        return number, run_id(opened, number)

    monkeypatch.setattr(Path, "touch", simultaneous_touch)
    with ThreadPoolExecutor(max_workers=2) as workers:
        trials = sorted(f.result() for f in [workers.submit(open_trial), workers.submit(open_trial)])
    assert trials == [(1, "case-abc123-t001"), (2, "case-abc123-t002")]


def test_fresh_case_reserves_sequential_numbers_and_run_ids(tmp_path: Path, frozen: tuple[Path, Case]) -> None:
    _, case = frozen
    opened = [_start_trial(str(tmp_path), case.id, 0) for _ in range(3)]
    assert [(number, run_id(case, number)) for _, case, number in opened] == [
        (1, "case-abc123-t001"),
        (2, "case-abc123-t002"),
        (3, "case-abc123-t003"),
    ]


def test_explicit_trial_can_be_reopened_and_advances_new_trials(tmp_path: Path, frozen: tuple[Path, Case]) -> None:
    _, case = frozen
    assert _start_trial(str(tmp_path), case.id, 7)[2] == 7
    assert _start_trial(str(tmp_path), case.id, 7)[2] == 7
    assert _start_trial(str(tmp_path), case.id, 0)[2] == 8


def test_a_deleted_record_and_its_results_do_not_release_the_number(frozen: tuple[Path, Case]) -> None:
    root, case = frozen
    number = next_number(root, case)
    trials = root / case.id / "trials"
    trials.mkdir(exist_ok=True)
    record = trials / f"{number:03d}.json"
    record.write_text("{}", encoding="utf-8")
    result = save_result(root, case, number, {"run_id": run_id(case, number), "trial": number, "state": "done"})
    record.unlink()
    result.unlink()
    assert next_number(root, case) == 2


def test_readers_ignore_reservations_without_records_and_keep_results(tmp_path: Path, frozen: tuple[Path, Case]) -> None:
    root, case = frozen
    number = next_number(root, case)
    assert cases(root, {}, {}) == []
    assert collect(tmp_path) == []
    result = save_result(root, case, number, {"run_id": run_id(case, number), "trial": number, "state": "done"})
    assert json.loads(result.read_text(encoding="utf-8"))["trial"] == 1
    (row,) = collect(tmp_path)
    assert (row.trial, row.run_id) == (1, "case-abc123-t001")
    assert cases(root, {}, {}) == []


def test_result_without_a_legacy_record_still_consumes_its_number(frozen: tuple[Path, Case]) -> None:
    root, case = frozen
    trials = root / case.id / "trials"
    trials.mkdir()
    (trials / "003.result.json").write_text("{}", encoding="utf-8")
    assert next_number(root, case) == 4


def test_numbers_beyond_three_digits_are_not_reused_or_lost_by_readers(tmp_path: Path, frozen: tuple[Path, Case]) -> None:
    root, case = frozen
    trials = root / case.id / "trials"
    trials.mkdir()
    (trials / "999.json").write_text("{}", encoding="utf-8")
    number = next_number(root, case)
    assert number == 1000
    (trials / f"{number}.json").write_text("{}", encoding="utf-8")
    save_result(root, case, number, {"run_id": run_id(case, number), "trial": number, "state": "done"})
    assert next_number(root, case) == 1001
    (view,) = cases(root, {}, {})
    raw = view["trials"]
    assert isinstance(raw, list)
    listed: list[dict[str, object]] = raw
    assert [row["n"] for row in listed] == [999, 1000]
    (row,) = collect(tmp_path)
    assert row.trial == 1000
