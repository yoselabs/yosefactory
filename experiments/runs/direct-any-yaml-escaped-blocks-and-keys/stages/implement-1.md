# Keep escaped breaks lossless in blocks, keys and flow lines

## Outcome and proof
- Block scalars with LS/PS keep value, anchor, alias and header comment through merge3_text/merge_text: tests in test_escaped_blocks_and_keys.py.
- append_item and flow_lines handle long, newline and NEL/CR/LS/PS keys on one line: same test file.
- Surrogate text stays plain ruamel: checked against an unmodified ruamel writer in a scratch script.

## What and why
- emitter.py: `_needs_escape` ignores text with a lone surrogate; a quoted folded block drops ruamel's `\a` fold markers; the block header comment is written after the quoted scalar; new `InlineKeyEmitter` writes top-level keys on one line.
- write.py: merge_text puts back the document's own block node when its value is unchanged (keeps anchor/alias).
- append.py: `_key_text`/`_find_key` write a key raw when it loads back, as one escaped line when it holds a break, and find explicit keys.
- flow.py: uses InlineKeyEmitter.

## Proof
- pytest packages/any-yaml packages/yaml-merge: 170 passed
- ruff check, ruff format, pyright on touched files: clean

## Not verified
- Full gate not run; mypy not run (pyright used).

## Noticed, not changed
- nothing
