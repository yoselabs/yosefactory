# Let callers name the traced run's workspace root for trace paths

## Outcome and proof
Same stream renders the same lines from any cwd; only /data/workspace is the default root. Proven by new tests that chdir and by the gate.

## What and why
- executor/trace.py: `Tracer(workspace_root=None)`; `_relativize` uses it, default `/data/workspace`; no more `repo_root()` lookup.
- executor/stream.py: `StreamReader(..., workspace_root=None)` passed to its Tracer.
- board/trace_comment.py: `render(..., workspace_root=None)` threads to the StreamReader.
- executor/claude.py: live run passes its own `workspace`.

## Proof
- pytest tests/executor tests/board: 110 passed
- ruff check on touched files: All checks passed!
- ty check src/: All checks passed!

## Not verified
Windows-style or trailing-slash roots beyond a single trailing "/".

## Noticed, not changed
`ruff format` in this checkout would reformat unrelated files; left alone.
