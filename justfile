import '.config/blueprint/node.just'
import '.config/blueprint/shell.just'

import '.config/blueprint/guards.just'

# The gate runner is just (ADR 0023), pinned as the `rust-just` dev dependency: `uv run just check`.
set shell := ["bash", "-euo", "pipefail", "-c"]

set allow-duplicate-recipes
import '.config/blueprint/base.just'
import '.config/blueprint/python.just'

# The factory, in the foreground: the loop and the UI server. Ctrl-C stops it cleanly; its runs resume at the next start.
run *args:
    uv run python -m yosefactory.loop run --repo . {{ args }}

# Shell scripts are formatted the way .editorconfig says (shfmt, exit 1 and a diff when not). `scripts` (shellcheck) is rendered above.
[group('gate')]
shfmt:
    command -v shfmt >/dev/null || { echo "shfmt: not installed -- run just tools" >&2; exit 2; }
    shfmt -d $(git ls-files '*.sh')

# The check scripts' own tests: bats, with every outside program a stub on PATH (tests/shell/stubs).
[group('gate')]
shell-test:
    command -v bats >/dev/null || { echo "shell-test: bats is not installed -- run just tools" >&2; exit 2; }
    bats tests/shell

# The shell checks join the gate through its extension point.
[private]
check-extra: shfmt shell-test
    @:
