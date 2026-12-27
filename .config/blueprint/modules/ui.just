# rendered by `blueprint gate render` sha256=10adfc2e94259540: never edit
# Rendered by `blueprint gate render` -- never edit. The body of the `ui` module: `ui/mod.just` imports it and holds the
# repo's own recipes for the folder (a recipe of the same name there replaces one here only through a declared override).
# The node stack: each step runs the tool whose config the folder commits (Biome, tsc, knip, dependency-cruiser,
# vitest), after one locked install. A module recipe runs in its folder.

set script-interpreter := ['bash', '-euo', 'pipefail']

# The node packages, installed once from the frozen lockfile. The gate starts every step at once and each needs them, so a
# fresh clone would run several installs into one folder: the first takes a lock (mkdir is atomic; macOS has no flock) holding its
# pid, the rest wait for it, then find the packages there. The lock is an absolute path, released on any exit; one whose owner is dead
# is reclaimed; a wait longer than BLUEPRINT_INSTALL_WAIT seconds (default 600) fails naming the lock and its holder;
# after BLUEPRINT_INSTALL_NOTICE seconds (default 10) it says it waits.
[private]
[script]
install:
    root="$PWD"
    lock="$root/.node-install.lock"
    [ -d "$root/node_modules" ] && exit 0
    limit="${BLUEPRINT_INSTALL_WAIT:-600}"
    waited=0
    until mkdir "$lock" 2>/dev/null; do
        holder="$(cat "$lock/pid" 2>/dev/null || true)"
        if [ -n "$holder" ] && ! kill -0 "$holder" 2>/dev/null; then
            echo "install: reclaiming $lock, its holder pid $holder is dead" >&2
            rm -rf "$lock"
            continue
        fi
        if [ "$waited" -ge "$limit" ]; then
            echo "install: waited ${limit}s for $lock, held by pid ${holder:-unknown}; delete it if no install runs" >&2
            exit 1
        fi
        if [ "$waited" -eq "${BLUEPRINT_INSTALL_NOTICE:-10}" ]; then
            echo "install: waiting for $lock, held by pid ${holder:-unknown}; fails after ${limit}s" >&2
        fi
        waited=$((waited + 1))
        sleep 1
    done
    trap 'rm -rf "$lock"' EXIT
    echo "$$" > "$lock/pid"
    [ -d "$root/node_modules" ] || pnpm install --frozen-lockfile

# No locked dependency has a known vulnerability at or above the floor, except those .config/dep-audit/node.toml allows.
[group('gate')]
dep-audit:
    uv run python -I -m blueprint.node_audit --repo ..
