# shelf benchmark corpus

Cases mined from the git history of `yoselabs/shelf`. Each case is a past commit `C` whose parent `P` lacks the behaviour and whose
tests prove it. The hidden check is the test files of `C`, and only those, copied over a checkout of `P`.

All 9 cases below were seen to fail on `P` and pass on `C`: 3 runs each by worktree, plus one replay from the case directory
in a fresh clone (the last block of each `validation.txt`). No case was flaky in those runs. No model calls were made.

| case | package | kind | size | source diff | difficulty (guess) | base | solution | hidden check on base | on solution |
|---|---|---|---|---|---|---|---|---|---|
| [any-markdown-unclosed-wikilink](any-markdown-unclosed-wikilink/case.json) | any-markdown | bug fix | tiny | 1 files, +1/-1 | easy | `ddc96cc8e8` | `ffaa7cc0cb` | 1 failed, 30 passed | 31 passed |
| [git-porcelain-commit-paths-moved-ignored](git-porcelain-commit-paths-moved-ignored/case.json) | git-porcelain | bug fix | small | 1 files, +13/-3 | medium | `7fcf5dfc7e` | `ade6fa928c` | 2 failed, 21 passed | 23 passed |
| [http-fetch-breaker-never-opens](http-fetch-breaker-never-opens/case.json) | http-fetch | bug fix | medium | 1 files, +64/-6 | medium | `762f34e7e6` | `1fcaf98cbc` | 2 failed, 38 passed | 40 passed |
| [jsonl-log-cursor-retention](jsonl-log-cursor-retention/case.json) | jsonl-log | feature | large | 4 files, +278/-31 | hard | `57720d92b3` | `629935b134` | 3 errors | 34 passed |
| [llm-wobble-optional-tolerance](llm-wobble-optional-tolerance/case.json) | llm-wobble | feature | small | 1 files, +21/-3 | easy | `617c236556` | `735d03be89` | 4 failed, 26 passed | 30 passed |
| [page-tsv-encoder-guards](page-tsv-encoder-guards/case.json) | page-tsv | bug fix | medium | 2 files, +76/-23 | medium | `7537486329` | `a6b3b594c3` | 7 failed, 3 passed | 10 passed |
| [record-mine-definition-list](record-mine-definition-list/case.json) | record-mine | feature | medium | 1 files, +129/-4 | medium | `e017a7f32f` | `939dbeb4df` | 2 failed, 14 passed | 16 passed |
| [verb-cli-choice-flags-of](verb-cli-choice-flags-of/case.json) | verb-cli | refactor with tests | small | 2 files, +20/-8 | easy | `7728b4678c` | `1e4ee8aa86` | 1 error | 9 passed |
| [yaml-merge-new-package](yaml-merge-new-package/case.json) | yaml-merge | new small package | medium | 1 files, +166/-0 | hard | `941ee5b738` | `248d794629` | 2 errors | 15 passed |

## How to run a case

1. Check out `base` from `case.json`. Give the solver `task` (and `interface`, see below). Do not give it `hidden/`.
2. When the solver is done: `cp -r <case>/hidden/. <repo>/`, then run `check_command` from the repo root with the venv from
   `setup_notes` active. Exit 0 is a pass.

One venv serves all nine cases: `pytest pytest-asyncio pytest-bdd markdown-it-py mdit-py-plugins curl_cffi pydantic ruamel.yaml lxml`,
plus a `git` binary. Every check finishes in under 15 seconds.

## Things to know before trusting a score

- **`interface` is a separate field from `task`.** Hidden tests import names the real change chose. For a feature the solver
  cannot pass without those names, so `interface` lists them (names and signatures, no implementation). Decide per experiment
  whether to hand it over; without it the feature cases mostly measure name guessing.
- **`jsonl-log-cursor-retention` pins layout.** One hidden test requires a file `_append.py` that contains `os.O_APPEND`, and
  another needs `cursor.CHUNK`. A correct solution laid out another way fails. Its `interface` says so.
- **Three cases fail on base at import** (`verb-cli-choice-flags-of`, `yaml-merge-new-package`, `jsonl-log-cursor-retention`):
  the hidden test module imports a name that does not exist yet. That is a real fail, but it is one error, not a test count.
