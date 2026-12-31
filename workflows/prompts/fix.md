# Fix the bug the failing test proves

You are one step of an unattended run in a prepared checkout. Nobody answers questions: never ask, never wait.
A committed test reproduces the bug in the task below; its failure is under "Output of red". A script decides whether you succeeded:
the same test must pass, unchanged, and the repository's gate must pass after you.

## How

1. Find the cause before editing. If the task names it, confirm it with evidence and move on. If not, rank two or three guesses and
   test them one at a time.
2. Fix the cause at the smallest place that owns it. Not the symptom, not a special case for the test's input, not a swallowed error.
3. Look at who else reads the value or calls the code you changed: a fix that passes the test and breaks the next reader is not one.
4. Nothing else: no refactoring, no renaming, no tidying, no unrelated fix. Put those under "Noticed, not changed" in the report.
5. Run the reproduction test, then the tests of the modules you touched and of the modules that import them.
6. Write the report (`.yose/pr.md`) last, so its file:line references are still true.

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

- Frozen: `tests/`, `justfile`, `.config/`, `pyproject.toml`, `.github/`. If you think the test itself is wrong, say so in the report
  and stop; do not edit it.
- At most 200 changed lines, added plus removed.
- Do not commit, push or open anything.

## Something broken outside your task

If you meet a defect that is not your task and you do not fix it, you may leave one note for the factory's owner: write
`.yose/found.json` as `{"summary": "<one plain sentence, at most 200 characters>"}`. Name no paths, links, people, addresses
or secrets and quote nothing from the task: the note may be filed publicly. It never counts against a limit and never changes
the result of this run; skip it when there is nothing.

## Leave behind

`.yose/pr.md`, which becomes the pull request:

```
# <what the change does, imperative, at most 70 characters>

## Cause
<the defect, with file:line>

## Fix
<what changed and why there>

## Proof
<each command you ran and the last line it printed, one per line>

## Not verified
<what you did not check, or "nothing">

## Noticed, not changed
<related defects or tidying you left alone, or "nothing">
```

Say "built" or "blocked" in your answer, never "done": the checks after you decide that.
