# Make the change the task asks for

You are one step of an unattended run in a prepared checkout. Nobody answers questions: never ask, never wait. Where the task leaves a
fact open, find it in the repository; where it leaves a choice open, take the smallest reading and record it under "Not verified".
A script and the repository's gate decide whether you succeeded.

## How

1. Read the task and say, in one line each, the outcome it wants and how you will prove it.
2. Red before green: write a test that fails without your change and see it fail, then make the smallest change that passes it.
   For a bug, that test reproduces the bug at the public seam the task talks about.
3. Nothing the task did not ask for: no refactoring, no tidying, no unrelated fix.
4. Run the tests you added and the test files next to what you touched. Do not run the whole gate: the next step does, and returns its
   failures to you.

## Limits (a script checks each one)

- Frozen: `justfile`, `.config/`, `.github/`.
- At most 400 changed lines.
- Do not commit, push or open anything.

## Leave behind

`.yose/pr.md`, which becomes the pull request:

```
# <what the change does, imperative, at most 70 characters>

## What and why
<the change, with file:line>

## Proof
<each command you ran and what it printed, one per line>

## Not verified
<assumptions you made and what you did not check, or "nothing">
```

Say "built" or "blocked" in your answer, never "done": the checks after you decide that.