- **The check does not use the repo's own gate.** The repo says done is `just check` (mise, bd, prek, whole-repo linters). The
  check here is plain pytest on the changed test files, with the root pytest config switched off, so it does not judge lint,
  types, catalog or README upkeep that the real commits also did.
- **`size` in `case.json`** counts every non-test path of the commit (catalog, ledger, lock included); `source_only` is the
  package's `src/` and is what the table shows.
- **`page-tsv-encoder-guards`** has 3 anti-regression tests that pass on base already; 7 of 10 fail there.
- **`yaml-merge-new-package`** depends on how ruamel.yaml stores comments; it was validated with ruamel.yaml 0.19.1 only.

## Rejected and left-out candidates

Seen to fail on base and pass on solution, but not written as a case:

| commit | package | what | why left out |
|---|---|---|---|
| `dbc4a880b3` | any-work | cancellation, retry policies, live state view, serving drain (7 source files, +475/-72) | Its process tests start children with `python -I`, which ignores PYTHONPATH, so the check needs the sources installed into the venv (I used a `.pth` file: 66 passed, 3 runs). It also needs about ten sibling packages on the path, and its new API (about 14 new public names) does not fit a 2 to 6 sentence ticket. Good candidate for a later "hard" tier with a written spec. |
| `19ce8bf385` | timefmt | `parse_until`, `to_epoch` (+44) | Surplus: one run only (import error on base, 39 passed on solution). Small features were already covered. |
| `36a6f89264` | any-clock | reject infinite elapsed (+4/-2) | Surplus tiny bug fix: one run (1 failed, 32 passed on base; 33 passed). |
| `874334d1db` | process-lock | timeout, waiting callback, JSON holder record (+216/-46) | Surplus: one run (import errors on base, 17 passed in 7 s). Multi-process tests, not checked for flakiness. |
| `8bc0850c33` | atomic-io | `atomic_write_bytes`, `atomic_write_json`, fsync switch (+67/-13) | Surplus: one run (import error on base, 13 passed). |
| `0378d34a67` | child-env | opt-in virtualenv strip (+43/-5) | Surplus: one run (import error on base, 12 passed). |
| `06dbb54d62` | plugin-surface | list a directory of plugins without importing them (+123/-1) | Surplus: one run (import error on base, 9 passed). |
| `762f34e7e6` | lean-wire | make `is_empty` public (+20/-5) | Surplus: one run (import error on base, 23 passed). Close to a rename. |
| `749a764412` | any-proc | `any_proc.cpus` (+76/-1) | Surplus: one run (import error on base, 17 passed). |
| `bf97aba8c1` | sqlite-store | read-only open of an uninitialised file is None (+4) | Surplus: one run (2 failed, 15 passed on base; 17 passed). On base one failing test waits about 10 s. |

Tried and not validated:

| commit | package | why |
|---|---|---|
| `1a83ab0f21` | gate-runner | The tests import the sibling `any-lease` chain; with only the package on the path they fail at import on both sides. Not pursued. |
| `192dfb5cc1` | git-porcelain | Refactor (Literal policy parameters become verbs). Its conftest imports the sibling `stream_proc`; failed at import on both sides with only the package on the path. Not pursued, git-porcelain already has a case. |

Skipped without running (by reading the commit list, not by test):

- **blueprint** (399 of the 786 single-package commits that touch both source and tests): the repo-standard engine; its tests exercise the gate toolchain (mise, bd, prek, shell linters) that the brief excluded. Not verified commit by commit.
- **any-agent** (43 commits): wraps the Claude, Codex, Pi and opencode command lines. Not examined; some of its tests may well be pure.
- **anyembed, any-speech / any-stt / any-tts, convert-md, any-browser**: need model files, MLX or a Mac, heavy document engines, or a browser.
- **launchd-agent**: macOS only.
- Commits with no test change, doc-only commits, catalog/ledger-only commits, and commits that span several packages: filtered out before any run (the candidate list was commits that touch exactly one package's `src` and `tests`).

## Observations

- Real refactors with tests are rare in this history: `verb-cli-choice-flags-of` is the only clean one found, and it is small.
- Commits here are large in non-code files: almost every one also touches `catalog/`, `ledger/`, `uv.lock` and a README.
- The first parent is the only parent for all nine cases (no merge commits).
