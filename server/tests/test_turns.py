"""턴 취소(절대 규칙 8, K-03 ④): supersedes, cancel, 늦은 응답 버리기, 순서 뒤섞기, 레이스 A~D."""

import itertools

import pytest

import schemas as s
from app.errors import ApiError
from app.events import bus
from app.main import core, fixed_plan, fixed_summary, state
from app.metrics import store
from gate_helpers import NOW, REPLY, client, condition, events, fresh_core, new_trip, rid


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


def set_key(key):
    return lambda ops: ops.patch_conditions(ops.basis.project([condition(key)], (), now=NOW))


def test_new_turn_with_supersedes_cancels_previous():
    assert client.post("/v1/turns", json=turn_body("a")).status_code == 202
    b = client.post("/v1/turns", json=turn_body("b", supersedes="a", barge_in=True))
    assert b.status_code == 202 and b.json()["state"] == "processing"
    assert core.turn("a").state == "cancelled"
    assert state.get_turn("a").cancel_reason == "barge_in"
    assert states() == [("a", "processing"), ("a", "cancelled"), ("b", "processing")]


def test_new_turn_without_supersedes_is_recorded_not_cancelling():
    client.post("/v1/turns", json=turn_body("a"))
    client.post("/v1/turns", json=turn_body("b"))
    assert core.turn("a").state == "processing"  # 서버는 순서를 모르므로 취소하지 않는다
    [note] = [e for e in store.all() if e.type == "turn_without_supersedes"]
    assert note.payload == {"turn_id": "b", "processing_turn_ids": ["a"]}


def test_cancel_endpoint_is_idempotent():
    client.post("/v1/turns", json=turn_body("a"))
    first = client.post("/v1/turns/a/cancel", json={"reason": "barge_in", "t_speech_start": 5})
    second = client.post("/v1/turns/a/cancel", json={"reason": "user"})
    assert first.status_code == second.status_code == 200
    assert first.json()["state"] == second.json()["state"] == "cancelled"
    assert states().count(("a", "cancelled")) == 1


def test_cancel_before_create_is_accepted_and_rejects_late_create():
    cancel = client.post("/v1/turns/early/cancel", json={"reason": "barge_in"})
    assert cancel.status_code == 202 and cancel.content == b""
    [metric] = store.all()
    assert metric.result == "ok"  # 끼어들기가 실패로 집계되지 않는다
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
    basis = core.snapshot(trip["id"])
    client.post("/v1/turns", json=turn_body("b", supersedes="a"))
    applied = []

    with pytest.raises(ApiError) as late:
        core.commit_turn("a", basis, REPLY, apply=lambda ops: applied.append(ops.patch_conditions(ops.basis.project([condition("x")], (), now=NOW))), seen=None)
    assert late.value.code == s.ErrorCode.TURN_CANCELLED
    assert applied == []
    assert core.get_ledger(trip["id"]).version == 1
    assert core.turn("a").state == "cancelled"
    assert ("a", "speaking") not in states()
    [metric] = [e for e in store.all() if e.type == "late_result_discarded"]
    assert metric.payload["error_code"] == "TURN_CANCELLED" and metric.payload["turn_id"] == "a"

    core.fail_turn("a", ApiError(s.ErrorCode.INTERNAL, "늦은 실패"))  # 늦은 실패도 상태를 바꾸지 않는다
    assert core.turn("a").state == "cancelled"


def test_live_result_is_applied_once_and_speaking_comes_last():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    reply = s.TurnReply(template_id="t", text="바꿨어요")
    core.commit_turn("a", core.snapshot(trip["id"]), reply, apply=set_key("x"), seen=None)
    assert core.turn("a").state == "speaking"
    assert core.get_ledger(trip["id"]).version == 2
    with pytest.raises(ApiError) as twice:
        core.commit_turn("a", None, reply, seen=None)
    assert twice.value.code == s.ErrorCode.INVALID_STATE
    types = [e.type for e in events("s1")]
    assert types[-2:] == ["condition.updated", "turn.state"]  # 상태 이벤트 먼저, speaking 마지막
    assert events("s1", "turn.state")[-1].data.reply.text == "바꿨어요"
    assert events("s1", "condition.updated")[-1].request_id == state.get_turn("a").turn.request_id


