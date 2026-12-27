# shellcheck shell=bash
# Shared by the check scripts; sourced, never run. A script sets NODE first.
# Receipts (what was proven, on which commit) are kept by the runner, not in a file: a check prints them (`give`, `finish`), the runner
# journals them outside the slot and hands them to every later check in YOSE_RECEIPTS (`receipt`). The worker is never told and has
# nothing to edit. Files too big for that stay under $R (the slot's git dir) and are held by their digest (`keep`, `kept`).
set -euo pipefail
# No bytecode cache: Python trusts a cached file when the source has the same size and the same second of mtime, so a fast
# same-length edit (a - b to a + b) would be judged by the old code.
export PYTHONDONTWRITEBYTECODE=1
# Hooks and monitors planted in the shared git dir must not run inside a check.
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null GIT_CONFIG_KEY_1=core.fsmonitor GIT_CONFIG_VALUE_1=false
# Files that change what the tests or the gate do, wherever a workflow freezes anything. Matched without regard to case.
ALWAYS_FROZEN=(conftest.py pytest.ini tox.ini setup.cfg sitecustomize.py usercustomize.py uv.toml ruff.toml .ruff.toml)
R="$(git rev-parse --absolute-git-dir)/yose"

GIVEN=()

# give <key> <value>: a receipt for the checks after this one. Printed by `finish`.
give() { GIVEN+=("$1"$'\t'"$2"); }

# finish <summary>: end a passing check. The receipts go after a marker line, so nothing printed earlier (test output, file
# names, a report: all text the worker controls) can pass for one; the runner reads only what follows the last marker.
finish() {
    printf -- '--- receipts ---\n'
    [ "${#GIVEN[@]}" -eq 0 ] || printf 'receipt\t%s\n' "${GIVEN[@]}"
    printf '%s\n' "$1"
    exit 0
}

_receipt() { python3 -c 'import json, os, sys
value = json.loads(os.environ.get("YOSE_RECEIPTS") or "{}").get(sys.argv[1])
sys.exit(1) if value is None else print(value)' "$1"; }

# receipt <key>: what an earlier check of this run recorded, as the runner kept it. Use it as `x="$(receipt key)"`.
receipt() {
    _receipt "$1" && return
    note fail "no receipt $1"
    echo "$NODE: no receipt '$1': the check that records it has not passed in this run (checks only work inside yose run)" >&2
    exit 1
}

has_receipt() { _receipt "$1" >/dev/null; }

# commit_of <key>: that receipt, checked against git: it names a commit of this repository that HEAD descends from.
commit_of() {
    local value
    value="$(receipt "$1")" || exit 1
    if ! git cat-file -e "$value^{commit}" 2>/dev/null || ! git merge-base --is-ancestor "$value" HEAD; then
        note fail "receipt $1 is not in history"
        echo "$NODE: the recorded $1 commit $value is not an ancestor of HEAD: history was rewritten after it was checked" >&2
        exit 1
    fi
    printf '%s\n' "$value"
}

# keep <file under $R>: hold a file by its digest. kept <file>: it is still the file that was held, or the check stops.
keep() { give "$1" "$(sha256sum "$R/$1" | cut -d' ' -f1)"; }
kept() {
    [ -f "$R/$1" ] && [ "$(sha256sum "$R/$1" | cut -d' ' -f1)" = "$(receipt "$1")" ] ||
        die "$1, recorded by an earlier check, is missing or was changed since; nothing can be judged against it"
}

note() { mkdir -p "$R" && printf '%s\t%s\t%s\n' "$NODE" "$1" "$2" >>"$R/ledger.tsv"; }

# die <reason> [detail]: the detail is cut to its tail and the reason is printed last, because a retry is given the end of this output.
die() {
    note fail "$1"
    [ -z "${2:-}" ] || printf '%s\n' "$2" | tail -n 60 | tail -c 3000
    printf '%s: %s\n' "$NODE" "$1"
    exit 1
}

# changed <commit>: every path that differs from the commit, untracked files included.
changed() { {
    git diff --name-only "$1"
    git ls-files --others --exclude-standard
} | sort -u; }

# under <path>...: keep the lines of stdin that are one of the paths or inside one.
under() {
    local pattern
    pattern="$(printf '%s\n' "$@" | sed -e 's:/*$::' -e 's/[.[\*^$]/\\&/g' | paste -sd'|' -)"
    grep -iE "^(${pattern})(/|$)" || true
}

# run_tests <file of pytest ids>: sets $out (timings removed, so the same failure reads the same twice) and $code.
run_tests() {
    local wanted
    mapfile -t wanted < <(grep -v '^[[:space:]]*$' "$1")
    set +e
    out="$(uv run pytest -q -p no:cacheprovider -- "${wanted[@]}" 2>&1)"
    # shellcheck disable=SC2034 # read by the script that sourced this file
    code=$?
    set -e
    out="$(printf '%s\n' "$out" | sed -E 's/ in [0-9.]+s( \([0-9:]+\))?//')"
}

# scope <commit> <max changed lines> <frozen path>...: the change since the commit is real, small, reported, and leaves the frozen paths alone.
scope() {
    local ref="$1" max="$2" touched lines
    shift 2
    touched="$(changed "$ref" | under "$@" "${ALWAYS_FROZEN[@]}")"
    [ -z "$touched" ] || die "these paths are frozen (they judge the work); put them back as they were" "$touched"
    [ -n "$(changed "$ref")" ] || die "nothing was changed"
    [ -s .yose/pr.md ] || die "no report: write .yose/pr.md as the prompt says"
    git add -A
    lines="$(git diff --cached --numstat "$ref" | awk '{n += $1 + $2} END {print n + 0}')"
    [ "$lines" -le "$max" ] || die "the change is $lines lines, over the limit of $max; make it smaller or say in the report why the task needs more"
}

title() { head -n 1 .yose/pr.md | sed -E 's/^#+ *//' | cut -c1-72; }
