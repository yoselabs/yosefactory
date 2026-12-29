# Make http-fetch breaker count transport failures

## Outcome and proof
Breaker must see timeouts/connection errors as failures, not served responses; proven by new tests in test_http_fetch.py.

## What and why
fetch.py `_through_breaker`/`_TransportFailure`: a status_code==0 outcome is raised inside `async with breaker`, then caught and returned as the outcome (also when the breaker suppresses it).

## Proof
pytest packages/http-fetch/tests: 41 passed; ruff check/format clean.

## Not verified
ty not available; 5xx (served) not counted as failure.

## Noticed, not changed
nothing