def test_turn_opens_proposal_under_its_own_request_id():
    trip, candidate = new_trip()
    body = turn_body("a")
    client.post("/v1/turns", json=body)
    basis = core.snapshot(trip["id"])
    proposed = fixed_plan([], basis.ledger)
    proposal = core.commit_turn("a", basis, REPLY, apply=lambda ops: ops.open_itinerary([candidate], proposed), seen=None)
    assert proposal.created_by_request_id == body["request_id"]
    [opened] = events("s1", "proposal.open")
    assert opened.request_id == body["request_id"]  # 화면이 자기 턴의 request_id로 묶을 수 있다


def test_end_trip_cancels_processing_turns_but_not_the_ending_turn():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("other"))
    end_turn = turn_body("ender", supersedes=None)
    client.post("/v1/turns", json=end_turn)
    summary = core.commit_turn("ender", core.snapshot(trip["id"]), REPLY,
                               apply=lambda ops: ops.end_trip(fixed_summary), seen=None)
    assert summary.trip.status == "ended" and summary.replayed is False
    assert core.turn("other").state == "cancelled"
    assert core.turn("ender").state == "speaking"
    again = client.post("/v1/trips/" + trip["id"] + "/end", json={"request_id": rid()})
    assert again.status_code == 200 and again.json()["replayed"] is True


# --- 레이스 A: 말하는 중 끼어들기는 반영된 변경안을 닫지 않는다 --------------------


def test_race_a_barge_in_while_speaking_keeps_proposal():
    trip, candidate = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    basis = core.snapshot(trip["id"])
    proposal = core.commit_turn("a", basis, REPLY,
                                apply=lambda ops: ops.open_itinerary([candidate], fixed_plan([], basis.ledger)), seen=None)
    # 코스 설명을 읽는 중 "좋아 이 코스로 가자" → K-03 ③ 취소 → 다음 턴
    assert client.post("/v1/turns/a/cancel", json={"reason": "barge_in"}).json()["state"] == "cancelled"
    assert state.get_turn("a").applied is True
    assert state.get_proposal(proposal.id).status == "open"
    assert events("s1", "proposal.resolved") == []
    approve = client.post("/v1/proposals/" + proposal.id + "/decision",
                          json={"request_id": rid(), "base_version": 0, "decision": "approve", "input_mode": "voice"})
    assert approve.status_code == 200


# --- 레이스 B: 거절된 턴의 supersedes도 적용한다 -------------------------------------


def test_race_b_skipped_turn_supersedes_is_applied():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    basis = core.snapshot(trip["id"])
    client.post("/v1/turns", json=turn_body("c", supersedes="b"))
    late_b = client.post("/v1/turns", json=turn_body("b", supersedes="a"))
    assert late_b.json()["code"] == "TURN_CANCELLED"
    assert core.turn("a").state == "cancelled"
    with pytest.raises(ApiError) as late:
        core.commit_turn("a", basis, REPLY, apply=set_key("from_a"), seen=None)
    assert late.value.code == s.ErrorCode.TURN_CANCELLED
    assert core.get_ledger(trip["id"]).version == 1


# --- 레이스 C: 반영 도중 실패하면 아무것도 남지 않는다 ------------------------------


