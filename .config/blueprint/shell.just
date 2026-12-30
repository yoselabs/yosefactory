# rendered by `blueprint gate render` sha256=b1b5ba0b05a5732c: never edit
# Rendered by `blueprint gate render` -- never edit; a recipe of the same name in the repo's justfile replaces it only through a declared override (gate.recipe-shadowing).
# The shell stack: every shell file (an ending or a shebang line, hidden folders included) passes shellcheck (pinned in
# .config/mise.toml), at its default severity (`blueprint gate shellcheck`).

[arg('scope', pattern='changed|all')]
[group('gate')]
scripts scope="changed":
    uv run blueprint gate shellcheck --scope '{{ scope }}'
