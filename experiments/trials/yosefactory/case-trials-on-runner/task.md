A frozen case (`yosefactory.case`) can be restored into its own isolated checkout, but a workflow cannot be run on it: the runner (`yosefactory.runner.run_plan`) only works with the shared slot `Pool`, trials are numbered inside `restore` with no way to know the number beforehand, and nothing stores what a trial's run returned. Make cases runnable. `run_plan` must accept, as its `pool`, anything with the pool's `acquire(base, label=...)` and `reacquire(name, label=...)`. Add `CasePool`, which serves one trial of one case that way: `acquire` restores the case (the trial record gets the trial's number) and returns the lease, and refuses with `ValueError` a `base` that is not the case's own commit; `reacquire` takes the named checkout of that case back as a dead run left it, raising `NoFreeSlotError` when it does not exist or is held. `next_number(root, case)` is the number the next trial takes (trial records only, 1 for a new case); `run_id(case, number)` is the trial's own run id, different for every trial, so that a second trial sharing a journal with the first never reads the first one's entries and really runs again; `save_result(root, case, number, result)` writes the run's result as JSON next to the trial record and returns the path. After two trials of one case the folder `<root>/<case id>/trials/` holds exactly `001.json`, `001.result.json`, `002.json`, `002.result.json`, both runs started from the case's commit with the case's task text, and each had its own run id. Also add the verbs `yose case capture` (repo, task, ref, default `origin/main`; returns the case) and `yose case run` (case id, workflow, repo, optional trial number to resume a dead trial, optional budget) that runs one trial this way, without fetching or touching the shared slots, and saves its result.

## Interface

In `yosefactory.case`:

- `class CasePool`: `CasePool(repo: Path, case: Case, *, root: Path, number: int, run=None)` (`run` is the bootstrap `run` callable passed on to `restore`), methods `acquire(self, base: str, *, label: str) -> Lease` and `reacquire(self, name: str, *, label: str) -> Lease`
- `def next_number(root: Path, case: Case) -> int`
- `def run_id(case: Case, number: int) -> str`
- `def save_result(root: Path, case: Case, number: int, result: dict[str, object]) -> Path` (file `<root>/<case.id>/trials/<NNN>.result.json`, the trial record is `<NNN>.json`, NNN zero-padded to three digits)
- `restore(...)` gains the keyword `number: int | None = None` (the trial number to record; default: the next one)
- `run_plan(plan, *, task, run_id, pool, base, journal, guard, executors, ...)` keeps its signature; `pool` may be a `CasePool`.

## Environment

The virtual environment in `.venv` is ready. Run tests with `.venv/bin/python -m pytest` (put `.venv/bin` first on `PATH` so that `just` is found).
