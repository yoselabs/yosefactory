# any-clock: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/any-clock/` (source in `packages/any-clock/src`, tests in `packages/any-clock/tests`).

`any_clock.PhaseClock` takes an `elapsed` argument (seconds already spent, used when a clock is restored) and is meant to refuse a value that is not a usable number of seconds: a negative value and NaN both raise `ValueError` with a message that names `elapsed`. An infinite value is accepted today, after which every total and `wall()` are infinite and the documented invariant that the phase totals add up to the wall time means nothing. Make an infinite `elapsed` be refused in the same way as the other bad values; valid values keep working as before.
