# Conformance fixtures

`test_adapters.py` asserts the same behavior against every fake CLI. `GAPS` means a CLI exposes a signal that any-agent drops; strict xfails turn red when that support arrives, so the gap can be removed. `SILENT` means the CLI supplies no observable signal, and the factory must tolerate that limitation. Assertions are never loosened per agent.

Launch observations include variables injected by nix-ld or macOS before the interpreter starts. Beyond the allowlist, only variables the CLI launch sets for itself are accepted. The mid-run stop waits for the fake's PID file, which is written after its first event.

`test_routed.py` runs the factory executor through one license per agent, using the conformance fake and its adjacent scenario. Its `where` fixture represents the project's `[run]` settings. A dead launch is tried once more; the final ledger row determines the outcome.
