A slot has to be set up with the repository's own command before a run works in it, and the repository should say how many slots it wants. Add the module `yosefactory.bootstrap`. `prepare(lease, *, run=..., inputs=("uv.lock", "justfile")) -> bool` runs the command `BOOTSTRAP = ("just", "bootstrap")` in the leased slot's directory and returns True; `run` is a callable `(argv: tuple[str, ...], cwd: Path) -> (exit_code, output)` that defaults to a real subprocess. When bootstrap already succeeded in that slot and the content of the `inputs` files in the slot is unchanged since then, `prepare` runs nothing and returns False; a change to any of them makes it run again. A non-zero exit raises `BootstrapError`, whose `output` attribute holds what the command printed, and records nothing, so the next call runs the command again. `wanted_slots(repo, *, run=...) -> int` runs `just --evaluate yose_slots` in `repo` and returns the printed number when the command exits 0 and prints a positive integer, otherwise 1.

## Interface

New module `yosefactory.bootstrap` (file `src/yosefactory/bootstrap.py`):

- `BOOTSTRAP: tuple[str, ...] = ("just", "bootstrap")`
- `class BootstrapError(Exception)` with an `output: str` attribute
- `def prepare(lease, *, run=<real subprocess>, inputs: tuple[str, ...] = ("uv.lock", "justfile")) -> bool`, where `lease` is a `yosefactory.slots.Lease`
- `def wanted_slots(repo: Path, *, run=<real subprocess>) -> int`
- `run` is called as `run(argv: tuple[str, ...], cwd: Path)` and returns `(exit_code: int, output: str)`
