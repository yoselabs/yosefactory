Callers of `llm_wobble.parse_with_policy` cannot say that a field is genuinely optional. Declaring it with the DEFAULT tolerance substitutes the default, but logs an `llm_wobble` warning and lists the field in `recovered_fields` on every healthy call, so the log key fires all the time and detects nothing. Add a tolerance for 'absent is normal': an absent (or null) field gets `policy.default` like DEFAULT does, but no wobble event is logged and the field is not reported as recovered; a value that is present is never overwritten. The existing tolerances keep their exact behaviour.

## Interface

- New enum member `llm_wobble.WobbleTolerance.OPTIONAL`, used as `WobblePolicy(WobbleTolerance.OPTIONAL, default=...)` in the `policies` mapping of `parse_with_policy`.
