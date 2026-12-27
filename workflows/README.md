# Workflows

Each file is one way to take a task to a draft pull request. `prompts/` and `checks/` are read from this folder, never from the slot,
so the agent working in the slot cannot edit what instructs or judges it.

| file | for | agent steps | what "done" rests on |
|---|---|---|---|
| `direct.yaml` | the baseline: any small change | 1 | the gate |
| `bugfix.yaml` | a bug a test can show | 2 | a test red on the unfixed code, the same test green on the fix, the gate |
| `first-ogy-run.yaml` | the first scripted run (no model) | 0 | the gate |

Run one: `yose run --workflow workflows/bugfix.yaml --repo <path> --task "<text>" --run-id <id>`.

## Rules the files follow

- An agent's word never ends a run. Every agent step is followed by a check that sends it back with the reason, at most twice.
- Checks print their reason last: a retry is handed the end of the output.
- Checks strip timings from test output, so the runner's "same failure twice" stop sees the same text.
- The worker never commits or pushes. A check commits what it verified; `publish` pushes only that commit and opens one draft PR.
- `tests/`, `justfile`, `.config/`, `.github/` (and `pyproject.toml` in `bugfix`) are frozen where the workflow says so.
- Receipts (base, red and verified commits, a ledger of check results) are in the slot's git dir under `yose/`, outside the tree.
- `findings` always runs last, costs no tokens and files nothing: it prints typed rows from the ledger.

## Limits today

- The checks call `uv run pytest`: Python repositories with tests under `tests/`.
- A failed run leaves its branch in the slot and opens no pull request.
- The receipts are tamper-evident, not tamper-proof: the worker runs with the same rights as the checks.

`prompts/reproduce.md` and `prompts/fix.md` adapt rules from the `diagnosing-bugs` and `tdd` skills of
[mattpocock/skills](https://github.com/mattpocock/skills) (MIT, © 2026 Matt Pocock) for a run with nobody to ask.
