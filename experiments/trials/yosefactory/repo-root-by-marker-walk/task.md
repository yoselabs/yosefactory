Two modules find repository-owned files by counting parent directories up from `__file__`: `VOCABULARY_SPEC` in `yosefactory/protocol/backlog.py` and `SPEND_LOG` in `yosefactory/runtime/spend.py`. That is right only while the package sits at today's depth under the root and breaks silently otherwise. Add `yosefactory.paths.repo_root(start: Path | None = None) -> Path`, which returns the nearest ancestor directory of `start` (by default the module's own file) that holds a `pyproject.toml` or a `.git`, and raises `RepoRootNotFound` when no ancestor has one. Use it at both call sites; in this checkout both constants must resolve to the same paths as before.

## Interface

- New module `yosefactory.paths` (file `src/yosefactory/paths.py`):
  - `class RepoRootNotFound(Exception)` (any exception subclass)
  - `def repo_root(start: Path | None = None) -> Path`
- `yosefactory.protocol.backlog.VOCABULARY_SPEC` and `yosefactory.runtime.spend.SPEND_LOG` stay module-level `Path` constants.
