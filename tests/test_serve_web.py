from __future__ import annotations

import http.client
import json
import threading
from typing import TYPE_CHECKING

import pytest

from yosefactory.serve.fake import FakeRun, ToolResult, lease_slots
from yosefactory.serve.intents import Inbox
from yosefactory.serve.model import ReadModel
from yosefactory.serve.web import Config, Server, serve

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def started() -> list[str]:
    return []


@pytest.fixture
def server(tmp_path: Path, started: list[str]) -> Iterator[Server]:
    ui = tmp_path / "dist"
    ui.mkdir()
    (ui / "index.html").write_text("<h1>ui</h1>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    model = ReadModel(tmp_path, slots=lease_slots(tmp_path, ("slot-1", "slot-2")))
    launched = started
    config = Config(model, Inbox(tmp_path), ui=ui, port=0, interval=0.05, launch=lambda intent: launched.append(intent.run) is None)
    srv = serve(config)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _call(srv: Server, method: str, path: str, body: object = None, **headers: str) -> tuple[int, dict[str, str], bytes]:
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sent = {"Host": f"127.0.0.1:{port}", **{k.replace("_", "-"): v for k, v in headers.items()}}
    data = None if body is None else json.dumps(body).encode()
    conn.request(method, path, body=data, headers=sent)
    reply = conn.getresponse()
    out = reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
    conn.close()
    return out


def _post(srv: Server, body: object, **headers: str) -> tuple[int, dict[str, object]]:
    sent = {"Content_Type": "application/json", "X_Yose_Token": srv.config.token, **headers}
    status, _, raw = _call(srv, "POST", "/api/intents", body, **sent)
    return status, json.loads(raw)


def _running(srv: Server, run: str = "r", slot: str = "slot-1") -> FakeRun:
    fake = FakeRun(srv.config.model.repo, run)
    fake.start("a task", slot)
    fake.node_start("implement")
    srv.hub.refresh()
    return fake


def test_state_events_and_journal_are_served_and_no_answer_invites_another_origin(server: Server) -> None:
    fake = _running(server)
    fake.tool("implement", "t1", "rg x", ToolResult(done=True))
    status, headers, raw = _call(server, "GET", "/api/state")
    assert status == 200
    assert [c["id"] for c in json.loads(raw)["cards"]] == ["r"]
    assert "access-control-allow-origin" not in headers
    assert (headers["x-frame-options"], headers["cache-control"]) == ("DENY", "no-store")

    first = json.loads(_call(server, "GET", "/api/runs/r/events?offset=0")[2])
    assert [line["type"] for line in first["lines"]] == ["run", "node", "tool"]
    again = json.loads(_call(server, "GET", f"/events?offset={first['offset']}")[2])
    assert (again["lines"], again["name"]) == ([], "r.jsonl")
    assert json.loads(_call(server, "GET", "/api/runs/r/journal")[2])[0]["value"] == "slot-1"
    assert _call(server, "GET", "/api/runs/nope/events")[0] == 404
    assert _call(server, "GET", "/api/runs/..%2f..%2fsecret/events")[0] == 404
    assert _call(server, "GET", "/api/nope")[0] == 404


def test_the_ui_is_served_and_nothing_outside_its_folder_is(server: Server) -> None:
    assert _call(server, "GET", "/")[2] == b"<h1>ui</h1>"
    assert _call(server, "GET", "/../secret.txt")[0] == 404
    assert _call(server, "GET", "/%2e%2e/secret.txt")[0] == 404
    assert _call(server, "GET", "/missing.js")[0] == 404


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example:8765"},
        {"Origin": "https://evil.example"},
        {"Sec_Fetch_Site": "cross-site"},
        {"Sec_Fetch_Site": "same-site"},
    ],
)
def test_another_website_can_neither_read_nor_write(server: Server, headers: dict[str, str]) -> None:
    _running(server)
    for path in ("/api/state", "/api/session", "/api/stream", "/"):
        assert _call(server, "GET", path, **headers)[0] == 403
    status, _ = _post(server, {"run": "r", "kind": "stop"}, **headers)
    assert status == 403
    assert not server.config.inbox.path.exists()


def test_a_write_needs_the_token_and_a_json_content_type(server: Server) -> None:
    _running(server)
    stop = {"run": "r", "kind": "stop"}
    assert _post(server, stop, X_Yose_Token="guess")[0] == 403
    assert _post(server, stop, X_Yose_Token="")[0] == 403
    assert _post(server, stop, Content_Type="text/plain")[0] == 415, "what a cross-site form can send without a preflight"
    assert _call(server, "POST", "/api/other", stop, Content_Type="application/json", X_Yose_Token=server.config.token)[0] == 404
    assert not server.config.inbox.path.exists()
    port = server.server_address[1]
    token = json.loads(_call(server, "GET", "/api/session", Origin=f"http://localhost:{port}", Host=f"localhost:{port}")[2])["token"]
    assert _post(server, stop, X_Yose_Token=token)[0] == 202


