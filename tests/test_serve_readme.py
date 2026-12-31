from __future__ import annotations

from pathlib import Path

import pytest

README = Path(__file__).resolve().parents[1] / "src" / "yosefactory" / "serve" / "README.md"


@pytest.fixture(scope="module")
def section() -> str:
    _, found, rest = README.read_text(encoding="utf-8").partition("\n## costFlag\n")
    assert found, "the serve README has no costFlag section"
    return " ".join(rest.split("\n## ")[0].split())


@pytest.mark.parametrize(
    "statement",
    [
        "`spent`",
        "`usual`",
        "`isMinimum`",
        "An ended run's flag can still change",
        "run event files are deleted, moved or edited by hand",
        "a release changes the limits",
        "once when a run is first shown as interrupted",
    ],
)
def test_the_cost_flag_section_says(section: str, statement: str) -> None:
    assert statement in section
