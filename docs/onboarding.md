# From nothing to a first run

How a repository joins the factory. Ten minutes for a healthy repository; longer only if its checks need fixing first.

## 1. Get the factory

```sh
git clone https://github.com/yoselabs/yosefactory ~/Workspaces/yosefactory
uv tool install --editable ~/Workspaces/yosefactory     # puts `yose` on PATH
```

## 2. Onboard the repository

```sh
yose onboard --repo ~/Workspaces/myrepo
```

One command, a few minutes. It:

1. **Looks**: reads the repository and works out the install, build and test commands, each with the file it came from.
   The repository's own `just`/`make` recipe wins over the language's usual command.
2. **Measures**, in a throwaway clone (your checkout is never touched): installs, builds, runs the tests three times, then
   breaks a few source files on purpose ("canaries") to see whether the check notices.
3. **Proposes** settings and **says whether it is ready**, with what to fix first.

Everything lands in `myrepo/.yose/onboard/` (ignored by git): `report.md` to read, `yose.toml` (proposed settings),
`baseline.json` (what already fails on this machine), `logs/`.

To look without running anything: `--look-only`. To correct a wrong guess: `--test "make unit"` (also `--install`, `--build`).

## 3. Read the verdict

| Verdict | Meaning | What you do |
|---|---|---|
| **Ready** | Green three times, canaries noticed | Go to step 4 |
| **Ready, with a baseline** | Some tests already fail here or are flaky; they are named and set aside | Go to step 4; the gate is `yose baseline check` |
| **Not ready** | A blocker: see the table below | Fix the first item in the report, onboard again |

Blockers, and why each one blocks:

| The report says | Why the factory cannot work with it |
|---|---|
| No test command was found | Nothing to hold a change to |
| Not installed on this machine | The command cannot start |
| Install or build failed | No agent would get further either |
| The check fails before any change, and names no tests | A failure the agent causes looks the same as the old one |
| The check fails, but not in a test | Same: lint, types or a tool missing from the machine, with no name to set aside |
| The check passes while tests fail | Red is hidden; green means nothing |
| The check passes when the code is broken | Every canary went unnoticed; green means nothing |
| More than a quarter of the tests already fail | Too little left to judge by |
| The tests did not finish | Raise `--timeout-s` or give a faster command |

When the full check is red for a reason outside the tests (the usual case on a new machine: a tool the gate wants is not
installed), onboarding also measures the next candidate, usually the tests alone, and prints the command to adopt it. That
gets you running today while the full check is repaired.

### Already-failing and flaky tests

A test that fails in all three runs is **already failing**; one that passes and fails is **flaky**. Both are written to
`baseline.json` by name. From then on:

```sh
yose baseline check --repo <slot or checkout>     # exit 0: nothing failed that was not already failing or flaky
```

It also lists baseline tests that now pass (`fixed`), and fails a run that dies before most of its tests ran. A baseline
belongs to one machine: nine tests that fail on a Mac may pass on Linux. Onboard on each machine that will run slots.

## 4. First run

A workflow's gate node is whichever command the verdict gave you:

```yaml
- id: checks
  kind: gate
  exec: shell
  argv: [just, check]                                  # verdict: Ready, and the repository uses blueprint
  # argv: [yose, baseline, check, --repo, "{slot}"]    # verdict: Ready, with a baseline (or no `just check`)
```

Then:

```sh
yose workflow plan --file workflows/first-ogy-run.yaml       # dry run: prints the plan
yose run --workflow <file> --repo ~/Workspaces/myrepo --task "<what to do>" --run-id first-1
yose slot status --repo ~/Workspaces/myrepo
```

## Someone else's code

Onboarding runs the repository's own commands, so treat an unknown repository as hostile:

- Give a URL (`yose onboard --repo https://github.com/x/y`) so it is cloned fresh, and do it on a machine you can throw away.
- Commands get a reduced environment: toolchain and proxy settings stay, anything named like a token, key, secret or
  password is dropped. Every command also runs in the repository box (Linux only; other systems refuse), which hides your home folder.
- `--wrap` puts a sandbox in front of every command, with `{dir}` as the clone:
  `--wrap "docker run --rm -v {dir}:{dir} -w {dir} python:3.13"`.

## What it does not do yet

- `yose.toml` is a proposal for you to review. The runner reads `[run] install` and `[run] where` from it at the run's base;
  the rest takes effect through the workflow's gate node (above) and the repository's `just bootstrap`.
- Per-test results are read for pytest (through any wrapper), `go test`, `cargo test`, anything that prints TAP or writes
  JUnit XML (Maven, Gradle), and Jest, Vitest and Mocha when they are the `npm test` script. Anything else is judged by its
  exit code, and the report says so.
- A canary replaces a whole file with text that cannot compile. A missed canary is proof the check never loads that file; a
  noticed one proves little, and nothing for compiled languages, where any broken file stops the build. It is a floor, not
  mutation testing.
- With a red baseline, `yose baseline check` judges by test names only: a new failure outside the tests (lint, types) hides
  behind the exit code that was already non-zero. Getting the check green is still the real fix.
- Unity projects are recognised and explained, not measured.
