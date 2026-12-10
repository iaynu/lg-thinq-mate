"""턴 취소(절대 규칙 8, K-03 ④): supersedes, cancel, 늦은 응답 버리기, 순서 뒤섞기."""

import itertools

import pytest

import schemas as s
from app.errors import ApiError
from app.events import bus
from app.main import core, state
from app.metrics import store
from gate_helpers import client, events, fresh_core, new_trip, plan, rid, set_condition


@pytest.fixture(autouse=True)
def clean():
    state.clear()
    bus.clear()
    store.clear()


def turn_body(turn_id, supersedes=None, request_id=None, barge_in=False, session="s1"):
    return {"id": turn_id, "session_id": session, "request_id": request_id or rid("turn"),
            "supersedes": supersedes, "input_mode": "voice", "text": "카페 말고 전시로",
            "barge_in": barge_in}


def states(session="s1"):
    return [(e.data.turn_id, e.data.state) for e in events(session, "turn.state")]


def test_new_turn_with_supersedes_cancels_previous():
    assert client.post("/v1/turns", json=turn_body("a")).status_code == 202
    b = client.post("/v1/turns", json=turn_body("b", supersedes="a", barge_in=True))
    assert b.status_code == 202 and b.json()["state"] == "processing"
    assert core.turn("a").state == "cancelled"
    assert state.get_turn("a").cancel_reason == "barge_in"
    assert states() == [("a", "processing"), ("a", "cancelled"), ("b", "processing")]


def test_cancel_endpoint_is_idempotent():
    client.post("/v1/turns", json=turn_body("a"))
    first = client.post("/v1/turns/a/cancel", json={"reason": "barge_in", "t_speech_start": 5})
    second = client.post("/v1/turns/a/cancel", json={"reason": "user"})
    assert first.json()["state"] == second.json()["state"] == "cancelled"
    assert states().count(("a", "cancelled")) == 1


def test_cancel_before_create_rejects_late_create():
    cancel = client.post("/v1/turns/early/cancel", json={"reason": "barge_in"})
    assert cancel.status_code == 404
    late = client.post("/v1/turns", json=turn_body("early"))
    assert late.status_code == 409 and late.json()["code"] == "TURN_CANCELLED"
    assert core.turn("early") is None


def test_supersedes_before_create_rejects_late_create():
    client.post("/v1/turns", json=turn_body("b", supersedes="a"))
    late = client.post("/v1/turns", json=turn_body("a"))
    assert late.json()["code"] == "TURN_CANCELLED"


def test_same_turn_request_twice_returns_current_turn():
    body = turn_body("a")
    client.post("/v1/turns", json=body)
    client.post("/v1/turns/a/cancel", json={"reason": "user"})
    again = client.post("/v1/turns", json=body)
    assert again.status_code == 202 and again.json()["state"] == "cancelled"
    assert client.post("/v1/turns", json={**body, "text": "다른 말"}).json()["code"] == "REQUEST_ID_REUSED"
    assert client.post("/v1/turns", json={**body, "request_id": rid()}).json()["code"] == "INVALID_STATE"


def test_late_result_is_discarded_and_changes_nothing():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    client.post("/v1/turns", json=turn_body("b", supersedes="a"))
    applied = []

    with pytest.raises(ApiError) as late:
        core.commit_turn("a", apply=lambda: applied.append(set_condition(core, trip["id"], "x", rid())))
    assert late.value.code == s.ErrorCode.TURN_CANCELLED
    assert applied == []
    assert core.get_ledger(trip["id"]).version == 1
    assert core.turn("a").state == "cancelled"
    assert ("a", "speaking") not in states()
    [metric] = [e for e in store.all() if e.type == "late_result_discarded"]
    assert metric.payload["error_code"] == "TURN_CANCELLED" and metric.payload["turn_id"] == "a"

    core.fail_turn("a", ApiError(s.ErrorCode.INTERNAL, "늦은 실패"))  # 늦은 실패도 상태를 바꾸지 않는다
    assert core.turn("a").state == "cancelled"


