# direct vs bugfix: first paired comparison (2026-12-27)

**Verdict: unresolved. `direct` stays the default. This run cannot show that either workflow is better.**

## What was run
- 37 frozen cases (yosefactory 11, shelf 26), both arms on every case: 74 trials, one run per arm per case, launch order shuffled with seed 20261227 (`launch-plan.json`).
- Arms: `direct` (implement stage, scope check, visible gate, up to 3 attempts) and `bugfix` (reproduce stage, red check, fix stage, proof/frozen/scope checks, gate, up to 3 attempts each). Stage prompts are the PR 48 prompts at head recorded in `arms/PR48-head.txt` (digests in `arms/DIGESTS.txt`). Sonnet subagents stood in for headless runs. No API key, no `claude -p`.
- Score: the case's hidden tests copied over the final tree (`arms/score_run.sh`, scorer proven fail-on-base / pass-on-solution before any run). Decision rule: `arms/DECISION-RULE.md`, written before the first run.

## Result (exact two-sided sign test on discordant cases)
| set | cases | both pass | bugfix only | direct only | neither | p |
|---|---|---|---|---|---|---|
| primary: 8 bug-fix cases | 8 | 7 | 1 | 0 | 0 | 1.00 |
| other: 29 feature / new-module cases | 29 | 24 | 1 | 3 | 1 | 0.63 |
| all, descriptive | 37 | 31 | 2 | 3 | 1 | 1.00 |

Pass rate: direct 34/37, bugfix 33/37. Rule needed a gap of 3 and p <= 0.10 in either direction; neither arm got there. With about 6 discordant cases out of 37 the test could only detect a very large difference (roughly 4-0 or better among discordant cases); a difference of 10 points or less is invisible here.

## What the discordant cases say (the failure reasons matter more than the score)
- bugfix only passed: `seven-runtime-defects` (direct missed one of seven defects: prompts must carry only dependency outputs), `verbs-outcome-shared-mcp` (direct missed hidden behaviour).
- direct only passed: `any-yaml-escaped-blocks-and-keys` (bugfix wrote its own repro tests, then implemented to them and missed hidden byte-exact cases), `yaml-merge-new-package` and `slot-pool` (bugfix was BLOCKED: greenfield features cannot have an assertion-level red test, the reproduce stage correctly refused).
- both failed: `process-lock-wait-holder-record` (an existing frozen test contradicted the ticket; both stopped on it).
- Pattern: `bugfix` is a bug workflow. On new-module cases it blocks or writes tautological "module exists" tests. Count those as "not applicable", not as losses; excluding them bugfix-only 2 vs direct-only 1.

## Invalid or weakened for these reasons (read before trusting anything)
1. **Stage isolation was not achieved.** Conductor subagents had no Agent tool, so in the bugfix arm one agent ran reproduce and fix in the same context (`stage_isolation=false` in every run.json). The bugfix result is therefore an upper bound for what separate sessions would do on information flow, and may differ either way. Not fixable inside the deadline.
2. **Cost is unknown.** Subagents report no per-call usage; run.json times are mostly null. Lines changed are recorded as a weak proxy: bugfix changed more lines (it includes its tests).
3. **Leaks.** The solution is on the same machine. Transcript scan flags (`RESULTS.json`, `leak_flags`): several agents read `gate.sh`, which names solution identifiers; two mention `/tmp/w`. No agent reports using the solution. Treated as unproven-clean, not clean. A real run needs sandboxed trials (different OS user or container).
4. **Environment faults in early runs.** In batch 1 the shared test venv was clobbered by a concurrent rebuild; gate failures recorded as `failed` in 4 early direct/bugfix runs (page-tsv x2, any-markdown direct, http-fetch direct) are environment faults, not solver failures. Their hidden-check scores were recomputed after the venv was restored and are what the table uses; their `state` field in run.json is stale.
5. One run per arm per case: no estimate of run-to-run noise; no A/A control.
6. Tickets were written from the real fix and often quote names the tests need; ceiling effects (34/37 pass) make most cases uninformative.

## Failure causes recorded
See each `runs/<trial>/run.json` (`failure_cause`, `notes`), `final.patch`, `stages/*.md`, `score.json` (hidden and gate verdicts).

## Next steps that would matter
1. Sandboxed trials with real stage isolation (each stage a fresh session) before believing any bugfix number.
2. Harder cases (incumbent pass rate near 50%): this set is mostly solved by one pass of Sonnet.
3. Count "blocked / not applicable" as its own outcome in the rule.
4. Measure tokens per trial through headless runs.
