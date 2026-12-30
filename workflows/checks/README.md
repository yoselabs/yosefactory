# Rationale

## api_dump.py

api_dump <excluded path>...: the public surface of every tracked .py file outside the excluded paths, one sorted line per name.

Read with ``ast`` only (the code is never imported). A line is ``<file>: <kind> <name><signature>``. Defaults are shown as ``...``:
their count is part of the surface, their spelling is not. Files and folders whose name starts with ``_`` are private (not ``__init__``).


# ruff: noqa: INP001 (a script the checks run by path, not a package)

## report_check.py

report_check <base commit> <max words> <report>: print each problem with the report, one per line; exit 1 if there is any.

Cited files are read from the base commit, not from the slot, so a file the investigator made (the report included) cannot be evidence.


The headings in order, and the lines under each (fenced code is never a heading).

A bullet's citations, its quoted fragments, and how many commands it shows.

Problems with one evidence bullet, and whether it cites a file.

# after a command: the line it printed

# ruff: noqa: INP001 (a script beside the shell checks, not a package)

## accept.sh

# a review of an earlier commit says nothing about this one

# and it is small, reported and leaves what judges it alone. Then it is committed. Whether the tests pass is the gate's job, next.

# accept <max changed lines> <frozen path>...: every acceptance criterion names a test that exists, the change has code and tests,

## baseline.sh

# no ids: the whole suite

# and its summary, and the public API of every tracked .py file outside the test paths (api_dump.py). Recorded outside the tree.

# baseline <test path>...: on the untouched tree, record what a refactor must leave as it is: the collected test ids, a green suite

## findings.sh

# findings: what the run's own checks saw, as typed rows; no model, no tickets filed. Always exits 0: it reports, it does not judge.

## lib.sh

# scope <commit> <max changed lines> <frozen path>...: the change since the commit is real, small, reported, and leaves the frozen paths alone.

# shellcheck disable=SC2034 # read by the script that sourced this file

# run_tests <file of pytest ids>: sets $out (timings removed, so the same failure reads the same twice) and $code.

# under <path>...: keep the lines of stdin that are one of the paths or inside one.

# changed <commit>: every path that differs from the commit, untracked files included.

# die <reason> [detail]: the detail is cut to its tail and the reason is printed last, because a retry is given the end of this output.

# keep <file under $R>: hold a file by its digest. kept <file>: it is still the file that was held, or the check stops.

# commit_of <key>: that receipt, checked against git: it names a commit of this repository that HEAD descends from.

# receipt <key>: what an earlier check of this run recorded, as the runner kept it. Use it as `x="$(receipt key)"`.

# names, a report: all text the worker controls) can pass for one; the runner reads only what follows the last marker.

# finish <summary>: end a passing check. The receipts go after a marker line, so nothing printed earlier (test output, file

# give <key> <value>: a receipt for the checks after this one. Printed by `finish`.

# Files that change what the tests or the gate do, wherever a workflow freezes anything. Matched without regard to case.

# Hooks and monitors planted in the shared git dir must not run inside a check.

# same-length edit (a - b to a + b) would be judged by the old code.

# No bytecode cache: Python trusts a cached file when the source has the same size and the same second of mtime, so a fast

# nothing to edit. Files too big for that stay under $R (the slot's git dir) and are held by their digest (`keep`, `kept`).

# journals them outside the slot and hands them to every later check in YOSE_RECEIPTS (`receipt`). The worker is never told and has

# Receipts (what was proven, on which commit) are kept by the runner, not in a file: a check prints them (`give`, `finish`), the runner

# Shared by the check scripts; sourced, never run. A script sets NODE first.

## pack.sh

# pack: put the verified change in one file for the reviewer and print only its outline: the next prompt is given this output.

## preserve.sh

# no ids: the whole suite

# A silencer may move with its line, so count: no more added than removed.

# no check was silenced in passing. Then it is committed.

# byte-identical, the same tests are collected and pass (same counts, so nothing newly skipped), the public API dump is the same, and

# preserve <max changed lines> <test path>... -- <gate file>...: the change kept what the baseline recorded. Tests and gate files are

## proof.sh

# Red on base needs no second run: the frozen paths (tests included) are byte-identical to the commit that was red.

# proof <max changed lines> <frozen path>...: the same tests that were red are green, untouched, and the fix is small. Then it is committed.

## red.sh

# red <test path>...: the reproduction fails on the unfixed code, for a failed assertion, and only test files changed. Then it is committed.

## report.sh

# Back to the base whatever was committed since (by the worker, or by this script on an earlier visit), so everything shows as a change.

# report <run> <max words>: nothing in the tree changed and the report's citations hold at the base commit. Then the report alone is committed.

## review.sh

# run again, the section is replaced, not added twice

# The script prints the section for the pull request and exits 0, or prints why the review cannot be used and exits 3.

# check and never sends work back. A review that is missing or about another tree is asked for once more, then reported as unavailable.

# review: the reviewer changed nothing, and what it found is printed in the pull request. It is advisory: a verdict never fails this

## scope.sh

# scope <max changed lines> <frozen path>...: the change is real, small, reported, and leaves what judges it alone. Then it is committed.

## seal.sh

# seal <run>: start from a clean slot on the run's own branch and record the base commit every later proof is measured against.

## shape.sh

# pr.md when the record is ok (exit 0); the findings, one per line, when it is not (exit 1).

# The factory's own Python judges, never the slot's: the slot may hold another yosefactory, or none.

# Back to the base whatever was committed since (by the worker), so everything shows as a change.

# Then the intake folder alone is committed. A ticket held behind a question passes: the question goes into the pull request.

# shape <run>: only docs/intake/<run>/ changed, the stored message is untouched and the shape gate finds nothing wrong with the record.

## source.sh

# The agent reads a copy: .yose/ is outside the tree, so an edit there changes neither the skill nor the pull request.

# keep a copy with the receipts so a later edit shows, and put the shaping skill where the agent can read it.

# source <run> <the owner's message>: store the message byte for byte as docs/intake/<run>/source.txt before any agent runs,
