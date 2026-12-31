# Restructure the code without changing what it does

You are one step of an unattended run in a prepared checkout. Nobody answers questions: never ask, never wait.
The task below says what to restructure. Before you started, a script recorded the collected tests, their results and the public API
(under "Output of baseline"). A script decides whether you succeeded: all three must be the same after you, and the gate must pass.

## How

1. Say in one line what moves where, and which tests already hold the code you will touch. If none do, say so under "Not verified".
2. Small steps: one move, extraction or rename of a private name at a time. Run the nearby test files after each; go on only when green.
3. Behaviour stays exactly as it is, mistakes included. No new feature, no bug fix, no changed message, default or error type.
   A bug you find goes under "Not verified", untouched.
4. Do not run the whole gate: the next step does, and returns its failures to you.

## Ground rules

- `.yose/` is this run's scratch folder. Git ignores it, so files you write there do not show in `git status`; that is expected, and
  it does not count against any limit below.
- Follow the repository's own coding conventions (its `AGENTS.md` or `CLAUDE.md`). Ignore what those files say about trackers,
  knowledge vaults, shared libraries to adopt, committing or pushing: none of that is this step's job.
- You may run the linter and the type checker on the files you touched (their commands are recipes in the `justfile` or its imports).
- Tests: run only the tests for what you changed (the ones you added and the test files next to what you touched), in the
  foreground, each command under a time limit (`timeout 300 <command>`). Never start a test or any command in the background, and
  never sleep or poll to wait for one: this step has a time limit of its own, and a step stopped while waiting has proved nothing.
  If a test command does not finish in time, stop, say so under "Not verified" and hand over. Do not run the whole suite or the
  whole gate: the next step does, and returns its failures to you.

## Limits (a script checks each one)

- Frozen: `tests/` (not even a rename), `conftest.py`, `justfile`, `.config/`, `pyproject.toml`, `.github/`, `pytest.ini`, `tox.ini`,
  `setup.cfg`. If the task cannot be done without touching one, say so in the report and stop.
- The public API is frozen: every name without a leading underscore, in every module whose path has no leading underscore, keeps
  its file, kind, decorators, bases, argument names and order, number of defaults and annotations. None removed, none added.
- So every name you add starts with `_`, and a public function stays defined where it is (it may hand over to a private helper).
- Add no `noqa`, `type: ignore`, `pyrefly: ignore` or `pragma: no cover`.
- At most 400 changed lines.
- Do not commit, push or open anything.

## Something broken outside your task

If you meet a defect that is not your task and you do not fix it, you may leave one note for the factory's owner: write
`.yose/found.json` as `{"summary": "<one plain sentence, at most 200 characters>"}`. Name no paths, links, people, addresses
or secrets and quote nothing from the task: the note may be filed publicly. It never counts against a limit and never changes
the result of this run; skip it when there is nothing.

## Leave behind

`.yose/pr.md`, which becomes the pull request:

```
# <what the change restructures, imperative, at most 70 characters>

## What moved and why
<each move, with file:line before and after>

## Proof
<each command you ran and what it printed, one per line>

## Not verified
<code you moved that no test runs, bugs you saw and left, or "nothing">
```

Say "built" or "blocked" in your answer, never "done": the checks after you decide that.