def test_race_c_failure_midway_leaves_nothing():
    trip, candidate = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    basis = core.snapshot(trip["id"])
    proposed = fixed_plan([], basis.ledger)  # 조건 v1로 계산한 코스

    def apply(ops):
        ops.patch_conditions(ops.basis.project([condition("place_type", "전시")], (), now=NOW))  # 원장 v2
        return ops.open_itinerary([candidate], proposed)          # v1 계산 → STALE_VERSION

    with pytest.raises(ApiError) as failed:
        core.commit_turn("a", basis, REPLY, apply=apply, seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert core.get_ledger(trip["id"]).version == 1
    assert events("s1", "condition.updated") == [] and events("s1", "proposal.open") == []
    assert core.turn("a").state == "processing"

    core.fail_turn("a", failed.value)  # 파이프라인이 실패를 알린다
    assert core.turn("a").state == "failed"
    last = events("s1", "turn.state")[-1]
    assert last.data.state == "failed" and last.data.error.code == s.ErrorCode.STALE_VERSION


# --- 레이스 D: 턴 결과는 턴 시작 때 읽은 버전으로 반영한다 ---------------------------


def test_race_d_touch_change_during_turn_makes_turn_result_stale():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    basis = core.snapshot(trip["id"])  # 원장 v1로 발화를 이해한다
    touch = client.patch("/v1/trips/" + trip["id"] + "/conditions", json={
        "request_id": rid(), "base_version": 1,
        "set": [{"key": "return_by", "value": "17:00", "scope": "trip", "source": "touch"}]})
    assert touch.status_code == 200  # 터치 요청은 턴을 취소하지 않는다
    with pytest.raises(ApiError) as stale:
        core.commit_turn("a", basis, REPLY, apply=set_key("from_voice"), seen=None)
    assert stale.value.code == s.ErrorCode.STALE_VERSION and stale.value.current_version == 2
    assert [c.key for c in core.get_ledger(trip["id"]).conditions] == ["return_by"]


def test_state_changing_result_needs_basis():
    trip, _ = new_trip()
    client.post("/v1/turns", json=turn_body("a"))
    with pytest.raises(ApiError) as missing:
        core.commit_turn("a", None, REPLY, apply=set_key("x"), seen=None)
    assert missing.value.code == s.ErrorCode.INVALID_STATE


# --- 순서 뒤섞기: 모든 도착 순서에서 늦은 결과가 최신 상태를 덮지 않는다 --------------
# 턴 3개: B는 A를, C는 B를 대체한다. 720가지 순서. 레이스 B(건너뛴 턴)와 D(읽은 버전)도 여기에 들어 있다.

STEPS = ["create_a", "create_b", "create_c", "result_a", "result_b", "result_c"]
SUPERSEDES = {"a": None, "b": "a", "c": "b"}


def expected(order):
    """규칙을 그대로 적은 모델: 지목된 턴은 취소(생성 전이면 생성 거절), 결과는 살아 있는 턴이
    시작 때 읽은 원장 버전이 그대로일 때만 반영."""
    killed, created, applied, basis, version = set(), set(), set(), {}, 1
    for step in order:
        kind, name = step.split("_")
        if kind == "create":
            if name not in killed:
                created.add(name)
                basis[name] = version
            if SUPERSEDES[name]:
                killed.add(SUPERSEDES[name])
        elif name in created and name not in killed and name not in applied and basis[name] == version:
            applied.add(name)
            version += 1
    states = {}
    for name in "abc":
        if name not in created:
            states[name] = None
        elif name in killed:
            states[name] = "cancelled"
        else:
            states[name] = "speaking" if name in applied else "processing"
    return applied, states


@pytest.mark.parametrize("order", list(itertools.permutations(STEPS)), ids="-".join)
def test_every_arrival_order(order):
    local, trip = fresh_core()
    bases = {}

    def run(step):
        kind, name = step.split("_")
        try:
            if kind == "create":
                bases[name] = local.snapshot(trip.id)  # 턴이 처리를 시작하며 읽은 버전
                local.create_turn(s.TurnCreate(**turn_body(name, SUPERSEDES[name], "r" + name, session="s")))
            else:
                local.commit_turn(name, bases.get(name) or local.snapshot(trip.id), REPLY,
                                  apply=set_key("from_" + name), seen=None)
        except ApiError as e:
            ok = (s.ErrorCode.TURN_CANCELLED, s.ErrorCode.NOT_FOUND, s.ErrorCode.STALE_VERSION)
            assert e.code in ok, e.code

    for step in order:
        run(step)

    applied, states = expected(order)
    keys = {c.key for c in local.get_ledger(trip.id).conditions}
    assert keys == {"from_" + name for name in applied}
    for name in "abc":
        turn = local.turn(name)
        assert (turn.state if turn else None) == states[name], name


def test_live_ws_sends_published_turn_events():
    with client.websocket_connect("/v1/ws?session_id=live-s&replay=live") as socket:
        client.post("/v1/turns", json=turn_body("w1", session="live-s"))
        client.post("/v1/turns/w1/cancel", json={"reason": "barge_in"})
        received = [s.TurnStateEvent.model_validate_json(socket.receive_text()) for _ in range(2)]
    assert [(e.data.turn_id, e.data.state) for e in received] == [("w1", "processing"), ("w1", "cancelled")]
    assert [e.seq for e in received] == [1, 2]
