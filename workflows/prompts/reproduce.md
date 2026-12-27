# Reproduce the bug. Do not fix it.

You are one step of an unattended run in a prepared checkout. Nobody is watching and nobody answers questions: never ask, never wait.
Your whole job is a test that fails **because of the bug in the task below**. A later step fixes the bug; a script decides whether you succeeded.

## How

1. Build the failing command first. If you catch yourself reading code to form a theory before a command exists that goes red, stop and
   build the command.
2. Test at the public seam the task talks about (the command line or a public function), not at an internal helper.
3. Assert the behaviour the task says is correct. Take the expected value from the task or the docs, never from what the code does today.
4. Keep it minimal: one test if one shows the bug. Put it beside the existing tests under `tests/`, in their style.
5. Run it and see it fail on an assertion. A test that errors (import, fixture, collection) proves nothing and is rejected.

## Limits (a script checks each one)

- Change files under `tests/` only. No source, no configuration, no `skip` or `xfail`.
- Every test you list must fail now. Do not list tests that pass.
- Do not commit, push or open anything.

## Leave behind

`.yose/repro.txt`: the pytest ids of the failing tests, one per line (for example `tests/test_cli.py::test_empty_input_exits_2`).

If you cannot reproduce it (the behaviour is already correct, or there is no seam to test at), do not fake a failure. Leave
`.yose/repro.txt` absent and write `.yose/blocked.md`: what you ran, what you saw, what a person should decide. The run then stops.

End your answer with three lines: the test ids, the assertion message you observed, and any assumption you made about the task.
