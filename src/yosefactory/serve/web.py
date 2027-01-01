from __future__ import annotations

import json
import mimetypes
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, ClassVar, Protocol, override
from urllib.parse import parse_qs, unquote, urlparse

from yosefactory.serve.intents import Inbox, IntentError
from yosefactory.serve.sources import RUN_ID, Row, text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.serve.intents import Intent
    from yosefactory.serve.model import ReadModel

__all__ = ["Config", "Hub", "Server", "serve"]

_EVIDENCE_PARTS = 4
_RUN_ROUTE_PARTS = 4
_BODY_MAX = 16 * 1024
_HEARTBEAT_S = 15.0
_RELAUNCH_AFTER_S = 30.0
_WAITING_EVERY_S = 5.0
_IDEA_MAX = 8000
_TITLE_MAX = 120


class Features(Protocol):
    def listing(self) -> list[Row]: ...

    def one(self, feature: str, /) -> Row | None: ...

    def waiting(self) -> list[Row]: ...

    def digest(self) -> tuple[list[Row], dict[str, str]]: ...

    def create(self, words: str, title: str, /) -> Row: ...

    def submit(self, body: Row, /) -> Row: ...

    def evidence_file(self, feature: str, tip: str, path: str, /) -> tuple[bytes, str] | None: ...


@dataclass(slots=True)
class Config:
    model: ReadModel
    inbox: Inbox
    ui: Path | None = None
    port: int = 8765
    interval: float = 0.5
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    launch: Callable[[Intent], bool] | None = None
    features: Features | None = None


class Hub:
    def __init__(self, model: ReadModel, interval: float, features: Features | None = None) -> None:
        self._model, self._interval, self._features = model, interval, features
        self._waiting: list[Row] = []
        self._waiting_at = -_WAITING_EVERY_S
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self.version = 0
        self.snapshot: Row = {}
        self._digest = ""
        self.refresh()

    def refresh(self) -> None:
        waiting = self._feature_waiting()
        self._model.refresh()
        snapshot = self._model.snapshot_tree()
        held = snapshot.get("waiting")
        snapshot["waiting"] = [*(held if isinstance(held, list) else []), *waiting]
        digest = self._model.digest(snapshot)
        with self._changed:
            self.snapshot = snapshot
            if digest != self._digest:
                self._digest = digest
                self.version += 1
                self._changed.notify_all()

    def _feature_waiting(self) -> list[Row]:
        now = time.monotonic()
        if self._features is not None and now - self._waiting_at >= _WAITING_EVERY_S:
            self._waiting_at = now
            waiting: list[Row] = []
            tasks: dict[str, str] = {}
            try:
                waiting, tasks = self._features.digest()
            except (OSError, ValueError):
                pass
            self._waiting = waiting
            self._model.set_tasks(tasks)
        return self._waiting

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.refresh()
            except Exception:
                continue

    def wait(self, seen: int, timeout: float) -> tuple[int, Row] | None:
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


