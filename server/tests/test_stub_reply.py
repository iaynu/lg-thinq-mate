"""음성 턴 접수 뒤의 stub 응답. 지연 작업이 돌도록 이벤트 루프를 유지하는 TestClient(with)를 쓴다."""

import time

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main
from app.events import bus
from app.metrics import store

DELAY = 0.2


@pytest.fixture
def live(monkeypatch):
    main.state.clear()
    bus.clear()
    store.clear()
    monkeypatch.setattr(main, "STUB_REPLY_DELAY_S", DELAY)
    with TestClient(main.app) as client:
        yield client


def body(turn_id, supersedes=None):
    return {"id": turn_id, "session_id": "reply-s", "request_id": "req-" + turn_id,
            "supersedes": supersedes, "input_mode": "voice", "text": "카페 말고 전시로",
            "barge_in": False}


def receive(socket, count):
    events = [s.TurnStateEvent.model_validate_json(socket.receive_text()) for _ in range(count)]
    return [(e.data.turn_id, e.data.state) for e in events], events


def states():
    return [(e.data.turn_id, e.data.state) for e in bus.history("reply-s")]


def test_voice_turn_gets_speaking_reply(live):
    with live.websocket_connect("/v1/ws?session_id=reply-s&replay=live") as socket:
        assert live.post("/v1/turns", json=body("a")).json()["state"] == "processing"
        got, events = receive(socket, 2)
    assert got == [("a", "processing"), ("a", "speaking")]
    assert events[-1].data.reply.speak and events[-1].data.reply.text


def test_cancelled_and_superseded_turns_get_no_reply(live):
    live.post("/v1/turns", json=body("a"))
    live.post("/v1/turns/a/cancel", json={"reason": "barge_in"})
    live.post("/v1/turns", json=body("b"))
    live.post("/v1/turns", json=body("c", supersedes="b"))
    time.sleep(DELAY * 4)
    assert [x for x in states() if x[1] == "speaking"] == [("c", "speaking")]
    assert main.core.turn("a").state == "cancelled" and main.core.turn("b").state == "cancelled"
    discarded = [e for e in store.all() if e.type == "late_result_discarded"]
    assert sorted(e.payload["turn_id"] for e in discarded) == ["a", "b"]


def test_resent_turn_request_speaks_once(live):
    live.post("/v1/turns", json=body("a"))
    live.post("/v1/turns", json=body("a"))
    time.sleep(DELAY * 4)
    assert states() == [("a", "processing"), ("a", "speaking")]
