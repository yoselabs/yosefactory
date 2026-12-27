# rendered by `blueprint gate render` sha256=d3cbcc175d95936e: never edit
# Rendered by `blueprint gate render` -- never edit; a recipe of the same name in the repo's justfile replaces it only through a declared override (gate.recipe-shadowing).
# The shell stack: every tracked shell script passes shellcheck (pinned in .config/mise.toml), at its default severity.

[arg('scope', pattern='changed|all')]
[group('gate')]
[script]
scripts scope="changed":
    command -v shellcheck >/dev/null || { echo "scripts: shellcheck is not installed -- run just tools" >&2; exit 2; }
    list=$(mktemp); trap 'rm -f "$list"' EXIT
    uv run python -m gate_runner changed --scope '{{ scope }}' --config .shellcheckrc '*.sh' > "$list"
    [ -s "$list" ] || { echo "skipped scripts: no shell script changed"; exit 0; }
    xargs -0 shellcheck < "$list"
