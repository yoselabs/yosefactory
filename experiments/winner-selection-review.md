# Adversarial review: winner-selection-design.md

No model calls. The section 4 script was re-run and its output matches the document line for line. The arithmetic holds; the assumptions and the rule do not. "Computed" = my exact or simulated numbers (rule as written). **B** blocks a first comparison, **S** should fix, **M** minor.

## Findings

**1. (B) The tamper guard fails any workflow that writes tests.** In 17 of 23 cases a hidden path already exists on the base (checked per base). An agent adds its test there, and section 1 makes that an outcome fail.
Fix: the scorer overwrites those paths; edits to them are ignored, not punished.

**2. (B) The gate guard cannot run.** No case validated `just check` on base or solution; the INDEX files say its tools (mise, bd, prek, shfmt, bats) were not installed, and the real commits changed catalog and ledger files no ticket asks for. As written every run fails.
Fix: replace it with "tests that pass on base in the touched package still pass", run by the scorer.

**3. (B) Solutions are readable where trials would run.** Seen in this container: `/tmp/w/wt/*-sol` (solution checkouts), full clones under `/tmp/w/`, `evals/fixtures/corpus/*/hidden/`, `case.json` (holds the solution commit id), `~/.cache/uv/git-v0` (shelf history), and `GH_TOKEN` set with network on. Rule 6.1 covers only the slot's git history.
Fix: delete the `/tmp/w` trees; give the agent a copy of the base tree and the ticket only; unset GitHub tokens; scan transcripts for the solution id, `hidden/`, `-sol`, `gh `, `git fetch`, `yoselabs` and void hits.

**4. (B) With subagents the validity rule voids every run.** Subagents report no per-call usage, take no enforced caps, and share HOME, memory, `/tmp` and rate limits. "Usage missing" is invalid, so the comparison is unresolved before scoring.
Fix: declare cost unmeasured for the first comparison, or run trials as separate headless `claude -p` processes with their own HOME and a budget cap.

**5. (B) The pass route can be unreachable here.** `b` cannot exceed the cases A fails, and 6-0 is needed. These cases are small and the tickets name the interface, so A should pass far more than Terminal-Bench's 37%. Computed, 20 cases, a challenger that passes everything: promoted 58% of the time if A passes 70%, 20% at 80%, 1% at 90%.
Fix: pilot A once on all cases; above about 70%, write "pass cannot be decided" into the manifest.

**6. (S) The cost route then becomes the main door, and it is the weak one.** Computed on an easy mix (A passes about 78%): a challenger about 9 points worse and 30% cheaper is promoted 22% of the time. Each winner is the next incumbent, so three such steps lose about 25 points with no test firing; and unlimited "retry on new cases" gives ten variants about a one-in-four chance of a false cost promotion.
Fix: require `a = 0` for a cost promotion at this size; compare every new champion to a fixed anchor workflow; cap challengers per case bank.

**7. (S) Cost power is stated conditionally.** Under the script's own mix only 17% of comparisons reach 8 both-pass cases; a true 30% saving is promoted 8% of the time and 40% only 10% (computed).
Fix: print unconditional power, with t and the 0.85 threshold.

**8. (S) Worked example understates the loss bound.** "About 14%" is the zero-loss bound. The example has 1 A-only case: the 95% bound is 21.6% (28.3% for 2).

**9. (S) The power model lets B only gain** (`pb = pa + u`, clipped). Real pairs also lose cases (J4: 20 lost, 34 gained). Computed for a net 20 points with 10% reverse losses: 60 x 1 power drops from 0.99 to 0.63.

**10. (S) Cases are not independent.** `seven-runtime-defects` ends at the commit `verify-green-needs-exit-zero` starts from and both test `tests/test_verify.py`; `plan-runner` shares `tests/test_runner.py`; two ogy cases share `test_v3_switches.py`. A 6-0 can be four correlated wins.
Fix: one case per module; require wins in two repos.

**11. (S) Tickets are specifications written from the solution and its tests.** They quote output lines, names and signatures, which removes the design work a planning stage exists to do. 14 of 23 cases are tiny or small and the log-ratio is unweighted per case, so fixed overhead dominates: the corpus favours the leanest workflow before any run.
Fix: report cost by size class; add real, vaguer tickets before any cost promotion.

**12. (S) The scorer trusts the candidate's environment.** Slots keep ignored files (`git clean -fd`, no `-x`), so `.venv` and caches cross trials, and a changed site-package is invisible to a diff-based guard.
Fix: apply `patch.diff` to a fresh base in the scorer's own venv; refuse new `conftest.py` and pytest config changes.

**13. (S) No expected test ids exist** (cases record counts only); validation was 2 or 3 serial runs, never under load.
Fix: record ids from `--collect-only` on the solution; re-run known-good and known-bad while trials are running.

**14. (S) Per-case results are exposure too.** Tuning a challenger from the A-only / B-only table fits it to 23 cases; the ledger ignores that.

**15. (M)** The second arm rides a warm prompt cache; balance holds over 20 cases, not the 8 in the cost test. Price cache reads at full input rate.
**16. (M)** Two-sided 5% for a one-way decision: the actual false rate is 0.16%. One-sided 5% (5-0, 7-1) gives 0.64% and lifts power at a 20-point gain from 0.19 to 0.32 (computed).

## Cases

Drop:
- `ogy/base-yml-reading-to-documents`: the check is an import path the ticket states.
- `yosefactory/isolate-case-trials`: the solution is the harness's own `case.py`.
- `yosefactory/verify-green-needs-exit-zero` and `plan-runner`: chained to `seven-runtime-defects` (finding 10); keep one of the three.

Rewrite, then re-validate:
- `shelf/jsonl-log-cursor-retention`: remove `test_the_module_only_appends` (greps source for `_append.py`, `os.O_APPEND`); it starts 4 writer processes; check it under load.
- `yosefactory/repo-root-by-marker-walk`: the test monkeypatches `Path.exists`; use a temp folder with no marker.
- `shelf/record-mine-definition-list`: the 90 KB arXiv fixture is hidden, so the agent must guess the markup or fetch the page. Ship it in the visible tree.
- `ogy/readonly-record-no-recopy`: copies are counted through the module name `deepcopy`; say so in the ticket.

Descriptive only, outside the decision: `ogy/put-move-renames-an-id`, `ogy/look-at-main-says-when-it-did-not` (tickets transcribe internal names and output lines). Always give shelf solvers `interface`; pin ruamel.yaml 0.19.1.

## Recommended first comparison (3 hours, tokens plentiful)

Purpose: prove the plumbing; promote nothing.

1. **0:00-0:30, prepare.** Remove the `/tmp/w` solution trees and unset GitHub tokens for trial processes. Use the 14 cases that need no rewrite: 7 shelf (all but jsonl-log and record-mine), 4 ogy (check-output-order-stable, check-since-baseline, removal-after-return-stays-out, readonly-record-no-recopy with the ticket note), 3 yosefactory (seven-runtime-defects, trace-paths-explicit-workspace-root, falsified-is-terminal). Per case: `git archive` the base into its own folder (no `.git`), build the venv, record expected test ids, score base (must fail) and the solution diff (must pass).
2. **0:30-2:15, run.** A and B on all 14, both arms of a case started together, 6 to 8 trials at a time, each with its own folder, HOME, TMPDIR and `--basetemp`. Same model and effort, 30-minute wall cap; the ticket plus `interface` is the whole task text. Spend spare capacity on a second run per arm, not an A/A: its flip rate sets every later design number.
3. **2:15-2:45, score.** Apply each patch to a fresh base, overwrite hidden paths, run the check and the package's base-passing tests, scan transcripts (finding 3).
4. **2:45-3:00, report.** Both / A-only / B-only / neither / invalid by repo and size, A's pass rate, flip rate, tokens where known. Written before launch: only 6-0 or better is decisive; cost is reported, not decided.
