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
| `auto.yaml` | a shaped ticket: its `type:` line picks the path | 1 or 2 | `type: bug` goes the bugfix way, anything else the direct way; the same checks as those |
| `first-ogy-run.yaml` | the first scripted run (no model) | 0 | the gate |

Run one: `yose run --workflow workflows/bugfix.yaml --repo <path> --task "<text>" --run-id <id>`.

## How a workflow is written

A workflow is one YAML file (shelf's `any-workflow` format) with its prompts and scripts beside it. What needs code is a script
in `checks/`, or a step coded in the factory and called by name. Nothing else is a programming language on purpose: the file
stays a list a person can read, and `yose workflow plan <file>` prints it.

- **Order and loops**: `depends_on`, and `retry: {max, goto}` on a check, which sends the run back to an earlier step with the
  failure text. `max` is 1 to 20. Two identical failures in a row stop the run as stuck.
- **Branches**: `when: <step> == <word>` or `!=`, about a step this one depends on. A step's result is the last line it printed
  that is not blank. A skipped step skips the steps that depend only on it; a step with one dependency that ran is where the
  paths join. A check that should pick a path instead of failing exits 0 and prints the word. `foreach` is not run yet.
- **Steps by name**: `exec: python` with `call: yosefactory.steps:<name>`. Today: `install` (the project's `[run] install` in
  `yose.toml`, else `just install`, `just bootstrap` or `uv sync`, whichever the checkout has), `gate` (the repository's
  gate), `task_type` (the ticket's `type:` line), `changed`, `review` and `publish`. Only registered names can be called.
- **Asking the owner**: a `kind: ask` step. The question is the last line of the step before it, with an optional
  `OPTIONS: a | b` line. The run stops as `waiting` without holding its slot's lease; the answer is the step's result, so a
  `when` can branch on it. An agent step can ask the same way by ending its reply with `ASK-OWNER:`; three prompts say when.
- **Before a run starts**: a `[just, <recipe>]` step whose recipe the repository does not have is refused, as is a `when`
  that cannot be decided.

## Versions

`yose workflow plan` and every run's result carry `workflow: <name>@<version>+<digest>`. The digest covers the workflow file,
each prompt it names and every file in the script folders its commands use, so two runs with the same id were instructed and
judged by the same bytes. Editing `checks/lib.sh` therefore changes the id of every workflow here. The number after `@` is
for people: raise it when the workflow changes on purpose. Steps coded in the factory are versioned by the factory's commit,
and the model and agent CLI are not part of the id: an experiment records those next to it. For an experiment, copy the folder
(or use two git revisions of it) and run each copy: the ids differ exactly when the content does.

## Rules the files follow

- An agent's word never ends a run. Every agent step is followed by a check that sends it back with the reason, at most twice.
- Checks print their reason last: a retry is handed the end of the output.
- Checks strip timings from test output, so the runner's "same failure twice" stop sees the same text.
- The worker never commits or pushes. A check commits what it verified; `publish` pushes only that commit and opens one draft PR.
- `tests/`, `justfile`, `.config/`, `.github/` (and `pyproject.toml` in `bugfix`) are frozen where the workflow says so.
- Receipts (base, red and verified commits, digests of held files) are printed by a check after a marker line, kept by the runner in
  its journal and handed to later checks; each commit is checked against git. The worker has no receipt file to edit.
- A retry is a fresh session: `implement.md` says how to pick up work an earlier attempt left.
- `findings` always runs last, costs no tokens and files nothing: it prints typed rows from the ledger.

## Limits today

- The checks call `uv run pytest`: Python repositories with tests under `tests/`.
- A failed run leaves its branch in the slot and opens no pull request.
- `refactor` rejects a moved public function and cannot see a behaviour change no test covers.
- `investigation` checks that cited lines exist, not that a quoted command printed what the report says.
- The reviewer in `small-feature` never sends work back. It is retried once if it leaves no usable file, then recorded as unavailable.
- The proof runs in the slot, not a clean export. The ledger behind `findings` is still a file in the slot's git dir: it informs, it decides nothing.

## Tried without the runner

Every prompt was run by a stand-in agent in a clean checkout of this repository at a past commit, on tasks whose real fix is in
history, and then judged by the workflow's own check and, where one exists, by the real fix's tests. 16 runs, four prompt revisions.
What that does not show: cost, behaviour on a weaker model, or behaviour on a vague ticket in a repository the model has not seen.

`prompts/reproduce.md`, `prompts/fix.md`, `prompts/feature.md`, `prompts/review.md` and `prompts/refactor.md` adapt rules from the `diagnosing-bugs` and `tdd` skills of
[mattpocock/skills](https://github.com/mattpocock/skills) (MIT, © 2026 Matt Pocock) for a run with nobody to ask.


Every shell node runs inside the repository process box, including workflow check scripts. Installs, gate checks,
bootstrap evaluation and recipe discovery use the same boundary. There is no unboxed shell option or trusted-script
exemption. Commands receive no login folders, tokens or SSH agent. Only the checkout, permitted git metadata, factory cache
and account-wide gate leases are writable; HOME and factory state beside the slot stay hidden or frozen.

Publish with a built-in step:

```yaml
- id: publish
  kind: tool
  exec: python
  call: yosefactory.steps:publish bugfix main
  depends_on: [checks]
```

The call's plain arguments are workflow name, base branch and optional `no-gate`; only `publish` accepts arguments.
The factory validates the journal's `base`, `verified`, optional `repro`/`repro.txt` receipts and `.yose/pr.md`, then pushes
only that verified commit from a clean bare repository. It creates or finds the same draft PR with the existing report and
receipt table. All shipped workflows, including `first-ogy-run`, use this step; `checks/publish.sh` is retired.
`seal.sh` relies on the factory to exclude `.yose/` before entering the box. See [the process boundary](../docs/agents.md)
for writable paths, enforcement support and residual shared-resource risks.
