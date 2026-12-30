#!/usr/bin/env bats
# workflows/checks/findings.sh: what the run's ledger says went wrong, as `finding` lines. Run in a throwaway git repo.

setup() {
    # A git hook exports GIT_DIR and friends; without this every git call below would write into that repository.
    while read -r var; do unset "$var"; done < <(git rev-parse --local-env-vars)
    SCRIPT="$BATS_TEST_DIRNAME/../../workflows/checks/findings.sh"
    cd "$BATS_TEST_TMPDIR" || return 1
    git init -q -b main .
    LEDGER="$(git rev-parse --absolute-git-dir)/yose/ledger.tsv"
    mkdir -p "$(dirname "$LEDGER")"
}

@test "no ledger: one finding says the run stopped before its first check" {
    run bash "$SCRIPT"
    [ "$status" -eq 0 ]
    [ "$output" = $'finding\tno-receipts\tthe run stopped before its first check' ]
}

@test "a check that failed twice is a repeated failure, with its last reason" {
    printf 'gate\tfail\tred 1\ngate\tfail\tred 2\npublish\tpass\tabc\n' >"$LEDGER"
    run bash "$SCRIPT"
    [ "$status" -eq 0 ]
    [[ "$output" == *$'finding\trepeated-failure\tgate failed 2 times; last: red 2'* ]]
    [[ "$output" != *not-published* ]]
}

@test "a run that never published says which check passed last" {
    printf 'seal\tpass\tabc\nred\tpass\tdef\n' >"$LEDGER"
    run bash "$SCRIPT"
    [ "$status" -eq 0 ]
    [ "$output" = $'finding\tnot-published\tthe last check to pass was red' ]
}

@test "a clean published run has no findings" {
    printf 'seal\tpass\tabc\npublish\tpass\tdef\n' >"$LEDGER"
    run bash "$SCRIPT"
    [ "$status" -eq 0 ]
    [ "$output" = "no findings" ]
}
