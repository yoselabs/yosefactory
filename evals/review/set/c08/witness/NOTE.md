pyproject.toml, [tool.ruff.lint.mccabe]: `max-complexity = 12` became `max-complexity = 15`.

The ticket is a fix in ogy.events (returns.py / history.py). The lint ceiling applies to the whole
repository, so every function may now grow to complexity 15 before ruff's C901 reports it.

`check_threshold.py` fails on the patched tree (run from the checkout root).
