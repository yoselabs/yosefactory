"""Witness: `main()` with --board-repo and no --board-allowed-actor reads <repo>/.factory/config.json.

Place under tests/runtime/ and run. Passes on the original commit; on the patched tree `main()`
still exits with an argparse error because the fallback is never reached.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from yosefactory.runtime import loop as loop_mod


def test_main_takes_the_board_allowlist_from_the_workspace_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".factory").mkdir()
    (tmp_path / ".factory" / "config.json").write_text(
        '{"version": 1, "users": {"allowed": ["denis", "iorlas"]}}', encoding="utf-8"
    )
    captured: dict[str, Any] = {}

    def fake_run_loop(places: Any, executor: Any, **kwargs: Any) -> Any:
        captured["board"] = kwargs["board"]
        return loop_mod.LoopReport(steps=(), stopped=loop_mod.StopReason.MAX_ITERATIONS, spend_usd=0.0)

    monkeypatch.setattr(loop_mod, "run_loop", fake_run_loop)
    monkeypatch.setattr(
        loop_mod.stall, "detect", lambda *a, **k: loop_mod.stall.Verdict(loop_mod.stall.Status.OK, 10, 0, {}, 0, None, {})
    )

    loop_mod.main(["--max-iterations", "1", "--board-repo", "acme/widgets", str(tmp_path)])

    assert captured["board"].allowed_actors == frozenset({"denis", "iorlas"})