EXTRA_HOSTS = "YOSE_SERVE_HOSTS"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config: Config) -> None:
        self.config = config
        self.hub = Hub(config.model, config.interval, config.features)
        self.launched: dict[str, float] = {}
        super().__init__(("127.0.0.1", config.port), Handler)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}
        for name in filter(None, (part.strip().lower() for part in os.environ.get(EXTRA_HOSTS, "").split(","))):
            self.hosts.add(name)
            self.origins |= {f"https://{name}", f"http://{name}"}
        self.url = f"http://127.0.0.1:{port}/"
        self._watcher = threading.Thread(target=self.hub.run, daemon=True)
        self._watcher.start()

    @override
    def server_close(self) -> None:
        self.hub.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    _JSON: ClassVar[str] = "application/json"

    @property
    def _server(self) -> Server:
        server = self.server
        if not isinstance(server, Server):
            message = "serve.Handler requires a serve.Server"
            raise TypeError(message)
        return server

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass

    def _foreign(self) -> str:
        if self.headers.get("Host", "") not in self._server.hosts:
            return "unknown host"
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self._server.origins:
            return "foreign origin"
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in {"same-origin", "none"}:
            return "cross-site request"
        return ""

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self._common()
        self.end_headers()
        self.wfile.write(body)

    def _file(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if kind == "application/octet-stream":
            self.send_header("Content-Disposition", "attachment")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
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

    def do_GET(self) -> None:
        if why := self._foreign():
            self._refuse(403, why)
            return
        url = urlparse(self.path)
        query = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        model = self._server.config.model
        if parts == ["api", "session"]:
            if model.visits is not None:
                model.visits.touch()
            self._json(200, {"token": self._server.config.token})
        elif parts == ["api", "state"]:
            self._json(200, self._server.hub.snapshot)
        elif parts == ["api", "stream"]:
            self._stream()
        elif len(parts) == _RUN_ROUTE_PARTS and parts[:2] == ["api", "runs"] and parts[3] in {"events", "journal"}:
            self._run(parts[2], parts[3], query)
        elif parts == ["events"]:
            self._run(query.get("run", [model.newest()])[0], "events", query)
        elif parts[:2] == ["api", "features"] and self._server.config.features is not None:
            self._features(self._server.config.features, parts[2:])
        elif parts[:1] == ["api"]:
            self._refuse(404, "not found")
        else:
            self._static(url.path)

    def _features(self, features: Features, rest: list[str]) -> None:
        if len(rest) >= _EVIDENCE_PARTS and rest[1] == "evidence":
            found = features.evidence_file(unquote(rest[0]), unquote(rest[2]), "/".join(unquote(p) for p in rest[3:]))
            if found is None:
                self._refuse(404, "no such evidence file")
            else:
                self._file(*found)
            return
        found = features.listing() if not rest else features.one(rest[0]) if len(rest) == 1 else None
        if found is None:
            self._refuse(404, "no such feature")
        else:
            self._json(200, found)

    def _run(self, run: str, what: str, query: dict[str, list[str]]) -> None:
        model = self._server.config.model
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
        hub, seen = self._server.hub, -1
        try:
            self._stream_updates(hub, seen)
        except OSError:
            return

    def _stream_updates(self, hub: Hub, seen: int) -> None:
        while not hub.closed:
            got = hub.wait(seen, _HEARTBEAT_S)
            if (visits := self._server.config.model.visits) is not None:
                visits.touch()
            if got is None:
                self.wfile.write(b": ping\n\n")
            else:
                seen, snapshot = got
                data = json.dumps(snapshot, ensure_ascii=False, default=str)
                self.wfile.write(f"id: {seen}\nevent: state\ndata: {data}\n\n".encode())
            self.wfile.flush()

    def _static(self, path: str) -> None:
        root = self._server.config.ui
        if root is None:
            self._send(200, b"yose serve: no UI build given (--ui); the API is under /api/\n", "text/plain; charset=utf-8")
            return
        root = root.resolve()
        target = (root / path.lstrip("/")).resolve()
        if target.is_dir():
            target /= "index.html"
        if not target.is_relative_to(root) or not target.is_file():
            self._refuse(404, "not found")
            return
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), kind)

    def do_POST(self) -> None:
        config = self._server.config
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

    def _feature_intent(self, features: Features, body: Row) -> None:
        try:
            self._json(202, features.submit(body))
        except ValueError as refused:
            self._refuse(int(getattr(refused, "status", 400)), str(refused))

    def _new_task(self, features: Features | None, body: Row) -> None:
        words, title = text(body, "text"), text(body, "title")
        if features is None:
            self._refuse(404, "this server keeps no feature records")
        elif not words.strip() or len(words) > _IDEA_MAX or len(title) > _TITLE_MAX:
            self._refuse(400, f"text is required and at most {_IDEA_MAX} characters; the title at most {_TITLE_MAX}")
        else:
            try:
                made = features.create(words, title)
            except ValueError as refused:
                self._refuse(int(getattr(refused, "status", 400)), str(refused))
                return
            self._server.hub.refresh()
            self._json(202, {"id": made["feature"], "state": "pending", "feature": made["feature"]})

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
        if text(body, "kind") == "new_task":
            self._new_task(config.features, body)
            return
        if body.get("feature") and config.features is not None:
            self._feature_intent(config.features, body)
            return
        try:
            intent, new = config.inbox.submit(body, config.model)
        except IntentError as refused:
            self._refuse(refused.status, str(refused))
            return
        last = self._server.launched.get(intent.run, 0.0)
        due = time.time() - last > _RELAUNCH_AFTER_S and (new or time.time() - intent.at > _RELAUNCH_AFTER_S)
        launched = False
        resumes = intent.kind == "retry" or not config.model.live(intent.run)
        if resumes and config.launch is not None and due:
            launched = config.launch(intent)
            if launched:
                self._server.launched[intent.run] = time.time()
        self._server.hub.refresh()
        self._json(202, {"id": intent.id, "state": "pending", "new": new, "launched": launched})


def _offset(query: dict[str, list[str]]) -> int:
    raw = query.get("offset", ["0"])[0]
    return int(raw) if raw.isascii() and raw.isdigit() else 0


def serve(config: Config) -> Server:
    return Server(config)
