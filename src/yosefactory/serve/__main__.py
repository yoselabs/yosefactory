"""``python -m yosefactory.serve <repo>``: the local server behind the factory UI.

    python -m yosefactory.serve . [--port 8765] [--ui <folder>] [--quiet 60] [--stuck 180] [--allow-launch]

``--allow-launch`` lets a retry from the UI start ``yose run`` again; without it a retry stays pending until the run is started
by hand. Stop the server with Ctrl-C.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from factory_ui import page_dir

from yosefactory import usage
from yosefactory.serve.adapters import codex_meters, configured_lanes, file_tracker, pool_slots, relaunch, watch_warnings
from yosefactory.serve.intents import Inbox
from yosefactory.serve.landing import gh_pulls
from yosefactory.serve.model import ReadModel, Thresholds
from yosefactory.serve.visits import Visits
from yosefactory.serve.web import Config, Features, serve


def config_for(
    repo: Path,
    port: int,
    ui: Path,
    thresholds: Thresholds,
    features: Features | None = None,
) -> Config:
    model = ReadModel(
        repo,
        slots=pool_slots(repo),
        configured=configured_lanes(os.environ),
        tracker=file_tracker(repo),
        pulls=gh_pulls(repo),
        ledger=usage.ledger_path(repo, os.environ),
        warnings=watch_warnings(repo),
        thresholds=thresholds,
        pool=repo.name,
        visits=Visits(repo),
        codex=codex_meters(os.environ),
    )
    return Config(model, Inbox(repo), ui=ui, port=port, features=features)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m yosefactory.serve", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--ui", help="folder of the built UI to serve at / (default: the factory-ui package's page)")
    ap.add_argument("--quiet", type=float, default=60)
    ap.add_argument("--stuck", type=float, default=180)
    ap.add_argument("--allow-launch", action="store_true")
    args = ap.parse_args(argv)
    repo = Path(args.repo).resolve()
    config = config_for(repo, args.port, Path(args.ui) if args.ui else page_dir(), Thresholds(args.quiet, args.stuck))
    if args.allow_launch:
        config.launch = relaunch(repo, config.model)
    server = serve(config)
    sys.stderr.write(f"serving {repo}\n{server.url}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
