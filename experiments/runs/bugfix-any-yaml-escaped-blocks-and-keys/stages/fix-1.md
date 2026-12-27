# Keep escaped block scalars and keys on one lossless line

## Cause
emitter.py: block scalars holding NEL/CR/LS/PS were forced to double quotes, dropping the header comment and leaving ruamel's BEL fold marks in folded text; mapping keys of 128+ characters or holding LF became explicit `? key`; append.py keyed everything on `dump`'s rendering.

## Fix
Header comment moves to a trailing comment, fold marks removed, surrogate text left to ruamel (emitter.py); one-line-key emitter for flow_lines and append (emitter.py, flow.py); merge_text reuses equal escaped nodes so anchors/aliases survive (write.py); append_item writes raw keys that read back, escaped keys on one line, handles explicit keys (append.py).

## Proof
see run

## Not verified
Full gate; lone surrogates inside append_item items.

## Noticed, not changed
nothing
