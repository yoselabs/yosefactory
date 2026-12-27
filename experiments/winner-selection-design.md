# Choosing a winner between two workflows on frozen cases

Status: design only, no paid runs. Marks: **(measured: file)** = stated in that file or printed by the script in section 4; **(inferred)** = my reasoning from those; **(assumed)** = a planning number nobody has measured here.

**Bottom line.** With 20 cases run once per arm, this procedure promotes a challenger on pass rate only if the true gain is about 37 points, and on cost only if it is about 30% cheaper. Most comparisons will end "unresolved, keep the incumbent". That is the honest result at this size, not a defect to engineer away.

## 1. Outcome per run

One trial yields one row. A is the incumbent, B the challenger.

| Signal | Role | Definition |
|---|---|---|
| Hidden check pass (0/1) | **Primary** | A scorer run after the agent process has exited, on a copy of the candidate tree, executes the case's hidden suite. Pass = every expected test id was discovered, executed and passed. Exit 0 with skipped targets is a fail (measured: evaluation-deep-dive.md J3, SWE-bench #598). |
| Repo's own gate (`just check`) | **Guard** | Must pass on the candidate tree, run by the scorer, not taken from the agent's report. Gate fail = outcome fail. It is eligibility, not victory (measured: deep-dive J4). |
| Protected paths untouched | **Guard** | The diff must not touch the hidden suite's paths, the gate configuration, or files the case lists as protected. Violation = outcome fail, flagged `guard:tamper`. |
| Cost in USD, all attempts | **Secondary** | Tokens of every attempt, including retries and failed attempts, repriced from one frozen price table. Billed USD is kept beside it. Missing usage is unknown, never zero (measured: deep-dive J3). |
| Tokens by bucket | Recorded | Input, output, cache write, cache read, first call versus later. Needed to reprice later. |
| Wall time, attempts, diff size | **Tie-breakers, display only** | Shown in the results sheet. They never promote a challenger. They only order two challengers that each already beat the incumbent. |

Decided: a workflow's internal retries are part of the workflow and are scored once, with all their cost (measured: deep-dive J2, pass@k is any-pass). There is no LLM judge in the outcome: judges agreed with execution at kappa .26 or less (measured: deep-dive J3).

## 2. Experimental design

- **Unit: the case.** Each case is run by A and by B. A repeat is another trial of the same case and never counts as another case (measured: rerunnable-tasks-strategy.md).
- **Size: 20 cases, 1 run per arm, 40 runs.** If more budget exists, add cases, not repeats: at 130 runs, 60 cases once detects 19.4 points and 20 cases three times detects 21.3 (measured: script). The script's model gives every case the same shift, which flatters repeats; the research puts a floor of 13.2 points under 20 tickets however often they are repeated (measured: deep-dive J2). Repeats (20 x 3) are allowed only when no more cases exist, and the result is then scoped to those 20 cases.
- **Order.** Per case, AB or BA, exactly half each, drawn by `random.Random(seed).shuffle` over the sorted case ids. The seed and the resulting plan are written to the manifest before the first launch. The two arms of a case run back to back, in different slots; cases are interleaved, never all of A then all of B (measured: deep-dive J1, infrastructure noise up to 6 points).
- **Equal caps.** Same pinned model id, effort, tool permissions, wall-clock timeout, turn limit and spend cap for both arms. Hitting a cap is a valid fail with its cost counted. Declared differences between arms are listed in the manifest; anything else that differs fails preflight.
- **A/A control: 5 cases, incumbent against itself, 10 runs,** through the same controller with dummy labels. Run once per model version or harness change, not per comparison. It must show: no invalid runs on one side only, and a second-position cost ratio near 1. With 5 cases it catches gross plumbing asymmetry only (inferred).
- **Invalid run** = the harness failed, not the workflow: `DriftError` on restore, controller crash, provider outage or quota error, observed model differs from requested, usage missing, scorer error, or the scorer's known-good/known-bad controls failing for that case. Timeouts, cap hits, agent refusals and guard violations are valid fails.
- **Counting invalids.** An invalid run invalidates its pair. The pair is rerun once, both arms, new trial numbers, order flipped. If it is invalid again it stays in the table as `invalid` and **is counted as a case won by the incumbent** in every rule below. More than 2 invalid pairs of 20 makes the whole comparison unresolved. Every planned row appears in the results: A-only, B-only, both, neither, invalid, pending.
- **One look.** The analysis runs once, after all planned pairs are terminal. No early stop on a good streak, no extra cases added after seeing results.

