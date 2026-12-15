"""승인 게이트·버전·멱등(절대 규칙 7, 승인 규칙, R-15). 같은 승인 2번, 동시 도착, 순서 뒤섞기."""

import asyncio
import itertools
import threading

import pytest

import schemas as s
from app.approval import resolve_approval_target
from app.core import fingerprint
from app.errors import ApiError
from app.events import bus
from app.main import core, fixed_plan, fixed_recommend, state
from app.metrics import store
from gate_helpers import (
    client, condition, decide, decision_body, events, fresh_core, gather, new_trip, open_proposal,
    patch_body, plan, rid,
)


@pytest.fixture(autouse=True)
def clean():
    state.clear()
    bus.clear()
    store.clear()


def code(response):
    return response.json().get("code")


def itinerary_version(trip):
    return state.get_trip(trip["id"]).trip.itinerary_version


# --- 같은 승인 2번 --------------------------------------------------------------


def test_same_request_twice_is_processed_once():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    body = decision_body(0, request_id="same")
    first = client.post("/v1/proposals/" + proposal["id"] + "/decision", json=body)
    second = client.post("/v1/proposals/" + proposal["id"] + "/decision", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["replayed"] is False and second.json()["replayed"] is True
    assert {**first.json(), "replayed": True} == second.json()
    assert itinerary_version(trip) == 1
    assert len(events("s1", "itinerary.updated")) == 1


def test_second_approval_with_new_request_id_returns_same_result():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    touch = decide(proposal["id"], base_version=0)
    voice = decide(proposal["id"], base_version=0, input_mode="voice")  # 같은 결정, 다른 경로
    assert voice.status_code == 200 and voice.json()["replayed"] is True
    assert voice.json()["itinerary"] == touch.json()["itinerary"]
    assert itinerary_version(trip) == 1


def test_approve_endpoint_and_decision_endpoint_share_the_gate():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    approve = client.post("/v1/itineraries/" + trip["itinerary_id"] + "/approve", json={
        "request_id": rid(), "base_version": 0, "proposal_id": proposal["id"], "input_mode": "voice"})
    again = decide(proposal["id"], base_version=0)
    assert approve.status_code == 200 and again.json()["replayed"] is True
    wrong = client.post("/v1/itineraries/other/approve", json={
        "request_id": rid(), "base_version": 0, "proposal_id": proposal["id"], "input_mode": "touch"})
    assert code(wrong) == "NOT_FOUND"


def test_opposite_decision_after_resolution_is_refused():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    decide(proposal["id"], base_version=0)
    assert code(decide(proposal["id"], base_version=0, decision="reject")) == "PROPOSAL_NOT_OPEN"
    assert code(decide(proposal["id"], base_version=1, decision="reject")) == "PROPOSAL_NOT_OPEN"


def test_same_request_id_with_different_body_is_refused():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    decide(proposal["id"], base_version=0, request_id="x")
    assert code(decide(proposal["id"], base_version=0, request_id="x", decision="reject")) == "REQUEST_ID_REUSED"


def test_hold_keeps_proposal_open():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    hold = decide(proposal["id"], base_version=0, decision="hold")
    assert hold.json()["proposal"]["status"] == "open" and hold.json()["itinerary"] is None
    assert decide(proposal["id"], base_version=0).status_code == 200


# --- 버전 검사 ------------------------------------------------------------------


def test_stale_base_version_returns_current_version():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    stale = decide(proposal["id"], base_version=3)
    assert stale.status_code == 409 and code(stale) == "STALE_VERSION"
    assert stale.json()["current_version"] == 0
    assert state.get_proposal(proposal["id"]).status == "open"  # 클라이언트 쪽 오래된 값일 뿐


def test_condition_change_makes_open_proposal_stale():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    patched = client.patch("/v1/trips/" + trip["id"] + "/conditions", json=patch_body(1))
    assert patched.json()["version"] == 2
    assert code(decide(proposal["id"], base_version=0)) == "PROPOSAL_NOT_OPEN"
    [resolved] = events("s1", "proposal.resolved")
    assert (resolved.data.proposal_id, resolved.data.status) == (proposal["id"], "stale")


def test_condition_patch_version_and_idempotency():
    trip, _ = new_trip()
    body = patch_body(1)
    url = "/v1/trips/" + trip["id"] + "/conditions"
    first = client.patch(url, json=body)
    assert client.patch(url, json=body).json() == first.json()  # 재전송: 한 번만 반영
    stale = client.patch(url, json=patch_body(1))
    assert code(stale) == "STALE_VERSION" and stale.json()["current_version"] == 2
    ledger = client.get(url).json()
    assert ledger["version"] == 2 and [c["key"] for c in ledger["conditions"]] == ["place_type"]
    assert len(events("s1", "condition.updated")) == 1


def test_list_version_is_checked_when_planning():
    trip, candidate = new_trip()
    client.post("/v1/trips/" + trip["id"] + "/recommend", json={"request_id": rid(), "base_version": 1})
    old = client.post("/v1/itineraries", json={
        "request_id": rid(), "trip_id": trip["id"], "candidate_ids": [candidate], "list_version": 1})
    assert code(old) == "STALE_VERSION" and old.json()["current_version"] == 2
    bad = client.post("/v1/itineraries", json={
        "request_id": rid(), "trip_id": trip["id"], "candidate_ids": ["nope"], "list_version": 2})
    assert code(bad) == "VALIDATION_ERROR"


def test_recommend_checks_ledger_version():
    trip, _ = new_trip()
    stale = client.post("/v1/trips/" + trip["id"] + "/recommend", json={"request_id": rid(), "base_version": 7})
    assert code(stale) == "STALE_VERSION" and stale.json()["current_version"] == 1


def test_revert_opens_proposal_without_changing_confirmed_itinerary():
    trip, candidate = new_trip()
    decide(open_proposal(trip, candidate)["id"], base_version=0)
    assert code(client.post("/v1/trips/" + trip["id"] + "/revert",
                            json={"request_id": rid(), "base_version": 1})) == "INVALID_STATE"
    decide(open_proposal(trip, candidate)["id"], base_version=1)
    revert = client.post("/v1/trips/" + trip["id"] + "/revert", json={"request_id": rid(), "base_version": 2})
    proposal = revert.json()["proposal"]
    assert (proposal["trigger"], proposal["base_version"], proposal["proposed"]["version"]) == ("revert", 2, 3)
    assert itinerary_version(trip) == 2
    stale = client.post("/v1/trips/" + trip["id"] + "/revert", json={"request_id": rid(), "base_version": 1})
    assert code(stale) == "STALE_VERSION"


def test_ended_trip_refuses_approval():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    client.post("/v1/trips/" + trip["id"] + "/end", json={"request_id": rid()})
    assert code(decide(proposal["id"], base_version=0)) == "PROPOSAL_NOT_OPEN"
    assert code(client.patch("/v1/trips/" + trip["id"] + "/conditions", json=patch_body(1))) == "INVALID_STATE"


# --- 음성 승인 --------------------------------------------------------------------


def test_gate_does_not_branch_on_input_mode():
    """대상을 지정한 음성 승인은 열린 변경안이 2개여도 터치와 똑같이 통과한다(음성·터치 동등)."""
    trip, candidate = new_trip()
    first = open_proposal(trip, candidate)
    second = open_proposal(trip, candidate)
    ok = decide(first["id"], base_version=0, input_mode="voice")
    assert ok.status_code == 200
    assert state.get_proposal(second["id"]).status == "stale"


def proposal(pid, status="open"):
    return s.ChangeProposal.model_validate({**open_proposal_template(), "id": pid, "status": status})


def open_proposal_template():
    from app.fixtures import load
    return load("proposal", s.ChangeProposal).model_dump()


APPROVE_Q = s.PendingQuestion(question_id="q", kind="approve_proposal")


def intent(confidence=0.9, **slots):
    return s.Intent(type=s.IntentType.APPROVE, confidence=confidence, slots=slots)


@pytest.mark.parametrize("case,args,expected", [
    ("not_approve", dict(intent=s.Intent(type=s.IntentType.REJECT, confidence=1.0)), ("ignore", "not_approve")),
    ("other_question", dict(pending=s.PendingQuestion(question_id="q", kind="more_candidates")),
     ("ignore", "no_approval_question")),
    ("no_question", dict(pending=None), ("ignore", "no_approval_question")),
    ("low_confidence", dict(intent=intent(0.3)), ("clarify", "low_confidence")),
    ("barge_in", dict(barge_in=True), ("clarify", "barge_in")),
    ("one_open_seen", dict(), ("approve", "p1")),
    ("one_open_not_seen", dict(observed=s.Observed(proposal_id="p0")), ("clarify", "observed_mismatch")),
    ("two_open", dict(open=["p1", "p2"]), ("clarify", "ambiguous_target")),
    ("two_open_named", dict(open=["p1", "p2"], intent=intent(proposal_id="p2")), ("clarify", "observed_mismatch")),
    ("named_seen", dict(open=["p1", "p2"], intent=intent(proposal_id="p2"), observed=s.Observed(proposal_id="p2")),
     ("approve", "p2")),
    ("observed_empty", dict(observed=s.Observed()), ("clarify", "observed_mismatch")),
    ("named_observed_empty", dict(intent=intent(proposal_id="p1"), observed=s.Observed()),
     ("clarify", "observed_mismatch")),
    ("named_not_open", dict(intent=intent(proposal_id="p9")), ("clarify", "target_not_open")),
])
def test_resolve_approval_target(case, args, expected):
    result = resolve_approval_target(
        args.get("intent", intent()),
        args.get("observed", s.Observed(proposal_id="p1")),
        [proposal(p) for p in args.get("open", ["p1"])] + [proposal("old", "stale")],
        args.get("pending", APPROVE_Q),
        args.get("barge_in", False),
        min_confidence=0.7,
    )
    assert result == expected


# --- 동시 도착 --------------------------------------------------------------------


def test_many_duplicate_approvals_at_once_confirm_once():
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    url = "/v1/proposals/" + proposal["id"] + "/decision"
    same = decision_body(0, request_id="dup")
    requests = [("POST", url, same)] * 10 + [("POST", url, decision_body(0)) for _ in range(10)]
    responses = gather(*requests)
    assert {r.status_code for r in responses} == {200}
    assert [r.json()["replayed"] for r in responses].count(False) == 1
    assert {r.json()["itinerary"]["version"] for r in responses} == {1}
    assert len(events("s1", "itinerary.updated")) == 1


def test_two_proposals_approved_at_once_only_one_wins():
    trip, candidate = new_trip()
    a, b = open_proposal(trip, candidate), open_proposal(trip, candidate)
    responses = gather(
        ("POST", "/v1/proposals/" + a["id"] + "/decision", decision_body(0)),
        ("POST", "/v1/proposals/" + b["id"] + "/decision", decision_body(0)),
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert [code(r) for r in responses if r.status_code == 409] == ["PROPOSAL_NOT_OPEN"]
    assert itinerary_version(trip) == 1


@pytest.mark.parametrize("approve_first", [True, False])
def test_approval_and_condition_change_arrive_together(approve_first):
    trip, candidate = new_trip()
    proposal = open_proposal(trip, candidate)
    approve = ("POST", "/v1/proposals/" + proposal["id"] + "/decision", decision_body(0))
    patch = ("PATCH", "/v1/trips/" + trip["id"] + "/conditions", patch_body(1))
    responses = gather(*([approve, patch] if approve_first else [patch, approve]))
    by_method = {r.request.method: r for r in responses}
    assert by_method["PATCH"].status_code == 200
    final = state.get_proposal(proposal["id"]).status
    if by_method["POST"].status_code == 200:
        assert final == "approved" and itinerary_version(trip) == 1
    else:
        assert code(by_method["POST"]) == "PROPOSAL_NOT_OPEN"
        assert final == "stale" and itinerary_version(trip) == 0


def test_threads_racing_on_the_gate():
    """서로 다른 스레드에서 같은 순간에 승인: 확정은 정확히 한 번."""
    local, trip = fresh_core()
    proposals = [plan(local, trip, "p%d" % n) for n in range(8)]
    barrier = threading.Barrier(len(proposals))
    outcomes = []

    def approve(p):
        barrier.wait()
        fp = fingerprint("proposal.decision", {"p": p.id})
        try:
            local.decide(p.id, "d-" + p.id, 0, "approve", "touch", fp)
            outcomes.append("ok")
        except ApiError as e:
            outcomes.append(e.code.value)

    threads = [threading.Thread(target=approve, args=(p,)) for p in proposals]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert outcomes.count("ok") == 1
    assert sorted(set(outcomes)) == ["PROPOSAL_NOT_OPEN", "ok"]
    assert local.store.get_trip(trip.id).trip.itinerary_version == 1


# --- 순서 뒤섞기 ----------------------------------------------------------------
# 같은 변경안에 대한 승인 2번(다른 request_id), 반대 결정, 조건 변경, 다른 변경안 승인을
# 모든 순서로 보낸다. 어느 순서든 확정은 최대 1번이고, 승인된 변경안은 그때의 조건 원장 버전과 같다.

STEPS = ["approve_p", "approve_p_again", "reject_p", "patch", "approve_q"]


@pytest.mark.parametrize("order", list(itertools.permutations(STEPS)), ids="-".join)
def test_every_arrival_order(order):
    local, trip = fresh_core()
    p, q = plan(local, trip, "plan-p"), plan(local, trip, "plan-q")
    results = {}
    confirmed_at_ledger = {}
    replayed = set()

    def run(step):
        target, decision = {
            "approve_p": (p, "approve"), "approve_p_again": (p, "approve"),
            "reject_p": (p, "reject"), "approve_q": (q, "approve"),
        }.get(step, (None, None))
        try:
            if step == "patch":
                local.patch_conditions(trip.id, s.ConditionPatch(
                    request_id="patch", base_version=local.get_ledger(trip.id).version, set=[condition("x")]))
            else:
                result = local.decide(target.id, step, 0, decision, "touch", step)
                if result.replayed:
                    replayed.add(step)
                elif result.itinerary is not None:
                    confirmed_at_ledger[target.id] = local.get_ledger(trip.id).version
            results[step] = "ok"
        except ApiError as e:
            results[step] = e.code.value

    for step in order:
        run(step)

    record = local.store.get_trip(trip.id)
    statuses = {x.id: x.status for x in local.proposals(trip.id)}
    assert record.trip.itinerary_version == len(confirmed_at_ledger) <= 1
    assert list(statuses.values()).count("approved") <= 1
    # 승인된 변경안은 승인 순간의 조건 원장 버전으로 계산된 것이다.
    for proposal_id, ledger_version in confirmed_at_ledger.items():
        assert local.store.get_proposal(proposal_id).condition_version == ledger_version
    # p의 두 승인은 같은 결과(둘 다 성공이거나 둘 다 거부)
    if statuses[p.id] == "approved":
        assert results["approve_p"] == results["approve_p_again"] == "ok"
        assert results["reject_p"] == "PROPOSAL_NOT_OPEN"
    # 조건 변경 뒤에 도착한 승인은 새로 확정하지 못한다(이미 승인된 것의 재전송 응답만 성공).
    for step in ("approve_p", "approve_p_again", "approve_q"):
        if order.index(step) > order.index("patch") and results[step] == "ok":
            assert step in replayed, step + " confirmed after the ledger changed"


# --- 항목 7: 무효가 된 변경안은 쓰지 않고 PROPOSAL_NOT_OPEN ---------------------------


def test_invalid_open_proposal_is_refused_without_writing():
    trip, candidate = new_trip()
    p = open_proposal(trip, candidate)
    # 정상 흐름에서는 생기지 않는 상태(열려 있는데 기반 버전이 다름)를 직접 만든다.
    broken = state.get_proposal(p["id"]).model_copy(update={"base_version": 5})
    state.put_proposal(broken)
    before = len(events("s1"))
    assert code(decide(p["id"], base_version=0)) == "PROPOSAL_NOT_OPEN"
    assert state.get_proposal(p["id"]).status == "open"  # 오류 경로는 상태를 바꾸지 않는다
    assert len(events("s1")) == before


# --- 항목 8: 되돌리기 재계산 콜백, 위반 채우기, 종료 ----------------------------------


def test_revert_uses_replan_and_fills_violations():
    local, trip = fresh_core()
    for n in range(2):
        p = plan(local, trip, "plan-%d" % n)
        local.decide(p.id, "ok-%d" % n, n, "approve", "touch", "fp-%d" % n)
    seen = {}

    def replan(event, itinerary, snapshot):
        seen.update(event=event, version=itinerary.version, snapshot=snapshot.version)
        violated = itinerary.checks[0].model_copy(update={"state": "violated", "key": "return_by"})
        proposed = itinerary.model_copy(update={"checks": [violated], "condition_version": snapshot.version})
        return {"proposed": proposed, "reason": "다시 계산", "diff": {"x": 1}, "violations": []}

    result = asyncio.run(local.revert(trip.id, s.RevertRequest(request_id="rv", base_version=2), replan))
    current = seen["event"].pop("current")  # 1.5.1: 지금 확정본을 서버가 넣는다
    assert seen == {"event": {"kind": "revert", "target_version": 1}, "version": 1, "snapshot": 1}
    assert isinstance(current, s.Itinerary) and (current.version, current.status) == (2, "confirmed")
    proposal = result.proposal
    assert (proposal.reason, proposal.diff, proposal.proposed.version) == ("다시 계산", {"x": 1}, 3)
    assert [v.key for v in proposal.violations] == ["return_by"]  # 계산 쪽이 빠뜨려도 M6가 채운다


def test_revert_computed_on_old_conditions_is_refused():
    local, trip = fresh_core()
    for n in range(2):
        p = plan(local, trip, "plan-%d" % n)
        local.decide(p.id, "ok-%d" % n, n, "approve", "touch", "fp-%d" % n)

    def replan(event, itinerary, snapshot):
        # 계산하는 동안 조건이 바뀐다
        local.patch_conditions(trip.id, s.ConditionPatch(request_id="during", base_version=1, set=[condition("x")]))
        return {"proposed": itinerary.model_copy(update={"condition_version": snapshot.version}),
                "reason": "r", "diff": {}, "violations": []}

    with pytest.raises(ApiError) as stale:
        asyncio.run(local.revert(trip.id, s.RevertRequest(request_id="rv", base_version=2), replan))
    assert stale.value.code == s.ErrorCode.STALE_VERSION and stale.value.current_version == 2
    assert [p.trigger for p in local.proposals(trip.id)] == ["user", "user"]


def test_end_trip_rest():
    trip, candidate = new_trip()
    p = open_proposal(trip, candidate)
    turn = {"id": "t1", "session_id": "s1", "request_id": rid(), "input_mode": "voice", "barge_in": False}
    client.post("/v1/turns", json=turn)
    body = {"request_id": rid("end")}
    first = client.post("/v1/trips/" + trip["id"] + "/end", json=body)
    assert first.status_code == 200 and first.json()["replayed"] is False
    assert first.json()["trip"]["status"] == "ended"
    assert state.get_turn("t1").turn.state == "cancelled"
    resolved = events("s1", "proposal.resolved")[-1]
    assert (resolved.data.status, resolved.request_id) == ("cancelled", body["request_id"])
    assert client.post("/v1/trips/" + trip["id"] + "/end", json=body).json()["replayed"] is True
    other = client.post("/v1/trips/" + trip["id"] + "/end", json={"request_id": rid()})
    assert other.json()["replayed"] is True and other.json()["trip"] == first.json()["trip"]
    assert code(decide(p["id"], base_version=0)) == "PROPOSAL_NOT_OPEN"


# --- 항목 9: 계산은 잠금 밖 -----------------------------------------------------------


def test_compute_runs_outside_the_lock_and_result_is_rechecked():
    trip, _ = new_trip()
    finished = []

    async def slow_recommend(snapshot):
        # 계산 중 다른 스레드가 조건을 바꾼다. 잠금을 쥐고 있었다면 이 스레드는 끝나지 못한다.
        t = threading.Thread(target=lambda: finished.append(core.patch_conditions(
            trip["id"], s.ConditionPatch(request_id=rid(), base_version=1, set=[condition("x")]))))
        t.start()
        t.join(5)
        return fixed_recommend(snapshot)

    with pytest.raises(ApiError) as stale:
        asyncio.run(core.recommend(trip["id"], s.RecommendRequest(request_id=rid(), base_version=1), slow_recommend))
    assert finished and finished[0].version == 2
    assert stale.value.code == s.ErrorCode.STALE_VERSION and stale.value.current_version == 2
    assert state.get_trip(trip["id"]).trip.list_version == 1  # 낡은 계산은 반영하지 않았다
