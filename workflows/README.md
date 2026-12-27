# Workflows

Each file is one way to take a task to a draft pull request. `prompts/` and `checks/` are read from this folder, never from the slot,
so the agent working in the slot cannot edit what instructs or judges it.

| file | for | agent steps | what "done" rests on |
|---|---|---|---|
| `direct.yaml` | the baseline: any small change | 1 | the gate |
| `bugfix.yaml` | a bug a test can show | 2 | a test red on the unfixed code, the same test green on the fix, the gate |
| `small-feature.yaml` | a feature with acceptance criteria (`AC-1: ...` lines in the task) | 2 | each criterion mapped to a test that fails on the base and passes now, the gate; a fresh reviewer's findings are printed, advisory |
| `refactor.yaml` | a change of structure with no change of behaviour | 1 | the tests that passed before still pass unedited, the public API dump is unchanged, the gate |
| `investigation.yaml` | a question, not a change | 1 | a report under `docs/investigations/` whose every claim cites a file and line that exists; no code changed, no gate |
| `shape.yaml` | the owner's raw message, to tickets | 1 | the shape gate on `docs/intake/<run>/record.json` against his stored words; needs the `yosefactory.shape` package (draft PR 52) |
| `first-ogy-run.yaml` | the first scripted run (no model) | 0 | the gate |

Run one: `yose run --workflow workflows/bugfix.yaml --repo <path> --task "<text>" --run-id <id>`.

## Rules the files follow

- An agent's word never ends a run. Every agent step is followed by a check that sends it back with the reason, at most twice.
- Checks print their reason last: a retry is handed the end of the output.
- Checks strip timings from test output, so the runner's "same failure twice" stop sees the same text.
- The worker never commits or pushes. A check commits what it verified; `publish` pushes only that commit and opens one draft PR.
- `tests/`, `justfile`, `.config/`, `.github/` (and `pyproject.toml` in `bugfix`) are frozen where the workflow says so.
- Receipts (base, red and verified commits, a ledger of check results) are in the slot's git dir under `yose/`, outside the tree.
- A retry is a fresh session: `implement.md` says how to pick up work an earlier attempt left.
- `findings` always runs last, costs no tokens and files nothing: it prints typed rows from the ledger.

## Limits today

- The checks call `uv run pytest`: Python repositories with tests under `tests/`.
- A failed run leaves its branch in the slot and opens no pull request.
- `refactor` rejects a moved public function and cannot see a behaviour change no test covers.
- `investigation` checks that cited lines exist, not that a quoted command printed what the report says.
- The reviewer in `small-feature` never sends work back. It is retried once if it leaves no usable file, then recorded as unavailable.
- The base commit is a receipt the worker could rewrite; it should come from the runner. The proof runs in the slot, not a clean export.
- The receipts are tamper-evident, not tamper-proof: the worker runs with the same rights as the checks.

## Tried without the runner

Every prompt was run by a stand-in agent in a clean checkout of this repository at a past commit, on tasks whose real fix is in
history, and then judged by the workflow's own check and, where one exists, by the real fix's tests. 16 runs, four prompt revisions.
What that does not show: cost, behaviour on a weaker model, or behaviour on a vague ticket in a repository the model has not seen.

`prompts/reproduce.md`, `prompts/fix.md`, `prompts/feature.md`, `prompts/review.md` and `prompts/refactor.md` adapt rules from the `diagnosing-bugs` and `tdd` skills of
[mattpocock/skills](https://github.com/mattpocock/skills) (MIT, © 2026 Matt Pocock) for a run with nobody to ask.