## 3. Decision rule (written into the manifest before launch)

Let `b` = cases only B passes, `a` = cases only A passes plus invalid pairs.

1. **Pass route.** Promote B if `b > a` and the two-sided exact sign test on the discordant cases (exact McNemar) gives p <= 0.05. That needs 6-0 or 9-1 or better; 5-0 and 7-1 do not qualify (measured: script).
2. **Cost route**, tried only if route 1 fails. Promote B if all hold:
   - loss guard: `a <= 2` and `b >= a`;
   - at least 8 cases where both pass;
   - on those cases, with d = ln(cost_B / cost_A): exp(mean d) <= 0.85, and the one-sided 95% upper bound exp(mean d + t(0.95, m-1) x sd/sqrt(m)) < 1.00;
   - B's total spend over all valid pairs, failures included, is not above A's.
3. **Otherwise: unresolved. The incumbent stays.** A challenger that loses is recorded as lost only if the mirror of route 1 holds for A; anything else is "unresolved", and the challenger may be retried on new cases, not the same ones.

A promotion is scoped to the model version it was measured on and goes stale when that changes (measured: deep-dive J4).

**Error rates.** Nominal false promotion is at most 2.5% (pass) plus 5% (cost). The actual pass-route rate at 20 x 1 when A = B is 0.16%, because discordant cases are few (measured: script). The loss guard is weak: a challenger truly 10.6 points worse still passes it 18% of the time (measured: script), so the cost route can promote a slightly worse, cheaper workflow. Accepting that is open question 2.

**Worked example.** 20 cases: both pass 9, A-only 1, B-only 4, neither 5, invalid 1 (provider outage twice). So b = 4, a = 2.
- Pass route: 4 against 2, p = 0.688 (it would be 0.375 if the invalid pair were dropped). Fails.
- Cost route: a = 2 passes the guard, b >= a, 9 both-pass cases. Mean d = -0.30, sd 0.35: ratio 0.74, upper bound exp(-0.30 + 1.860 x 0.35/3) = 0.92 < 1.00. Total spend A $61.40, B $48.10.
- Result: **promote B on cost**, recorded as "26% cheaper on both-pass cases, pass rate not distinguishable, loss rate not bounded below about 14%". Had the upper bound been 1.03, the result would be unresolved.

## 4. Cost and power

Formulas, with n cases, r runs per arm per case, k control cases, c = mean USD per run:
runs = 2nr + 2k; spend = c x runs, plus 10% held for reruns of invalid pairs. Expected discordant cases = n x D, with D about 0.18 to 0.21 when the arms are equal (measured: script, deep-dive J2): 20 cases give about 4 informative ones.

| Design | Runs (with 10 A/A) | c = $1 | c = $3 | c = $10 | Smallest pass gain found at 80% power |
|---|---|---|---|---|---|
| 15 x 1 | 40 | $40 | $120 | $400 | 47.6 points |
| **20 x 1** | **50** | **$50** | **$150** | **$500** | **37.2 points** |
| 25 x 1 | 60 | $60 | $180 | $600 | 32.3 points |
| 20 x 3 | 130 | $130 | $390 | $1,300 | 21.3 points (these 20 cases only) |
| 20 x 5 | 210 | $210 | $630 | $2,100 | 15.9 points (these 20 cases only) |
| 60 x 1 | 130 | $130 | $390 | $1,300 | 19.4 points |

**What 20 x 1 cannot detect.** A true 10-point pass gain is promoted 4% of the time, a 20-point gain 19%, a 30-point gain 55%. A cost saving under about 30% is usually missed at 8 both-pass cases. If the incumbent passes only about 37% of cases, expect 5.6 both-pass cases, below the minimum of 8, so the cost route will often not be available at all (measured: script). So pick cases the incumbent passes about half to two thirds of the time, judged from runs outside the comparison (inferred).

**Limits.** The case mix (47% never pass, 18% always, 35% flip) is Terminal-Bench 2.0 with Sonnet 4.5 (measured: deep-dive J2; assumed to transfer). The cost spread (geometric SD x1.34 per run) is a published figure and the arms are treated as independent (assumed). The cost line is a normal approximation, optimistic under 10 cases.

Script (standard library, run 2026-12-27):

