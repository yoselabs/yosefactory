# Fix seven runtime defects in the runner, agent and shell executors

## Outcome and proof
Seven defects fixed; each has a test in tests/ (verify, runner, agent, executors).

## What and why
verify.py: status compared case-insensitively. runner.py: attempt in fingerprint, outputs filtered by depends_on, re-run nodes' outputs dropped on retry, failed_node set only when the run stops, budget_usd on Context/run_plan. agent.py: budget to LaunchInputs, failure keeps its head. executors.py: single-pass placeholders. app.py: `budget_usd` on yose run.

## Proof
pytest tests: 38 passed, 1 failed (test_first_run, also fails on the base checkout)

## Not verified
test_first_run fails identically at base (environment); budget_usd is keyword-only on the verb.

## Noticed, not changed
nothing
