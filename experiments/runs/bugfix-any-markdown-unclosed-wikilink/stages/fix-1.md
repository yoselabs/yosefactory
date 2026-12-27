Cause: WIKILINK_RE anchor/display classes allowed '[[' so unclosed opener swallowed next link. Fix: negative lookahead for '[[' in both groups (__init__.py:51). 93 passed.
