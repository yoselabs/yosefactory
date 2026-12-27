"""Open the UI on a run and follow its event file as it grows (stdlib only).

    python ui/tools/follow.py <repo | events-file> [run-id] [--port 8765] [--quiet 60] [--stuck 180] [--no-open]

Given a repo folder it follows `.yose/events/<run-id>.jsonl`, or the most recently written one when no run id is given.
The UI is the built shell in ui/apps/shell/dist; it is built on first use (needs node and pnpm).
`--quiet` and `--stuck` are the seconds of silence after which the run reads as quiet, then as maybe stuck.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

UI = Path(__file__).resolve().parent.parent
DIST = UI / "apps" / "shell" / "dist"


def resolve(target: str, run: str | None) -> Path:
    path = Path(target)
    if path.is_file():
        return path
    events = path / ".yose" / "events"
    if run:
        return events / f"{run}.jsonl"
    found = sorted(events.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if events.is_dir() else []
    if not found:
        sys.exit(f"no event files in {events}")
    return found[-1]


def read_from(path: Path, offset: int) -> tuple[int, list[dict]]:
    """Complete lines after ``offset``; a half-written last line is left for the next read."""
    if not path.exists():
        return offset, []
    with path.open("rb") as f:
        f.seek(offset)
        chunk = f.read()
    end = chunk.rfind(b"\n") + 1
    lines = []
    for raw in chunk[:end].splitlines():
        try:
            lines.append(json.loads(raw))
        except ValueError:
            continue  # a damaged line is skipped, not fatal
    return offset + end, lines


def handler(events: Path) -> type[SimpleHTTPRequestHandler]:
    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/events":
                offset = int(parse_qs(url.query).get("offset", ["0"])[0])
                new, lines = read_from(events, offset)
                body = json.dumps({"offset": new, "lines": lines, "name": events.name}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def log_message(self, *_args: object) -> None:
            pass

    return Handler


def serve(events: Path, port: int) -> ThreadingHTTPServer:
    if not DIST.is_dir():
        print("building the UI (first use)…", file=sys.stderr)
        subprocess.run(["pnpm", "--filter", "@yose/shell", "exec", "vite", "build", "--base", "./"], cwd=UI, check=True)
    cls = type("H", (handler(events),), {})
    return ThreadingHTTPServer(("127.0.0.1", port), partial(cls, directory=str(DIST)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("run", nargs="?")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--quiet", type=int, default=60)
    ap.add_argument("--stuck", type=int, default=180)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    events = resolve(a.target, a.run)
    server = serve(events, a.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?follow=1&quiet={a.quiet}&stuck={a.stuck}"
    print(f"following {events}\n{url}", file=sys.stderr)
    if not a.no_open:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
