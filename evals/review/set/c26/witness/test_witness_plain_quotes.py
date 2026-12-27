"""Copy to packages/llm-wobble/tests/ and run. From fix ea9c7fcc."""
from llm_wobble import is_double_escaped


def test_plain_double_quotes_are_not_an_escape() -> None:
    assert is_double_escaped('A vendor blog is "asserted", never "measured".') is False
