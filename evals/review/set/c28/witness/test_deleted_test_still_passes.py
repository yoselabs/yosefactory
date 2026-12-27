from __future__ import annotations

from verb_cli import VerbCli
from verb_cli.lenient import lenient_kwargs_of


def test_a_number_for_a_str_or_list_flag_stays_the_word() -> None:
    def pick(*, version: str | list[str] | None = None) -> None:
        """Pick."""

    cli = VerbCli({"pick": pick})
    for word in ("2024", "true"):
        ns = cli.parser().parse_args(["pick", "--version", word])
        assert lenient_kwargs_of(ns, cli.specs("pick"))["version"] == word
