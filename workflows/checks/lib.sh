# shellcheck shell=bash

set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null GIT_CONFIG_KEY_1=core.fsmonitor GIT_CONFIG_VALUE_1=false

ALWAYS_FROZEN=(conftest.py pytest.ini tox.ini setup.cfg sitecustomize.py usercustomize.py uv.toml ruff.toml .ruff.toml)
R="$(git rev-parse --absolute-git-dir)/yose"

GIVEN=()

give() { GIVEN+=("$1"$'\t'"$2"); }

finish() {
    printf -- '--- receipts ---\n'
    [ "${#GIVEN[@]}" -eq 0 ] || printf 'receipt\t%s\n' "${GIVEN[@]}"
    printf '%s\n' "$1"
    exit 0
}

_receipt() { python3 -c 'import json, os, sys
value = json.loads(os.environ.get("YOSE_RECEIPTS") or "{}").get(sys.argv[1])
sys.exit(1) if value is None else print(value)' "$1"; }

receipt() {
    _receipt "$1" && return
    note fail "no receipt $1"
    echo "$NODE: no receipt '$1': the check that records it has not passed in this run (checks only work inside yose run)" >&2
    exit 1
}

has_receipt() { _receipt "$1" >/dev/null; }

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

keep() { give "$1" "$(sha256sum "$R/$1" | cut -d' ' -f1)"; }
kept() {
    [ -f "$R/$1" ] && [ "$(sha256sum "$R/$1" | cut -d' ' -f1)" = "$(receipt "$1")" ] ||
        die "$1, recorded by an earlier check, is missing or was changed since; nothing can be judged against it"
}

note() { mkdir -p "$R" && printf '%s\t%s\t%s\n' "$NODE" "$1" "$2" >>"$R/ledger.tsv"; }

die() {
    note fail "$1"
    [ -z "${2:-}" ] || printf '%s\n' "$2" | tail -n 60 | tail -c 3000
    printf '%s: %s\n' "$NODE" "$1"
    exit 1
}

changed() { {
    git diff --name-only "$1"
    git ls-files --others --exclude-standard
} | sort -u; }

under() {
    local pattern
    pattern="$(printf '%s\n' "$@" | sed -e 's:/*$::' -e 's/[.[\*^$]/\\&/g' | paste -sd'|' -)"
    grep -iE "^(${pattern})(/|$)" || true
}

run_tests() {
    local wanted
    mapfile -t wanted < <(grep -v '^[[:space:]]*$' "$1")
    set +e
    out="$(uv run pytest -q -p no:cacheprovider -- "${wanted[@]}" 2>&1)"
    export code=$?
    set -e
    out="$(printf '%s\n' "$out" | sed -E 's/ in [0-9.]+s( \([0-9:]+\))?//')"
}

scope() {
    local ref="$1" max="$2" touched lines
    shift 2
    touched="$(changed "$ref" | under "$@" "${ALWAYS_FROZEN[@]}")"
    [ -z "$touched" ] || die "these paths are frozen (they judge the work); put them back as they were" "$touched"
    touched="$(python3 "$(dirname "${BASH_SOURCE[0]}")/tool_settings.py" "$ref")" ||
        die "tool settings judge the work (checks, linters, spelling, tests); put them back as they were" "$touched"
    [ -n "$(changed "$ref")" ] || die "nothing was changed"
    [ -s .yose/pr.md ] || die "no report: write .yose/pr.md as the prompt says"
    git add -A
    lines="$(git diff --cached --numstat "$ref" | awk '{n += $1 + $2} END {print n + 0}')"
    [ "$lines" -le "$max" ] || die "the change is $lines lines, over the limit of $max; make it smaller or say in the report why the task needs more"
}

title() { head -n 1 .yose/pr.md | sed -E 's/^#+ *//' | cut -c1-72; }
