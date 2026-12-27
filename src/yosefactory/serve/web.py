"""The HTTP face of the read model, for a browser on this machine only (standard library, no framework).

    GET  /api/session               the token a page needs to post an intent
    GET  /api/state                 the whole snapshot
    GET  /api/stream                server-sent events: a ``state`` event with the snapshot whenever it changes
    GET  /api/runs/<run>/events     new event lines of one run from ``?offset=`` (the answer ``ui/tools/follow.py`` gives)
    GET  /api/runs/<run>/journal    the run's journal entries in the contract's ``JournalEntry`` shape
    GET  /events                    the same as the run's events, for ``?run=`` or the newest run: the page PR 41 ships follows it
    POST /api/intents               ``{run, kind: answer | approve | stop | retry, question?, value?}``

Protection against other websites, since a page anywhere can make a browser call ``127.0.0.1``:

- the socket listens on the loopback address only;
- the ``Host`` header must name this server (a DNS-rebinding page arrives with its own host name);
- a request that carries a foreign ``Origin``, or that the browser marks as cross-site, is refused, reads included;
- no CORS header is ever sent, so a foreign page cannot read any answer;
- a write needs ``Content-Type: application/json`` and the session token in ``X-Yose-Token``; the token is new on every start and
  is readable only by a same-origin page;
- pages may not be framed.

Other programs of the same user are not defended against: they can already write the runner's files.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, ClassVar, override
from urllib.parse import parse_qs, urlparse

from yosefactory.serve.intents import Inbox, IntentError
from yosefactory.serve.sources import RUN_ID, Row

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.serve.intents import Intent
    from yosefactory.serve.model import ReadModel

__all__ = ["Config", "Hub", "Server", "serve"]

_BODY_MAX = 16 * 1024
_HEARTBEAT_S = 15.0
_RELAUNCH_AFTER_S = 30.0


@dataclass(slots=True)
class Config:
    """``launch`` is called for a recorded retry intent; without one a retry waits for the owner to run the run again."""

    model: ReadModel
    inbox: Inbox
    ui: Path | None = None
    port: int = 8765
    interval: float = 0.5
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    launch: Callable[[Intent], bool] | None = None


class Hub:
    """Refreshes the model on a timer and wakes the streams when the snapshot changes."""

    def __init__(self, model: ReadModel, interval: float) -> None:
        self._model, self._interval = model, interval
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self.version = 0
        self.snapshot: Row = {}
        self._digest = ""
        self.refresh()

    def refresh(self) -> None:
        self._model.refresh()
        snapshot = self._model.snapshot()
        digest = self._model.digest(snapshot)
        with self._changed:
            self.snapshot = snapshot
            if digest != self._digest:
                self._digest = digest
                self.version += 1
                self._changed.notify_all()

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.refresh()
            except Exception:  # noqa: BLE001, S112  # a file caught mid-write must not end the watcher: the next tick reads it
                continue

    def wait(self, seen: int, timeout: float) -> tuple[int, Row] | None:
        """The next snapshot after version ``seen``, or ``None`` after ``timeout`` or once the server is closing."""
        with self._changed:
            if self.version == seen and not self._stop.is_set():
                self._changed.wait(timeout)
            return None if self.version == seen or self._stop.is_set() else (self.version, self.snapshot)

    @property
    def closed(self) -> bool:
        return self._stop.is_set()

    def close(self) -> None:
        self._stop.set()
        with self._changed:
            self._changed.notify_all()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config: Config) -> None:
        self.config = config
        self.hub = Hub(config.model, config.interval)
        self.launched: dict[str, float] = {}  # run -> when this server last started it: two asks close together are one start
        super().__init__(("127.0.0.1", config.port), Handler)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}
        self.url = f"http://127.0.0.1:{port}/"
        self._watcher = threading.Thread(target=self.hub.run, daemon=True)
        self._watcher.start()

    @override
    def server_close(self) -> None:
        self.hub.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server: Server  # pyrefly: ignore[bad-override]
    protocol_version = "HTTP/1.1"
    _JSON: ClassVar[str] = "application/json"

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass

    # ---- the guard every request passes ----

    def _foreign(self) -> str:
        """Why this request is not from this server's own page, or ``""``."""
        if self.headers.get("Host", "") not in self.server.hosts:
            return "unknown host"
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.origins:
            return "foreign origin"
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return "cross-site request"
        return ""

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self._common()
        self.end_headers()
        self.wfile.write(body)

    def _common(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _json(self, status: int, value: object) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False, default=str).encode(), self._JSON)

    def _refuse(self, status: int, why: str) -> None:
        self.close_connection = True
        self._json(status, {"error": why})

    # ---- reads ----

    def do_GET(self) -> None:
        if why := self._foreign():
            self._refuse(403, why)
            return
        url = urlparse(self.path)
        query = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        model = self.server.config.model
        if parts == ["api", "session"]:
            self._json(200, {"token": self.server.config.token})
        elif parts == ["api", "state"]:
            self._json(200, self.server.hub.snapshot)
        elif parts == ["api", "stream"]:
            self._stream()
        elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] in ("events", "journal"):
            self._run(parts[2], parts[3], query)
        elif parts == ["events"]:
            self._run(query.get("run", [model.newest()])[0], "events", query)
        elif parts[:1] == ["api"]:
            self._refuse(404, "not found")
        else:
            self._static(url.path)

    def _run(self, run: str, what: str, query: dict[str, list[str]]) -> None:
        model = self.server.config.model
        if not RUN_ID.fullmatch(run) or not model.has(run):
            self._refuse(404, "no such run")
        elif what == "events":
            self._json(200, model.events(run, _offset(query)))
        else:
            self._json(200, model.journal(run))

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self._common()
        self.end_headers()
        self.close_connection = True
        hub, seen = self.server.hub, -1
        try:
            while not hub.closed:
                got = hub.wait(seen, _HEARTBEAT_S)
                if got is None:
                    self.wfile.write(b": ping\n\n")
                else:
                    seen, snapshot = got
                    data = json.dumps(snapshot, ensure_ascii=False, default=str)
                    self.wfile.write(f"id: {seen}\nevent: state\ndata: {data}\n\n".encode())
                self.wfile.flush()
        except OSError:
            return  # the page went away

    def _static(self, path: str) -> None:
        root = self.server.config.ui
        if root is None:
            self._send(200, b"yose serve: no UI build given (--ui); the API is under /api/\n", "text/plain; charset=utf-8")
            return
        root = root.resolve()
        target = (root / path.lstrip("/")).resolve()
        if target.is_dir():
            target = target / "index.html"
        if not target.is_relative_to(root) or not target.is_file():
            self._refuse(404, "not found")
            return
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), kind)

    # ---- the one write ----

    def do_POST(self) -> None:
        config = self.server.config
        if why := self._foreign():
            self._refuse(403, why)
        elif urlparse(self.path).path != "/api/intents":
            self._refuse(404, "not found")
        elif self.headers.get("Content-Type", "").split(";")[0].strip().lower() != self._JSON:
            self._refuse(415, "send application/json")
        elif not secrets.compare_digest(self.headers.get("X-Yose-Token", "").encode(), config.token.encode()):
            self._refuse(403, "missing or wrong token")
        else:
            self._intent(config)

    def _intent(self, config: Config) -> None:
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()) or int(length) > _BODY_MAX:
            self._refuse(413, "body too large or of unknown length")
            return
        try:
            body = json.loads(self.rfile.read(int(length)))
        except ValueError:
            body = None
        if not isinstance(body, dict):
            self._refuse(400, "the body must be a JSON object")
            return
        try:
            intent, new = config.inbox.submit(body, config.model)
        except IntentError as refused:
            self._refuse(refused.status, str(refused))
            return
        # a retry asked again after a while is launched again: the first launch may have died before it could say so
        last = self.server.launched.get(intent.run, 0.0)
        due = time.time() - last > _RELAUNCH_AFTER_S and (new or time.time() - intent.at > _RELAUNCH_AFTER_S)
        launched = False
        resumes = intent.kind == "retry" or not config.model.live(intent.run)  # an answer to a run that stopped to wait
        if resumes and config.launch is not None and due:
            launched = config.launch(intent)
            if launched:
                self.server.launched[intent.run] = time.time()
        self.server.hub.refresh()
        self._json(202, {"id": intent.id, "state": "pending", "new": new, "launched": launched})


def _offset(query: dict[str, list[str]]) -> int:
    raw = query.get("offset", ["0"])[0]
    return int(raw) if raw.isascii() and raw.isdigit() else 0


def serve(config: Config) -> Server:
    """A server bound to the loopback address, its watcher already running; the caller runs ``serve_forever``."""
    return Server(config)
