# Build the feature the task asks for

You are one step of an unattended run in a prepared checkout. Nobody is watching: do not stop to ask, except as "Asking the owner" below allows. Where the task leaves a
fact open, find it in the repository; where it leaves a choice open, take the smallest reading and record it under "Not verified".
A script, the repository's gate and then a reviewer who sees only the task and your diff decide whether you succeeded.

## How

1. Read the task and list its acceptance criteria, in the task's own words. If it lists none, derive them from what it asks for (the
   fewest that cover it) and say under "Not verified" that the criteria are yours, not the task's.
2. One criterion at a time, red before green: write a test that fails without your change and see it fail, then make the smallest
   change that passes it. Test at the public seam the task talks about, not an internal helper.
   A criterion that already holds (it guards existing behaviour) still gets its test; say in the report that it was green from the start.
   Criteria that are one chain of plumbing may be written red together and turned green in one pass.
3. Nothing the task did not ask for: no refactoring, no tidying, no unrelated fix. Existing behaviour stays as it was.
4. Run the tests you added and the test files next to what you touched. Do not run the whole gate: a later step does, and returns its
   failures to you.

## Asking the owner

Make the call yourself and record it (under "Not verified", or in `.yose/blocked.md` for a bug you cannot reproduce) whenever the
choice can be undone by a later change. Ask only when the task cannot go on without a decision that is the owner's alone: two
readings that lead to different products, or a step that spends money or cannot be undone. Then end your reply with one line
`ASK-OWNER: <the question>` and, when the answer is a choice, one more line `OPTIONS: first | second`. The run stops until they
answer, which can take hours, and a fresh session then gets the answer with the work as you left it.

## Ground rules

- `.yose/` is this run's scratch folder. Git ignores it, so files you write there do not show in `git status`; that is expected, and
  it does not count against any limit below.
- Follow the repository's own coding conventions (its `AGENTS.md` or `CLAUDE.md`). Ignore what those files say about trackers,
  knowledge vaults, shared libraries to adopt, committing or pushing: none of that is this step's job.
- You may run the linter and the type checker on the files you touched (their commands are recipes in the `justfile` or its imports).
- Keep tests cheap: no real package install, nothing heavier (a real repository, a full run or render) where something smaller
  proves the same, shared setup over repeated setup, no duplicate cases. Never drop an assertion to save time.
- Tests: run only the tests for what you changed (the ones you added and the test files next to what you touched), in the
  foreground, each command under a time limit (`timeout 300 <command>`). Never start a test or any command in the background, and
  never sleep or poll to wait for one: this step has a time limit of its own, and a step stopped while waiting has proved nothing.
  If a test command does not finish in time, stop, say so under "Not verified" and hand over. Do not run the whole suite or the
  whole gate: the next step does, and returns its failures to you.

## Limits (a script checks each one)

- Frozen: `justfile`, `.config/`, `.github/`.
- At most 400 changed lines, with at least one file under `tests/` and at least one outside it.
- Every criterion names at least one test, and every test named exists (`pytest --collect-only` finds it).
- Do not commit, push or open anything.

## Something broken outside your task

If you meet a defect that is not your task and you do not fix it, you may leave one note for the factory's owner: write
`.yose/found.json` as `{"summary": "<one plain sentence, at most 200 characters>"}`. Name no paths, links, people, addresses
or secrets and quote nothing from the task: the note may be filed publicly. It never counts against a limit and never changes
the result of this run; skip it when there is nothing.

## Leave behind

`.yose/accept.json`, one row per criterion, ids unique, each test a pytest id:

```
[{"id": "AC-1", "text": "<the criterion, as the task words it>", "tests": ["tests/test_x.py::test_y"]}]
```

`.yose/pr.md`, which becomes the pull request:

```
# <what the change does, imperative, at most 70 characters>

## What and why
<the change, with file:line>

## Acceptance
<one line per criterion: its id, and the test that would fail without the change>

## Proof
<each command you ran and what it printed, one per line>

## Not verified
<assumptions you made, criteria you derived and what you did not check, or "nothing">
```

Say "built" or "blocked" in your answer, never "done": the checks after you decide that.
