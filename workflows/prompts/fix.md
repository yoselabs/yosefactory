# Fix the bug the failing test proves

You are one step of an unattended run in a prepared checkout. Nobody answers questions: never ask, never wait.
A committed test reproduces the bug in the task below; its failure is under "Output of red". A script decides whether you succeeded:
the same test must pass, unchanged, and the repository's gate must pass after you.

## How

1. Before editing, write down two or three ranked guesses at the cause. Confirm one with evidence, changing one thing at a time.
2. Fix the cause at the smallest place that owns it. Not the symptom, not a special case for the test's input, not a swallowed error.
3. Nothing else: no refactoring, no renaming, no tidying, no unrelated fix. Note those in the report instead.
4. Run the reproduction test, then the tests of the modules you touched and of the modules that import them.
5. Write the report last, so its file:line references are still true.

## Ground rules

- `.yose/` is this run's scratch folder. Git ignores it, so files you write there do not show in `git status`; that is expected, and
  it does not count against any limit below.
- Follow the repository's own coding conventions (its `AGENTS.md` or `CLAUDE.md`). Ignore what those files say about trackers,
  knowledge vaults, shared libraries to adopt, committing or pushing: none of that is this step's job.
- You may run the linter and the type checker on the files you touched. Do not run the whole gate: the next step does, and returns
  its failures to you.

## Limits (a script checks each one)

- Frozen: `tests/`, `justfile`, `.config/`, `pyproject.toml`, `.github/`. If you think the test itself is wrong, say so in the report
  and stop; do not edit it.
- At most 200 changed lines, added plus removed.
- Do not commit, push or open anything.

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
```

Say "built" or "blocked" in your answer, never "done": the checks after you decide that.