def test_an_intent_is_recorded_once_checked_against_the_run_and_never_applied_by_the_server(server: Server, started: list[str]) -> None:
    fake = _running(server)
    status, first = _post(server, {"run": "r", "kind": "stop"})
    assert (status, first["state"], first["new"]) == (202, "pending", True)
    assert _post(server, {"run": "r", "kind": "stop"})[1] == {**first, "new": False}
    assert len(server.config.inbox.path.read_text(encoding="utf-8").splitlines()) == 1
    state = json.loads(_call(server, "GET", "/api/state")[2])
    assert state["runs"]["r"]["state"] == "running", "asked, not done: only the runner stops a run"
    assert state["intents"][0]["state"] == "pending"

    assert _post(server, {"run": "r", "kind": "retry"})[0] == 409, "still running"
    assert _post(server, {"run": "r", "kind": "answer", "question": "q9", "value": "x"})[0] == 409
    assert _post(server, {"run": "r", "kind": "stop", "question": "q"})[0] == 400
    assert _post(server, {"run": "r", "kind": "delete"})[0] == 400
    assert _post(server, {"run": "nope", "kind": "stop"})[0] == 404
    assert _post(server, ["stop"])[0] == 400
    assert _post(server, {"run": "r", "kind": "stop", "value": "x" * 5000})[0] == 413
    assert (
        _call(server, "POST", "/api/intents", {"pad": "x" * 20000}, Content_Type="application/json", X_Yose_Token=server.config.token)[0]
        == 413
    )

    fake.record.ask("q1", "Which?", ["a", "b"])
    assert _post(server, {"run": "r", "kind": "answer", "question": "q1", "value": "c"})[0] == 202, "typed words are an answer too"
    assert _post(server, {"run": "r", "kind": "answer", "question": "q1", "value": "a"})[0] == 409, "one answer at a time"
    assert _post(server, {"run": "r", "kind": "approve", "question": "q1"})[0] == 409, "only a gate is approved"

    fake.finish("failed", "implement")
    assert _post(server, {"run": "r", "kind": "stop"})[0] == 409, "it has ended: there is nothing to stop"
    status, retry = _post(server, {"run": "r", "kind": "retry"})
    assert (status, retry["launched"], started) == (202, True, ["r"])


def test_the_stream_sends_the_snapshot_and_then_each_change(server: Server) -> None:
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/api/stream", headers={"Host": f"127.0.0.1:{port}"})
    reply = conn.getresponse()
    assert reply.getheader("Content-Type") == "text/event-stream"

    def next_state() -> dict[str, object]:
        data = ""
        while True:
            line = reply.readline().decode().rstrip("\n")
            if line.startswith("data: "):
                data = line[6:]
            elif not line and data:
                return dict(json.loads(data))

    assert next_state()["cards"] == []
    FakeRun(server.config.model.repo, "live").start("a task", "slot-2")
    cards = next_state()["cards"]
    assert isinstance(cards, list)
    rows: list[dict[str, object]] = cards
    assert [c["id"] for c in rows] == ["live"]
    conn.close()


def test_without_a_ui_build_the_root_says_where_the_api_is(tmp_path: Path) -> None:
    srv = serve(Config(ReadModel(tmp_path), Inbox(tmp_path), port=0))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert b"/api/" in _call(srv, "GET", "/")[2]
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_answer_to_a_run_that_stopped_to_wait_starts_it_again_once(server: Server, started: list[str]) -> None:
    fake = _running(server)
    fake.record.ask("q1", "Which?", ["a", "b"], node="implement")
    fake.finish("waiting", "implement")
    assert _post(server, {"run": "r", "kind": "stop"})[0] == 409
    status, answer = _post(server, {"run": "r", "kind": "answer", "question": "q1", "value": "a"})
    assert (status, answer["launched"], started) == (202, True, ["r"])
    assert _post(server, {"run": "r", "kind": "retry"})[1]["launched"] is False, "one start, not two runners for one run"
    assert started == ["r"]


def test_a_typed_answer_is_taken_when_a_question_has_options_but_a_gate_takes_only_its_options(server: Server) -> None:
    fake = _running(server)
    fake.record.ask("q1", "Which?", ["a", "b"])
    fake.record.ask("g1", "Merge?", ["Approve", "Reject"], kind="gate")
    assert _post(server, {"run": "r", "kind": "answer", "question": "q1", "value": "something else"})[0] == 202
    assert _post(server, {"run": "r", "kind": "answer", "question": "g1", "value": "maybe"})[0] == 400
    assert _post(server, {"run": "r", "kind": "answer", "question": "q1", "value": ""})[0] == 400


def test_only_an_explicit_approval_of_a_gate_is_an_approval(server: Server) -> None:
    fake = _running(server)
    fake.record.ask("q1", "Which?", ["a", "b"])
    fake.record.ask("g1", "Merge?", ["Approve", "Reject"], kind="gate")
    assert _post(server, {"run": "r", "kind": "approve", "question": "q1"})[0] == 409, "a plain question is answered, not approved"
    assert _post(server, {"run": "r", "kind": "answer", "question": "g1", "value": "Approve"})[0] == 400, "approval has its own kind"
    assert _post(server, {"run": "r", "kind": "answer", "question": "g1", "value": "Reject"})[0] == 202
    record = fake.record
    assert record.approved("g1") is None
    assert record.answer("g1") == "Reject"
    assert record.approved("g1") is False
    fake.record.ask("g2", "Merge again?", ["Approve", "Reject"], kind="gate")
    assert _post(server, {"run": "r", "kind": "approve", "question": "g2"})[0] == 202
    assert record.answer("g2") == "approve"
    assert record.approved("g2") is True


def test_hold_and_park_are_not_things_the_server_does(server: Server) -> None:
    _running(server)
    for kind in ("hold", "park", "hold_queue"):
        assert _post(server, {"run": "r", "kind": kind})[0] == 400
