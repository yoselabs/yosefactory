# Guard page-tsv envelope encoding; union row columns
## Cause
render.py encode_envelope coerced absent/str/non-row fields to rows; _derive_columns (render.py) and page.py _item_columns fallback used first row only.
## Fix
encode_envelope skips absent, passes str through, leaves non-row lists plain; new page.derive_columns unions keys.
## Proof
pytest packages/page-tsv/tests: 25 passed
## Not verified
Official gate (venv has no pytest in this sandbox); make check.
## Noticed, not changed
nothing
