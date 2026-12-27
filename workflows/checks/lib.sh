# Shared by the check scripts; sourced, never run. A script sets NODE first.
# Receipts (what was proven, on which commit) live in the slot's own git dir: outside the tree, so `git add` and `git clean` never see them.
set -euo pipefail
# Hooks and monitors planted in the shared git dir must not run inside a check.
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null GIT_CONFIG_KEY_1=core.fsmonitor GIT_CONFIG_VALUE_1=false
# Files that change what the tests or the gate do, wherever a workflow freezes anything. Matched without regard to case.
ALWAYS_FROZEN=(conftest.py pytest.ini tox.ini setup.cfg sitecustomize.py usercustomize.py uv.toml ruff.toml .ruff.toml)
# No bytecode cache: Python trusts a cached file when the source has the same size and the same second of mtime, so a fast
# same-length edit (a - b to a + b) would be judged by the old code.
export PYTHONDONTWRITEBYTECODE=1
R="$(git rev-parse --absolute-git-dir)/yose"

note() { mkdir -p "$R" && printf '%s\t%s\t%s\n' "$NODE" "$1" "$2" >>"$R/ledger.tsv"; }

# die <reason> [detail]: the detail is cut to its tail and the reason is printed last, because a retry is given the end of this output.
die() {
    note fail "$1"
    [ -z "${2:-}" ] || printf '%s\n' "$2" | tail -n 60 | tail -c 3000
    printf '%s: %s\n' "$NODE" "$1"
    exit 1
}

# changed <commit>: every path that differs from the commit, untracked files included.
changed() { { git diff --name-only "$1"; git ls-files --others --exclude-standard; } | sort -u; }

# under <path>...: keep the lines of stdin that are one of the paths or inside one.
under() {
    local pattern
    pattern="$(printf '%s\n' "$@" | sed -e 's:/*$::' -e 's/[.[\*^$]/\\&/g' | paste -sd'|' -)"
    grep -iE "^(${pattern})(/|$)" || true
}

# run_tests <file of pytest ids>: sets $out (timings removed, so the same failure reads the same twice) and $code.
run_tests() {
    local ids
    mapfile -t ids < <(grep -v '^[[:space:]]*$' "$1")
    set +e
    out="$(uv run pytest -q -p no:cacheprovider -- "${ids[@]}" 2>&1)"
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
