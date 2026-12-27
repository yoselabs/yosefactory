# Making a factory task re-runnable for experiments

Recommendation: freeze a **case**, restore it into a **leased slot**, and record a **trial** per run. Build it in yosefactory; shelf needs nothing new for this first step.

## What "same task again" has to mean
Four things must be identical across trials, and one cannot be:

| Input | How it is held |
|---|---|
| Code | full commit id, resolved once at capture (never a branch name) |
| Task | the ticket text copied into the case, not re-read from the tracker (a live tracker changes, and reflection tickets would leak between arms) |
| Environment | digest of the files the repo's own `just bootstrap` reads (`uv.lock`, `justfile`) at that commit; a slot whose inputs differ is refused |
| Start state | a leased checkout of its own, reset to the commit. It is a separate git repository holding only the commit and its ancestors (fetched by id, all refs and reflog removed on each restore), **not** a worktree of the real repo: worktrees share branches and objects, so a trial could read other trials' work or the later solution. Installed packages are kept between trials of the same case; untracked output is cleared on restore, so collect results before releasing the lease |
| Hosted model | **cannot be frozen**. Record model, settings and billed usage per trial and treat it as noise |

## Why this shape
- Slots already keep prepared checkouts (installed deps, caches). Re-creating a fresh environment per trial would cost minutes per run and gain little, because the lock file digest pins what matters. Ignored caches are deliberately not checked.
- The research (evaluation-deep-dive.md) found harnesses guarantee no equal start, and that many tickets once beat few tickets repeated. So a case is cheap and many, and a repeat is just another trial of a case, counted as one ticket when deciding a winner.
- Cases are inputs only. Comparison (paired order, equal caps, A/A controls) is the next layer (E1/E4/E26) and joins on case id plus trial number.

## What is built (draft PR)
`src/yosefactory/case.py`: `capture(repo, ref, task)` writes `.yose/cases/<id>/case.json`; `restore(pool, case, label=...)` leases the case's own isolated checkout (up to 4 per case), checks HEAD and environment digest, runs bootstrap only if its inputs changed, writes `trials/NNN.json`, raises `DriftError` (slot released) on mismatch. `bootstrap.fingerprint` is a small public extraction of the digest it already used. Tests: pinned commit survives main moving on, two restores start identically with one bootstrap, drift refused and lease freed, and a trial cannot see another trial's commits, branches or the later solution commit.
Depends on: main only (`slots`, `bootstrap`). It does not touch runner PRs 37-41 or the shelf PRs.

## Not built yet, in order
1. Wire a `yose run --case <id>` entry once the runner PRs land (needs D3 ordinal keys so a re-run does not collide with the earlier journal; give each trial its own run id `case/<id>/<n>`).
2. Isolated HOME/tmp/ports per trial and a tracker-write suppression flag (E2/E3).
3. Paired controller and results join (E26), then exposure ledger for holdouts (E19).
4. Shelf, only if a second repo needs it: lift `case.py` into a package. Not before.

## Open for Deni
- Is "ticket text frozen into the case" right, or should a case point at a tracker snapshot id?
- OK to run a first live pair (2 runs, equal caps) once the runner is merged? No paid runs were made here.
