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
from yosefactory.feature.real import build_world
from yosefactory.feature.record import records_dir
from yosefactory.feature.serve import FeatureSource
from yosefactory.serve.adapters import file_tracker, pool_slots, relaunch, watch_warnings
from yosefactory.serve.intents import Inbox
from yosefactory.serve.landing import gh_pulls
from yosefactory.serve.model import ReadModel, Thresholds
from yosefactory.serve.web import Config, serve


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
    model = ReadModel(
        repo,
        slots=pool_slots(repo),
        tracker=file_tracker(repo),
        pulls=gh_pulls(repo),
        ledger=usage.ledger_path(repo, os.environ),
        warnings=watch_warnings(repo),
        thresholds=Thresholds(args.quiet, args.stuck),
    )
    features = FeatureSource(records_dir(os.environ), repo, lambda record: build_world(repo, record, os.environ))
    config = Config(model, Inbox(repo), ui=Path(args.ui) if args.ui else page_dir(), port=args.port, features=features)
    if args.allow_launch:
        config.launch = relaunch(repo, model)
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
