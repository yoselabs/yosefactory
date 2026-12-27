# lean-wire: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/lean-wire/` (source in `packages/lean-wire/src`, tests in `packages/lean-wire/tests`).

`lean_wire.prune_dict` drops empty values from a whole dict, but the emptiness rule itself is private. A serializer that regroups some keys under a nested object, or exempts one field from the rule, cannot say "prune this dict", so callers have started to write their own emptiness test next to the import, and nothing keeps the two rules the same. Expose the rule as a public predicate of the package, and make sure `prune_dict` keeps exactly the keys for which the predicate is false. The rule does not change: `None`, `""`, `[]` and `{}` are empty; `0`, `False`, an empty tuple and an empty frozenset are not.

## Interface

`lean_wire.is_empty(value) -> bool`, importable from the package root (`from lean_wire import is_empty`).
