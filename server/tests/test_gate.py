"""승인 게이트·버전·멱등(절대 규칙 7, 승인 규칙, R-15). 같은 승인 2번, 동시 도착, 순서 뒤섞기."""

import itertools
import threading

import pytest

import schemas as s
from app.core import fingerprint
from app.errors import ApiError
from app.events import bus
from app.main import core, state
from app.metrics import store
from gate_helpers import (
    client, decide, decision_body, events, fresh_core, gather, new_trip, open_proposal, patch_body,
    plan, rid, set_condition,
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


def test_voice_approval_needs_exactly_one_open_proposal():
    trip, candidate = new_trip()
    first = open_proposal(trip, candidate)
    second = open_proposal(trip, candidate)
    assert code(decide(first["id"], base_version=0, input_mode="voice")) == "AMBIGUOUS_TARGET"
    assert state.get_proposal(first["id"]).status == "open"
    ok = decide(first["id"], base_version=0, input_mode="touch")  # 터치는 대상이 분명하다
    assert ok.status_code == 200
    assert state.get_proposal(second["id"]).status == "stale"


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
    assert {code(r) for r in responses if r.status_code == 409} <= {"PROPOSAL_NOT_OPEN", "STALE_VERSION"}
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
    assert set(outcomes) - {"ok"} <= {"PROPOSAL_NOT_OPEN", "STALE_VERSION"}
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
                set_condition(local, trip.id, "x", "patch")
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
