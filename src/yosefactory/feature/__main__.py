from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from factory_ui import page_dir

from yosefactory.feature.driver import driver_for
from yosefactory.feature.real import build_world, settings_for
from yosefactory.feature.record import records_dir
from yosefactory.feature.review.serve import FeatureSource
from yosefactory.loop.__main__ import main as loop_main
from yosefactory.loop.__main__ import parser, run_loop
from yosefactory.serve.__main__ import config_for
from yosefactory.serve.adapters import use_feature_pool
from yosefactory.serve.model import Thresholds
from yosefactory.serve.web import Config, serve

__all__ = ["main"]

_QUIET_S, _STUCK_S = 60.0, 180.0


def _config(repo: Path, port: int, features: FeatureSource) -> Config:
    config = config_for(repo, port, page_dir(), Thresholds(_QUIET_S, _STUCK_S), features)
    use_feature_pool(config.model, repo, settings_for(repo).argv("inputs", ("uv.lock",)))
    return config


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv)
    if args.verb != "run":
        return loop_main(argv)
    repo = Path(args.repo).resolve()
    server = None
    if not args.no_ui and not args.once:
        features = FeatureSource(records_dir(os.environ), repo, lambda record: build_world(repo, record, os.environ))
        server = serve(_config(repo, args.ui_port, features))
        threading.Thread(target=server.serve_forever, name="factory-ui", daemon=True).start()
        sys.stderr.write(f"serving {repo}\n{server.url}\n")
    args.no_ui = True
    try:
        sys.stdout.write(json.dumps(run_loop(repo, args, driver_for(repo, os.environ).tick), indent=1) + "\n")
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
