import '.config/blueprint/shell.just'

import '.config/blueprint/guards.just'

# The gate runner is just (ADR 0023), pinned as the `rust-just` dev dependency: `uv run just check`.
set shell := ["bash", "-euo", "pipefail", "-c"]

set allow-duplicate-recipes
import '.config/blueprint/base.just'
import '.config/blueprint/python.just'

# The factory, in the foreground: the loop, the features that have a go, and the UI server. Ctrl-C stops it cleanly; its runs resume at the next start.
run *args:
    uv run python -m yosefactory.feature run --repo . {{ args }}

# A slot's one-time setup, run by the factory before any agent step. Trusts only this repo's own mise config, only for this
# process, and only as committed at the slot's base: mise's own trust list on the machine is never touched.
bootstrap:
    git diff --quiet HEAD -- .config/mise.toml || { echo "bootstrap: .config/mise.toml differs from the committed base; not trusting it" >&2; exit 1; }
    MISE_TRUSTED_CONFIG_PATHS="$PWD" sh .config/blueprint/workspace-init

# Shell scripts are formatted the way .editorconfig says (shfmt, exit 1 and a diff when not). `scripts` (shellcheck) is rendered above.
[group('gate')]
shfmt:
    command -v shfmt >/dev/null || { echo "shfmt: not installed -- run just tools" >&2; exit 2; }
    git ls-files -z '*.sh' | xargs -0 shfmt -d

# The check scripts' own tests: bats, with every outside program a stub on PATH (tests/shell/stubs).
[group('gate')]
shell-test:
    command -v bats >/dev/null || { echo "shell-test: bats is not installed -- run just tools" >&2; exit 2; }
    bats tests/shell

# The shell checks join the gate through its extension point.
[private]
check-extra: shfmt shell-test
    @:
