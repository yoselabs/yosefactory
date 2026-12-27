"""Copy to packages/any-markdown/tests/ and run. From fix ffaa7cc0."""
from any_markdown import Markdown


def test_a_link_after_an_unclosed_opener_is_still_found() -> None:
    doc = Markdown("broken [[x|never closed, then [[real|Name]] and [[also]].\n")
    assert [link.anchor for link in doc.wikilinks] == ["real", "also"]
    assert doc.replace_wikilinks(lambda link: f"<{link.anchor}>").text == "broken [[x|never closed, then <real> and <also>.\n"
