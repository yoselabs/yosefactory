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
