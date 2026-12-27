`verb_cli.flags_of(fn, *, choices=False)` takes a boolean that switches it between two behaviours, which this repo's rules do not allow (a bool-mode parameter). Split it into two functions: `flags_of(fn)` always keeps a `Literal` or `Enum` parameter as one JSON flag, and a new public `choice_flags_of(fn)` does what `choices=True` did, turning a `Literal` or an `Enum` of one value type into argparse choices. Remove the `choices` parameter, move the internal callers over (a `VerbCli` must keep offering choices), and export the new name.

## Interface

- New public function `verb_cli.choice_flags_of(fn) -> list[FlagSpec]`, importable as `from verb_cli import choice_flags_of`.
- `verb_cli.flags_of(fn) -> list[FlagSpec]` no longer takes a `choices` keyword.
