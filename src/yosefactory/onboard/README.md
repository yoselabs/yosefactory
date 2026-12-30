# Onboarding contracts

Onboarding detects install, build and test commands, measures whether the checks
can be trusted, and writes a verdict, proposed settings and a baseline. Settings
remain a proposal until the owner commits them. Measurement normally uses a
throwaway clone: uncommitted work is excluded and the owner's checkout is left
alone. `in_place` supports checkouts too expensive to copy. `look_only` runs none
of the repository's code. Onboarding verbs live here so the factory interface can
include them.

## Measurement

Repeated tests distinguish failures present in every full run from flaky tests.
A canary replaces a source file with text that cannot compile or import; a check
that stays green has not observed that file. Canary selection is deterministic
by path hash, excludes tests and tiny files, and rejects symlinks because a link
may point outside the checkout.

Commands receive toolchain and proxy settings with secret-looking names and
values removed. `GIT_CONFIG_KEY_0` names a Git setting, rather than holding a
secret; the whole `GIT_CONFIG_` family is retained to support proxy certificate
settings. Secret values include authorization headers and password-bearing URLs.
This small environment is not a sandbox. `Options.wrap` supplies a sandbox when
given, with `{dir}` replaced by the checkout. Timeout handling kills the whole
process group because a test runner's children can otherwise outlive it.

A test command is instrumented for per-test reporting where supported; pytest
uses the environment instead. `run_tests` repeats the same instrumentation later.
`{probe}` in stored arguments denotes that run's probe folder. Canaries use
tracked repository files; logs go under the output folder's `logs` directory.
Install or build failure stops measurement before tests.

## Results and baselines

`Step.exit_code` is `None` for a timeout. `TestRun.tests` maps test IDs to passed,
failed or skipped, and is empty when no tests can be read. `TestRun.__test__` keeps
pytest from collecting the record as a test class. `Canary.noticed` is `None` when
a timeout prevents judgment; `Canary.tests` counts reported tests. Finding
severities are blocker (not ready until fixed), warning and info. Verdict states
are ready, ready_with_baseline, not_ready and not_measured.

A test that fails in every full run is set aside by name; a test that passes and
fails is flaky. Neither alone blocks onboarding. A run that dies early or skips
previously passing tests says nothing about their flakiness. A red or killed run
without named failing tests cannot be explained or set aside. When a check is
red, fallback candidates are measured to show what a narrower gate could give.
Without measurement, the state is not_measured unless detection already blocks.

Baselines belong to a machine: a test failing on macOS may pass on Linux. They
store the exact measured command. An old baseline is removed before onboarding
so it cannot outlive an attempt that fails to measure. Scratch paths are resolved
because test IDs are relative to the checkout. Later checks accept only already
failing or flaky tests; a new failure makes `CheckResult.ok` false.

For folders, reports default to `<repo>/.yose/onboard`; for URLs they default to
`./.yose/onboard/<name>`. Checks find `.yose/onboard/baseline.json` in the repository
or an ancestor because a slot can sit inside its repository. Check logs and probe
files use a temporary directory. Human reports put the verdict first, followed
by fixes and evidence; machine settings and the baseline accompany them.

These dataclasses are internal records. The verb interface publishes plain
result dictionaries, not schemas derived from these record docstrings.
