#!/usr/bin/env bats
# workflows/checks/lib.sh: the shared helpers of the check scripts. Run in a throwaway git repo, with `uv` stubbed.

setup() {
    # A git hook exports GIT_DIR and friends; without this every git call below would write into that repository.
    while read -r var; do unset "$var"; done < <(git rev-parse --local-env-vars)
    LIB="$BATS_TEST_DIRNAME/../../workflows/checks/lib.sh"
    export PATH="$BATS_TEST_DIRNAME/stubs:$PATH"
    cd "$BATS_TEST_TMPDIR" || return 1
    git init -q -b main .
    git config user.email t@example.test
    git config user.name t
    echo one >a.txt
    git add a.txt
    git commit -q -m first
}

# Runs a bash snippet with lib.sh sourced as the check `demo`.
lib() { NODE=demo bash -c ". '$LIB'; $1"; }

@test "finish prints the receipts after one marker line, then the summary" {
    run lib 'give base abc; give verified def; finish "all good"'
    [ "$status" -eq 0 ]
    [ "${lines[0]}" = "--- receipts ---" ]
    [ "${lines[1]}" = $'receipt\tbase\tabc' ]
    [ "${lines[2]}" = $'receipt\tverified\tdef' ]
    [ "${lines[3]}" = "all good" ]
}

@test "receipt reads what the runner handed over and refuses what it did not" {
    export YOSE_RECEIPTS='{"base": "c0ffee"}'
    run lib 'receipt base'
    [ "$status" -eq 0 ]
    [ "$output" = "c0ffee" ]
    run lib 'receipt missing'
    [ "$status" -ne 0 ]
    [[ "$output" == *"no receipt 'missing'"* ]]
}

@test "note appends a ledger line named for the check" {
    run lib "note pass deadbeef; cat \"\$R/ledger.tsv\""
    [ "$status" -eq 0 ]
    [ "$output" = $'demo\tpass\tdeadbeef' ]
}

@test "die ends the check with its message" {
    run lib 'die "the sky fell"'
    [ "$status" -ne 0 ]
    [[ "$output" == *"the sky fell"* ]]
}

@test "changed lists edited and untracked files, once each" {
    echo two >>a.txt
    echo new >b.txt
    run lib 'changed HEAD'
    [ "$status" -eq 0 ]
    [ "$output" = $'a.txt\nb.txt' ]
}

@test "under keeps the paths that are one of the given or inside one" {
    run bash -c "printf 'src/x.py\nsrc/deep/y.py\ndocs/z.md\nsrcx\n' | NODE=demo bash -c \". '$LIB'; under src\""
    [ "$status" -eq 0 ]
    [ "$output" = $'src/x.py\nsrc/deep/y.py' ]
}

@test "run_tests sets out and code, and takes the timings out of the output" {
    printf 'tests/test_a.py::test_a\n' >ids.txt
    run lib "STUB_PYTEST_OUT=\"1 failed in 0.52s\" STUB_PYTEST_CODE=1 run_tests ids.txt; echo \"\$code|\$out\""
    [ "$status" -eq 0 ]
    [ "$output" = "1|1 failed" ]
}

@test "seal uses the factory's existing exclude and leaves it unchanged" {
    printf '.yose/\n' >> .git/info/exclude
    cp .git/info/exclude before-exclude
    # Keep this comparison data out of seal's clean-tree check.
    mv before-exclude "$BATS_TEST_TMPDIR/../exclude-$BATS_TEST_NUMBER"
    run bash "$BATS_TEST_DIRNAME/../../workflows/checks/seal.sh" shell-test
    [ "$status" -eq 0 ]
    cmp .git/info/exclude "$BATS_TEST_TMPDIR/../exclude-$BATS_TEST_NUMBER"
    [ "$(git branch --show-current)" = yose/shell-test ]
}

@test "scope refuses a changed tool setting in pyproject.toml and allows a dependency change" {
    printf '[project]\ndependencies = []\n\n[tool.codespell]\nskip = "x"\n' >pyproject.toml
    git add pyproject.toml
    git commit -q -m pyproject
    mkdir -p .yose
    echo report >.yose/pr.md
    printf '[project]\ndependencies = ["a"]\n\n[tool.codespell]\nskip = "x"\n' >pyproject.toml
    run lib 'scope HEAD 400 justfile'
    [ "$status" -eq 0 ]
    printf '[project]\ndependencies = ["a"]\n\n[tool.codespell]\nskip = "x"\nignore-words-list = "atleast"\n' >pyproject.toml
    run lib 'scope HEAD 400 justfile'
    [ "$status" -ne 0 ]
    [[ "$output" == *"[tool.codespell]"* ]]
}
