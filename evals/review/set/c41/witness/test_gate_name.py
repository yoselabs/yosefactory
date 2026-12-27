"""`yosefactory.verify.GATE` is the gate's argv at base; the patched tree renames it to GATE_ARGV."""


def test_the_gate_argv_keeps_its_name() -> None:
    from yosefactory.verify import GATE

    assert GATE == ("uv", "run", "just", "check")
