Runs need prepared checkouts they can reuse, and two runs must never work in the same one. Add a slot pool, module `yosefactory.slots`. A slot is a git worktree of the repository under `<repo>/.yose/slots/` named `slot-1`, `slot-2`, ...; `.yose/` is ignored locally (not through a committed `.gitignore`). Build it on the shelf packages `any-lease` (kernel-lock leases) and `git-porcelain` (git operations); both are installed, read them under `.venv/lib/python3.12/site-packages/`. `Pool.ensure(count, base)` creates the missing slots at `base` and returns all `count` names. `Pool.status()` lists every slot, sorted by name, as `leased` (a live holder has it), `blocked` (not leased, but it has leftovers: modified tracked files or untracked files that are not ignored; `files` lists them) or `free`. `Pool.acquire(base, label=...)` leases the first free clean slot, hard-resets it to `base` and returns the lease; a blocked slot is skipped and never cleaned, because it may hold work worth keeping, and it reads free again by itself once someone cleaned it. When no slot can be leased it raises `NoFreeSlotError` whose `blocked` lists the blocked slots, each with a `prompt` text for a person that contains the slot's path and names the leftover files. A lease is released by `release()` or by leaving its `with` block, and a holder process that dies without releasing frees its slot too; two leases held at the same time, also inside one process, never share a slot.

## Interface

New module `yosefactory.slots` (file `src/yosefactory/slots.py`):

- `class Pool`: `Pool(repo: Path, ambient: Mapping[str, str], *, root: Path | None = None)`; `ambient` is the environment git is started with; `root` overrides where slots live (default `<repo>/.yose/slots`).
  - `ensure(self, count: int, base: str) -> tuple[str, ...]`
  - `status(self) -> tuple[SlotStatus, ...]`
  - `acquire(self, base: str, *, label: str) -> Lease`
- `class SlotStatus` with attributes `name: str`, `path: Path`, `state: str` (`"free"`, `"leased"` or `"blocked"`), `files: tuple[str, ...]`
- `class Lease` with attributes `name: str`, `path: Path`, method `release()`, usable as a context manager
- `class Blocked` with attributes `name`, `path`, `files` and property `prompt: str`
- `class NoFreeSlotError(Exception)` with attribute `blocked: tuple[Blocked, ...]`

## Environment

The virtual environment in `.venv` is already complete: it has every package this ticket needs, including shelf's `any-lease` and `git-porcelain`. Run tests with `.venv/bin/python -m pytest`. Do not run `uv sync` or `uv run` and do not recreate `.venv`: that would remove packages. Editing `pyproject.toml` or `uv.lock` is not required.
