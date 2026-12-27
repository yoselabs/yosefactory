# Benchmark cases mined from yoselabs/ogy

Seven cases, each a past commit C with its parent P, all on the history of main (2175 commits at dfbe4230, 2026-12-27). The check for every case: take P, copy in only the files under `hidden/` (test files from C, same relative paths), run `check_command` from the repository root; it fails on P and passes on C. Each was run for real with the commit's own `uv.lock` (`uv sync --frozen`, uv 0.14.0, CPython 3.15.3, Linux). Each fail-then-pass was seen at least twice from fresh checkouts with the same counts, except as noted under "Surprises"; `validation.txt` holds the recorded run. No model calls, no network at test time, nothing pushed.

Size is the whole commit; "source" is the part under `src/` that a solver has to write.

| slug | kind | size class | commit size | source only | base P | solution C | on P + hidden tests | on C | test coupling |
|---|---|---|---|---|---|---|---|---|---|
| check-output-order-stable | bug fix (CLI output determinism) | tiny | 4 files, +29 -1 | 1 file, +2 -1 | 75562e7 | 2afde2b | 1 failed, 8 passed | 9 passed | none |
| readonly-record-no-recopy | bug fix (performance: needless deep copies) | small | 2 files, +83 -12 | 1 file, +29 -12 | f672ac6 | ffc51aa | 1 failed, 2 passed | 3 passed | medium |
| removal-after-return-stays-out | bug fix (history validation) | small | 3 files, +49 -6 | 2 files, +10 -4 | 1b8dfa5 | 9b0810e | 2 failed, 40 passed | 42 passed | low |
| check-since-baseline | feature (CLI flag) | small | 5 files, +110 -7 | 1 file, +28 -5 | 1bf5c48 | 2d1b801 | 3 failed, 3 passed | 6 passed | low |
| look-at-main-says-when-it-did-not | bug fix (several defects in one feature, Git remotes) | medium | 3 files, +175 -34 | 2 files, +86 -28 | bb1e5d6 | 59293d1 | 7 failed, 7 passed | 14 passed | high on wording |
| put-move-renames-an-id | feature (new batch operation, event history) | large | 15 files, +560 -33 | 9 files, +311 -28 | 463ddcd | fa7a849 | 23 failed | 23 passed | high |
| base-yml-reading-to-documents | refactor (move a function between modules) | small | 4 files, +41 -37 | 3 files, +39 -36 | 6f94bb5 | e9c27a2 | 1 error | 95 passed | by construction |

"Test coupling" says how much the hidden tests depend on names and wording that only the original solution has (details in each `case.json`, field `test_coupling`). Read it before comparing scores across cases.

## Things to know before using these

- **Private temp folder is required.** The repo sets `tmp_path_retention_count = 0`. Two pytest runs by the same user that share `/tmp/pytest-of-<user>` delete each other's folders: the first run of `put-move-renames-an-id` showed 46 `FileNotFoundError` errors on the base that were not there with a private folder. Every `check_command` therefore passes `--basetemp="$(mktemp -d)/bt"`. Trials that run side by side must keep it.
- **Tests assert exact output lines.** ogy's tests check the words the CLI prints. A task text that leaves the words out cannot be passed, so the task texts quote the phrases the tests look for (as acceptance criteria), never code. `look-at-main-says-when-it-did-not` needs five numbered points instead of 2 to 6 sentences; `put-move-renames-an-id` names internal attributes. These two are fit for comparing workflows on one fixed ticket, less so as an absolute score.
- **`base-yml-reading-to-documents` is weak.** The only test change is an import line; the base fails at collection (0 tests run). It is there because a refactor whose tests fail on the parent is rare in this history.
- **`put-move-renames-an-id` uses the older flat layout** (`src/ogy/history.py`, `tests/test_v3_*.py`), and its hidden set is one of the three test files the commit changed; the other two pin an error-message string and an internal keyword rename (see its `case.json`).
- **Environment.** Python 3.15 and uv >= 0.13. `uv sync --frozen` takes about 15 s with a warm cache; the first sync fetches shelf packages from GitHub tags. Check times per side: 1 s to 80 s (`removal-after-return-stays-out` is the slowest, about 70 s).
- **AGENTS.md of the repo** asks for `bd`, `just check` and commit-message rules; none of that is needed for the checks here, and `just check` needs tools (shfmt, bats) that were not used.

## Validated but not packaged (spares)

Fail-then-pass was seen for these with the same method; no case folder was written.

| commit | subject | source size | on P + hidden tests | on C | why not packaged |
|---|---|---|---|---|---|
| 7dad7cb3 | feat: put preview lists reopened cards | 2 files, +36 -0 | 1 failed, 13 passed | 14 passed | a clean small CLI feature (one output line); left out only to stay at seven, `check-since-baseline` covers the kind. Best spare. Seen twice, once with a private temp folder. |
| de4360d0 | fix: a src or because change on an entry an answer only cites keeps its card closed | 1 file, +4 -1 | 1 failed, 11 passed | 12 passed | tiny fix in the same test file as 7dad7cb3; seen once, shared temp folder |
| 1756fd79 | feat: preview an answer's impact and ask its dependants in rounds | 6 files, +299 -13 | 12 failed | 12 passed (about 50 s) | the tests pin about ten output phrases of a new view; no 2 to 6 sentence task. Seen once, shared temp folder |
| 828efbe0 | feat: answer and put look at the remote's main first | 4 files, +174 -5 | 8 failed | 8 passed | same feature as the packaged 59293d1b, and as wording-heavy. Seen once, shared temp folder |

## Rejected

| commit | subject | reason |
|---|---|---|
| 18a0ccdc | feat: resolve settles every clash change by change from one choices file (+1358 -573 source) | the two test files did not finish in 400 s on the solution (killed by timeout); the hidden helper `tests/events/settling.py` imports a module the commit creates, and the commit deletes three test files |
| 7256e345 | refactor: one loader for the earlier snapshot of show --view diff and check --since | the changed tests pass on the parent too (26 passed on both sides): nothing to tell a solution from no solution |
| a86a2b33, e06a1d49, 9a8a811f and other refactors | | one-line or no test change; not run |
| 94498164, ac4ff6e4, 333d5a63, 73a89b0c | package rename, v1 deletion, layout change, CLI library swap | hundreds of files, no statable task; not run |
| commits before 2026-12-19 (`convert:` and `v3 publish:` series) | | not examined in depth: older layouts and review-round follow-ups ("Astra round 2") whose task is the previous review, not a ticket |

Only the last 400 non-merge commits that touch both `src/` and `tests/` were listed; about 150 were skimmed by subject and size, 13 were run.