def test_live_result_is_applied_once():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    reply = s.TurnReply(template_id="t", text="바꿨어요")
    core.commit_turn("a", apply=lambda: set_condition(core, trip["id"], "x", rid()), reply=reply)
    assert core.turn("a").state == "speaking"
    assert core.get_ledger(trip["id"]).version == 2
    with pytest.raises(ApiError) as twice:
        core.commit_turn("a")
    assert twice.value.code == s.ErrorCode.INVALID_STATE
    [speaking] = [e for e in events("s1", "turn.state") if e.data.state == "speaking"]
    assert speaking.data.reply.text == "바꿨어요"


def test_cancelling_a_turn_cancels_its_open_proposal():
    trip, candidate = new_trip()
    body = turn_body("a")
    client.post("/v1/turns", json=body)
    # apply는 store 잠금 안에서 돈다. HTTP(다른 스레드)를 부르면 잠금을 기다리다 멈추므로 core를 직접 부른다.
    proposal = core.commit_turn(
        "a", apply=lambda: plan(core, s.Trip.model_validate(trip), rid("plan"), created_by=body["request_id"]),
    ).model_dump()
    client.post("/v1/turns/a/cancel", json={"reason": "barge_in"})  # 말하는 중에 끼어들기
    assert state.get_proposal(proposal["id"]).status == "cancelled"
    approve = client.post("/v1/proposals/" + proposal["id"] + "/decision",
                          json={"request_id": rid(), "base_version": 0, "decision": "approve",
                                "input_mode": "voice"})
    assert approve.json()["code"] == "PROPOSAL_NOT_OPEN"
    resolved = events("s1", "proposal.resolved")
    assert [(e.data.proposal_id, e.data.status) for e in resolved] == [(proposal["id"], "cancelled")]


# --- 순서 뒤섞기: 모든 도착 순서에서 늦은 결과가 최신 상태를 덮지 않는다 --------------


STEPS = ["create_a", "create_b", "cancel_a", "result_a", "result_b"]


@pytest.mark.parametrize("order", list(itertools.permutations(STEPS)), ids="-".join)
def test_every_arrival_order(order):
    core, trip = fresh_core()

    def run(step):
        try:
            if step == "create_a":
                core.create_turn(s.TurnCreate(**turn_body("a", request_id="ra", session="s")))
            elif step == "create_b":
                core.create_turn(s.TurnCreate(**turn_body("b", supersedes="a", request_id="rb", session="s")))
            elif step == "cancel_a":
                core.cancel_turn("a", s.TurnCancel(reason="barge_in"))
            elif step == "result_a":
                core.commit_turn("a", apply=lambda: set_condition(core, trip.id, "from_a", "pa"))
            elif step == "result_b":
                core.commit_turn("b", apply=lambda: set_condition(core, trip.id, "from_b", "pb"))
        except ApiError:
            pass

    for step in order:
        run(step)

    at = {step: order.index(step) for step in STEPS}
    keys = {c.key for c in core.get_ledger(trip.id).conditions}
    a_live = at["create_a"] < at["result_a"] < min(at["cancel_a"], at["create_b"])
    assert ("from_a" in keys) == a_live
    assert ("from_b" in keys) == (at["create_b"] < at["result_b"])

    a = core.turn("a")
    if at["create_a"] < min(at["cancel_a"], at["create_b"]):
        assert a.state == "cancelled"  # 결과가 먼저 반영됐어도 끼어들기 뒤에는 cancelled
    else:
        assert a is None  # 취소가 먼저 와서 생성 자체를 거절했다
    b = core.turn("b")
    assert b.state == ("speaking" if at["create_b"] < at["result_b"] else "processing")


def test_live_ws_sends_published_turn_events():
    with client.websocket_connect("/v1/ws?session_id=live-s&replay=live") as socket:
        client.post("/v1/turns", json=turn_body("w1", session="live-s"))
        client.post("/v1/turns/w1/cancel", json={"reason": "barge_in"})
        received = [s.TurnStateEvent.model_validate_json(socket.receive_text()) for _ in range(2)]
    assert [(e.data.turn_id, e.data.state) for e in received] == [("w1", "processing"), ("w1", "cancelled")]
    assert [e.seq for e in received] == [1, 2]
