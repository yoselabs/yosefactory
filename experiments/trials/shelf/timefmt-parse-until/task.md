# timefmt: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/timefmt/` (source in `packages/timefmt/src`, tests in `packages/timefmt/tests`).

`timefmt` only formats; add the way back from text to a moment. `to_epoch(value)` normalises a value to epoch seconds: an int or float is epoch seconds, or epoch milliseconds when it is strictly above 1e11 (then divided by 1000); a string is an ISO-8601 time, where a trailing `Z` or an explicit offset is honoured and a time without an offset is local time. `parse_until(value, now)` resolves a deadline: `"+90m"`, `"+2h"`, `"+3d"` (a plus sign, whole digits, one lowercase unit `m`/`h`/`d`, surrounding whitespace allowed) mean that long after `now`; anything else is handled like `to_epoch`, and a numeric string such as `"1700000000"` or `"1700000000000"` reads as that number. Both return `None`, and never raise, for anything they cannot read: `None`, an empty or blank string, garbage, a malformed relative form (`"+5x"`, `"+h"`, `"+1.5h"`, `"+2H"`, `"+ 2h"`, `"90m"`), a bool, NaN or an infinity (as a number or as the strings `"nan"`, `"inf"`), a list or bytes. A plain `0` is a real epoch, not "nothing".

## Interface

In the package root `timefmt`: `to_epoch(value: object) -> float | None` and `parse_until(value: object, now: float) -> float | None` (`now` is epoch seconds).
