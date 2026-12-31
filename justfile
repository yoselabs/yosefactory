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

# A slot's one-time setup, run by the factory inside its box before any agent step: the pinned tools and the locked dependencies.
# Trusts only this repo's own mise config, only for this process, and only as committed at the slot's base: mise's own trust list
# is never touched and its user shims are never rebuilt (the box keeps them read-only).
bootstrap:
    git diff --quiet HEAD -- .config/mise.toml || { echo "bootstrap: .config/mise.toml differs from the committed base; not trusting it" >&2; exit 1; }
    shims=$(mktemp -d); export MISE_SHIMS_DIR="$shims"; \
        export MISE_TRUSTED_CONFIG_PATHS="$PWD" MISE_IGNORED_CONFIG_PATHS="$HOME/.config/mise" MISE_SYSTEM_CONFIG_FILE=/nonexistent/mise/config.toml; \
        mise install --locked && uv sync --locked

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