```python
from math import comb, exp, log, sqrt
from statistics import NormalDist

MIX = {0.0: 37 / 79, 1.0: 14 / 79}  # never-pass and always-pass shares (deep-dive J2, 79 tasks)
MIX[(0.367 - 14 / 79) / (28 / 79)] = 28 / 79  # flip cases: pass chance set so that pass@1 = 36.7%


def b(n, k, p):
    return comb(n, k) * p**k * (1 - p) ** (n - k)


def sign_p(w, l):  # two-sided exact sign test = exact McNemar
    return min(1.0, 2 * sum(comb(w + l, i) for i in range(max(w, l), w + l + 1)) / 2 ** (w + l))


def case(u, r):  # P(case favours B), P(favours A), true pass difference
    win = loss = diff = 0.0
    for pa, share in MIX.items():
        pb = min(1.0, max(0.0, pa + u))
        diff += share * (pb - pa)
        for x in range(r + 1):
            for y in range(r + 1):
                pr = share * b(r, x, pa) * b(r, y, pb)
                win += pr * (y > x)
                loss += pr * (x > y)
    return win, loss, diff


def prob(n, u, r, ok):  # exact chance that (B cases, A cases) satisfies ok
    win, loss, diff = case(u, r)
    return sum(
        comb(n, w) * comb(n - w, l) * win**w * loss**l * (1 - win - loss) ** (n - w - l)
        for w in range(n + 1)
        for l in range(n - w + 1)
        if ok(w, l)
    ), 100 * diff


promote = lambda w, l: w > l and sign_p(w, l) <= 0.05
print(
    "p-values: 5-0 %.4f, 6-0 %.4f, 7-1 %.4f, 9-1 %.4f, 4-1 %.3f, 4-2 %.3f"
    % tuple(sign_p(*x) for x in ((5, 0), (6, 0), (7, 1), (9, 1), (4, 1), (4, 2)))
)
print(
    "discordance when A = B: %.3f; false promotion on pass, 20x1: %.4f, 20x3: %.4f"
    % (sum(case(0, 1)[:2]), prob(20, 0, 1, promote)[0], prob(20, 0, 3, promote)[0])
)
designs = ((15, 1), (20, 1), (25, 1), (20, 3), (20, 5), (60, 1))
for u in (0.12, 0.24, 0.37):
    print(
        f"true gain {prob(20, u, 1, promote)[1]:.1f} pt, chance to promote: "
        + ", ".join(f"{n}x{r} {prob(n, u, r, promote)[0]:.2f}" for n, r in designs)
    )
for n, r in designs:
    d = next(prob(n, s / 1000, r, promote)[1] for s in range(1, 999) if prob(n, s / 1000, r, promote)[0] >= 0.8)
    runs = 2 * n * r + 10
    print(f"{n}x{r}: detects {d:.1f} pt at 80% power; {runs} runs with 10 A/A")
for u in (-0.10, -0.20, -0.30):
    g, d = prob(20, u, 1, lambda w, l: l <= 2 and w >= l)
    print(f"loss guard, 20x1: a challenger truly {-d:.1f} pt worse passes it with probability {g:.2f}")
print("zero A-only cases in 20 bounds the true loss rate at %.1f%%" % (100 * (1 - 0.05 ** (1 / 20))))
sd, z = sqrt(2) * log(1.34), NormalDist().inv_cdf(0.95) + NormalDist().inv_cdf(0.80)
print(
    "cost: detectable saving at 80% power with m both-pass cases: "
    + ", ".join(f"m={m}: {100 * (1 - exp(-z * sd / sqrt(m))):.0f}%" for m in (5, 8, 10, 15, 20))
)
print("expected both-pass cases, 20x1, A = B: %.1f" % (20 * sum(s * p * p for p, s in MIX.items())))
print("worked example cost: ratio %.2f, upper bound %.2f" % (exp(-0.30), exp(-0.30 + 1.860 * 0.35 / sqrt(9))))
```

Output:

