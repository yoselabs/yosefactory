An experiment compares workflows on the same task, so a task must be startable again from an identical place. Add re-runnable cases, module `yosefactory.case`. `capture(repo, ref, task, root=...)` freezes three things: `ref` resolved to a full commit id, the task text, and a digest of the content, at that commit, of the files the slot bootstrap reads (the same input files and the same digest that the existing `yosefactory.bootstrap` uses for its ready marker; a file missing at the commit counts as empty). The case id is derived from those three only, so capturing the same commit and task again gives an equal case, and another task text gives another id. The case is written under `<root>/<id>/` and `load(id, root=...)` reads it back equal. A case captured from a branch name stays on the commit the branch pointed to then. `restore(pool, case, label=..., root=..., run=...)` leases a slot from the pool at the case's commit, checks that the slot's HEAD is that commit and that the digest of the bootstrap input files in the slot equals the frozen one, prepares the slot with the existing bootstrap `prepare` (passing `run` through when given, so bootstrap runs only when the slot is not already prepared for these inputs), and records a numbered trial under `<root>/<id>/`: the first restore of a case is trial 1, the next 2, and so on. It returns the lease and the trial. When the slot does not match the case it raises `DriftError` and the lease is released, as on any other error, so the slot can be leased again.

## Interface

New module `yosefactory.case` (file `src/yosefactory/case.py`):

- `class Case`: frozen dataclass, fields in this order `id: str`, `base: str` (full commit id), `task: str`, `env: str` (digest of the bootstrap inputs), `inputs: tuple[str, ...]`
- `class Trial`: frozen dataclass with at least `number: int`, `slot: str` (slot name) and `bootstrapped: bool` (whether bootstrap had to run)
- `class DriftError(Exception)`
- `def capture(repo: Path, ref: str, task: str, *, root: Path | None = None, inputs: tuple[str, ...] = <bootstrap's inputs>) -> Case` (`root` defaults to `<repo>/.yose/cases`)
- `def load(case_id: str, *, root: Path) -> Case`
- `def restore(pool: yosefactory.slots.Pool, case: Case, *, label: str, root: Path, run=None) -> tuple[yosefactory.slots.Lease, Trial]`; `run` is the same callable `yosefactory.bootstrap.prepare` takes: `(argv: tuple[str, ...], cwd: Path) -> (exit_code, output)`

## Environment

The virtual environment in `.venv` is ready. Run tests with `.venv/bin/python -m pytest` (put `.venv/bin` first on `PATH` so that `just` is found).
