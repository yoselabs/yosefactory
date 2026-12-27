Ran: grep -rni slot src tests (no hits); `.venv/bin/python -c "import yosefactory.slots"` -> ModuleNotFoundError.
The task is a new feature (module yosefactory.slots does not exist), not a defect in existing behaviour. Any test
would fail with ImportError/collection error (rejected as proof) or need a fake assertion (e.g. find_spec is not None), which
would not reproduce a bug. No seam exists at which an assertion can go red for a bug reason.
Decision for a person: route this ticket to the direct/implement arm, not bugfix.
