# Guard page-tsv envelope encoding and union row columns

## Outcome and proof
Envelope fields stay absent/pass-through/plain as specified and columns are the union of row keys; proved by tests/test_envelope_guards.py (4 of 5 fail without the change).

## What and why
- render.py `encode_envelope`: skip absent fields; pass str through with `_<name>_format`; leave fields with non-model/dict rows as plain JSON.
- render.py `_derive_columns`: union of dict row keys, first-seen; model first row keeps declared order.
- page.py `_item_columns` fallback: union of every item's dump keys.

## Proof
- pytest packages/page-tsv/tests: 22 passed
- ruff check / format --check: clean

## Not verified
Non-list non-str present values (e.g. None) keep the old empty-table behaviour. ty and the full gate not run.

## Noticed, not changed
nothing