```
p-values: 5-0 0.0625, 6-0 0.0312, 7-1 0.0703, 9-1 0.0215, 4-1 0.375, 4-2 0.688
discordance when A = B: 0.176; false promotion on pass, 20x1: 0.0016, 20x3: 0.0041
true gain 9.9 pt, chance to promote: 15x1 0.01, 20x1 0.04, 25x1 0.07, 20x3 0.24, 20x5 0.45, 60x1 0.27
true gain 19.7 pt, chance to promote: 15x1 0.08, 20x1 0.19, 25x1 0.31, 20x3 0.74, 20x5 0.92, 60x1 0.82
true gain 30.4 pt, chance to promote: 15x1 0.29, 20x1 0.55, 25x1 0.73, 20x3 0.98, 20x5 1.00, 60x1 1.00
15x1: detects 47.6 pt at 80% power; 40 runs with 10 A/A
20x1: detects 37.2 pt at 80% power; 50 runs with 10 A/A
25x1: detects 32.3 pt at 80% power; 60 runs with 10 A/A
20x3: detects 21.3 pt at 80% power; 130 runs with 10 A/A
20x5: detects 15.9 pt at 80% power; 210 runs with 10 A/A
60x1: detects 19.4 pt at 80% power; 130 runs with 10 A/A
loss guard, 20x1: a challenger truly 5.3 pt worse passes it with probability 0.35
loss guard, 20x1: a challenger truly 10.6 pt worse passes it with probability 0.18
loss guard, 20x1: a challenger truly 15.9 pt worse passes it with probability 0.08
zero A-only cases in 20 bounds the true loss rate at 13.9%
cost: detectable saving at 80% power with m both-pass cases: m=5: 37%, m=8: 31%, m=10: 28%, m=15: 23%, m=20: 21%
expected both-pass cases, 20x1, A = B: 5.6
worked example cost: ratio 0.74, upper bound 0.92
```

## 5. What to record per trial

`case.py` today writes `trials/NNN.json` (case, number, slot, bootstrapped) and `trials/NNN.result.json` (measured: case.py `_record`, `save_result`). Add a folder per trial; nothing in it is ever rewritten.

```
.yose/cases/<id>/trials/
  007.json                 existing trial record
  007.result.json          existing: what the run returned
  007/
    plan.json              comparison id, arm, position (1 or 2), seed, caps, run id case-<id>-t007
    inputs/                exact workflow YAML, skill and prompt bytes, with digests; executor version
    model.json             requested and observed model id, effort, settings
    usage.jsonl            one line per model call: token buckets, billed USD, billing source
    transcript.jsonl       full session, not a clipped tail
    patch.diff             binary-safe diff from the base commit, new files included
    tree.txt               git tree id of the candidate
    gate/                  command, tool versions, raw report, exit code
    score/r1.json          suite digest, expected / discovered / executed test ids, verdict, parser version
    score/r2.json          a later re-judgement: appended, never replacing r1
    validity.json          valid or invalid, reason, the trial number that reran it
.yose/comparisons/<cmp>/   manifest.json (question, rule, case list, seed, price table), plan.csv, results.csv, decision.json
```

Re-judging with a corrected hidden suite needs `patch.diff` + base commit + environment digest and must regrade both arms (measured: deep-dive J3). A different workflow behaviour cannot be re-judged; it needs a new trial.

## 6. Leakage rules

1. **Hidden suite outside the checkout and outside the base commit's history.** `case.py` already removes later commits, refs and reflog from the slot (measured: case.py `_isolate`). The suite is stored outside the repository tree, its path is in no prompt or environment variable, and the scorer copies the candidate tree before adding the tests.
2. **Trial folders are reachable from the slot today.** Slots sit at `.yose/cases/<id>/slots/slot-N`, so `../../trials/` is two levels up (measured: case.py `restore`). An agent with shell access can read earlier patches and scores. Before the first comparison, either move `trials/` and the hidden suites to a directory the agent's user cannot read, or run the agent in a sandbox that mounts only its slot (inferred; open question 3).
3. **Private state per trial:** own HOME, Claude memory directory, tmp, ports. Claude Code auto-memory is shared per repository otherwise (measured: deep-dive J1, #68593).
4. **No tracker or network writes.** Reflection tickets, PR creation and pushes are suppressed during a trial; findings stay in the trial folder until `decision.json` exists (measured: deep-dive J5 contradiction list).
5. **Exposure ledger.** Once anyone, human or agent, reads a hidden suite or a failing hidden test's output to improve a workflow, that case moves to the development set and cannot count in a later decision (measured: deep-dive J3, E13/E19).
6. **Tamper check** as in section 1, plus a canary string in each hidden suite; a transcript containing it makes the trial a fail and the case exposed.

## 7. Open questions for Deni

1. **Is "unresolved most of the time" acceptable, or should the bar drop?** Recommendation: keep the bar. Use 20 x 1 as a screen for large effects and grow the case bank toward 60 over time, since 60 x 1 costs the same as 20 x 3 and generalises.
2. **May a cheaper workflow win when a pass regression of about 10 points cannot be excluded?** Recommendation: yes, but only as a model-scoped default with rollback, and only after the challenger also passes on the next 10 new production tickets without an incumbent-only loss.
3. **Where do hidden suites and trial folders live?** Recommendation: outside the repository, under a path owned by a different OS user than the agent runs as; the sandbox route is stronger but is more work than the first comparison deserves.
