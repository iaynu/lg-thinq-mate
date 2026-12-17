"""시연 시계 옮기기(계약 1.6 POST /v1/demo/inject kind=clock, 명세 서버 1차).

STUB_MODE=m3,m7(실제 엔진, 양평 fixture), TRAVEL_SIM_START 10:00, TRAVEL_SIM_FREEZE=1. 실제 API 호출·키 없음.
지키는 것: 앞으로만, 멈춘 시연 시계가 있을 때만, request_id 멱등, 계산 중 승인 거절, 옮기면 열린 변경안 stale(늦은 "응"은
승인이 아니다), 확정본은 같은 버전·같은 순서로 시각만 다시 매김, 기록 시각과 조건의 due_at은 실제 값 그대로.
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main
from app.errors import ApiError
from test_mvp_demo import MORNING, Demo, new_id
from test_mvp_flow import confirmed_outdoor_course, events, inject, itinerary_version, open_proposals
from travel import context
from travel.context import KST, contexts


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    monkeypatch.delenv("TRAVEL_DEMO_SCENARIO", raising=False)
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def move(demo, at, request_id=None, **params):
    return inject(demo, kind="clock", params={"at": at, **params}, request_id=request_id)


def sim_now(demo):
    return demo.http.get("/v1/demo/clock", params={"session_id": demo.session}).json()


def stored(demo):
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        return record.itineraries[record.trip.itinerary_version]


def rain_open(http):
    demo = confirmed_outdoor_course(http)
    assert inject(demo).status_code == 200
    [proposal] = open_proposals(demo)
    return demo, proposal


# --- 옮기기와 확정본 시각 ----------------------------------------------------------------------------


def test_clock_moves_forward_and_retimes_the_confirmed_course_in_place(http):
    demo = confirmed_outdoor_course(http)
    before = stored(demo)
    assert sim_now(demo)["now"] == MORNING.isoformat()
    response = move(demo, "12:00")
    assert response.status_code == 200, response.text
    assert response.json() == {"request_id": response.json()["request_id"], "kind": "clock", "simulated": True,
                               "replayed": False}
    assert sim_now(demo) == {"now": "2026-12-19T12:00:00+09:00", "basis_clock": "sim", "frozen": True}
    after = stored(demo)
    assert (after.version, after.status, itinerary_version(demo)) == (before.version, "confirmed", 1)
    assert [x.place_id for x in after.stops] == [x.place_id for x in before.stops]
    assert after.stops[0].arrive - before.stops[0].arrive == timedelta(hours=2)  # 같은 길을 2시간 늦게 떠난다
    assert after.return_eta - before.return_eta == timedelta(hours=2)
    [detected] = [e for e in events(demo, "situation.detected") if e.data.kind == "clock"]
    assert detected.data.simulated is True and detected.data.basis_time == datetime(2026, 12, 19, 12, tzinfo=KST)
    assert detected.data.itinerary_version == 1
    [updated] = events(demo, "itinerary.updated")[-1:]
    assert updated.data.itinerary.version == 1 and updated.data.itinerary.return_eta == after.return_eta


def test_after_the_last_stop_the_course_is_retimed_to_go_home_from_there(http):
    demo = confirmed_outdoor_course(http)
    stops = stored(demo).stops
    for _ in stops:
        demo.post("/v1/trips/%s/depart" % demo.trip_id)
    assert move(demo, "16:00").status_code == 200
    after = stored(demo)
    assert all(x.visited for x in after.stops) and [x.arrive for x in after.stops] == [x.arrive for x in stops]
    leg = contexts.get(demo.trip_id)
    assert after.return_eta > datetime(2026, 12, 19, 16, tzinfo=KST) and leg.position == leg.places[stops[-1].place_id].location


def test_only_the_time_fields_of_the_engine_result_are_taken(http, monkeypatch):
    """M5 결과는 통째로 받지 않는다: 도착·출발·귀가 예정·checks·condition_version만 옮겨 담고, 장소·머무름·버전·상태·
    방문 표시·route_ref는 저장된 값 그대로다."""
    from planner import demo_clock
    original = demo_clock._retime

    def odd(itinerary, snapshot):
        found = original(itinerary, snapshot)
        found.update(version=99, status="draft", route_ref="engine-route", condition_version=7, checks=[])
        for stop in found["stops"]:
            stop.update(visited=True, dwell={"min": 1, "max": 1, "source": "user"}, place=None)
        return found

    monkeypatch.setattr(demo_clock, "_retime", odd)
    demo = confirmed_outdoor_course(http)
    before = stored(demo)
    assert move(demo, "12:00").status_code == 200
    after = stored(demo)
    assert (after.version, after.status, after.route_ref, after.condition_version, after.checks) == (
        before.version, before.status, before.route_ref, 7, [])
    assert [(x.place_id, x.visited, x.dwell, x.place) for x in after.stops] == [
        (x.place_id, x.visited, x.dwell, x.place) for x in before.stops]
    assert after.stops[0].arrive - before.stops[0].arrive == timedelta(hours=2)
    assert after.return_eta - before.return_eta == timedelta(hours=2)


@pytest.mark.parametrize("error", [RuntimeError("엔진 밖 오류"), KeyError("tour-x"), ApiError(s.ErrorCode.NOT_FOUND, "구간 없음")])
def test_any_retime_failure_moves_the_clock_keeps_the_course_and_closes_open_proposals(http, monkeypatch, error):
    """시계를 옮긴 뒤 다시 매기기가 어떤 예외로 실패해도 500이 아니다: 200, 시계는 옮겼고 확정본은 그대로,
    열린 변경안은 stale로 닫힌다."""
    from planner import demo_clock

    def broken(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(demo_clock, "to_engine_itinerary", broken)
    demo, proposal = rain_open(http)
    before = stored(demo)
    response = move(demo, "12:00")
    assert response.status_code == 200, response.text
    assert sim_now(demo)["now"] == "2026-12-19T12:00:00+09:00"
    assert stored(demo) == before and itinerary_version(demo) == 1
    assert demo.proposal_status(proposal.id) == "stale" and open_proposals(demo) == []


@pytest.mark.parametrize("at", ["10:00", "09:59"])
def test_same_or_earlier_time_is_refused_and_changes_nothing(http, at):
    demo, proposal = rain_open(http)
    response = move(demo, at)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert "앞으로만" in response.json()["message"]
    assert sim_now(demo)["now"] == MORNING.isoformat() and demo.proposal_status(proposal.id) == "open"
    assert not [e for e in events(demo, "situation.detected") if e.data.kind == "clock"]


@pytest.mark.parametrize("params", [{"at": "24:00"}, {"at": "4:00"}, {"at": "12:00", "date": "2026-12-20"}, {}])
def test_bad_params_are_refused(http, params):
    demo, proposal = rain_open(http)
    response = inject(demo, kind="clock", params=params)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert demo.proposal_status(proposal.id) == "open"


def test_twice_forward_then_back_is_refused(http):
    demo = confirmed_outdoor_course(http)
    assert move(demo, "11:00").status_code == 200
    assert move(demo, "13:30").status_code == 200
    assert move(demo, "13:00").status_code == 422
    assert sim_now(demo)["now"] == "2026-12-19T13:30:00+09:00"


@pytest.mark.parametrize("env", [{"TRAVEL_SIM_FREEZE": None}, {"TRAVEL_SIM_START": None}])
def test_without_a_frozen_demo_clock_it_is_refused(http, monkeypatch, env):
    for key, value in env.items():
        monkeypatch.delenv(key)
    # 시연 시계가 없으면 여행은 실제 시각으로 판단한다. 그 시각을 아침으로 고정한다: 밤에 돌리면 영업이 끝난 장소뿐이라
    # 코스를 만들지 못한다(22시 KeyError 'fx-riverwalk'). 기록 시각(app.clock)은 그대로 두고 여행 판단 쪽만 고정한다.
    monkeypatch.setattr(context, "clock", SimpleNamespace(now=lambda: MORNING))
    demo, proposal = rain_open(http)
    response = move(demo, "12:00")
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert demo.proposal_status(proposal.id) == "open"  # 아무것도 바꾸지 않았다(열린 변경안도 그대로)


def test_stub_engine_without_a_clock_is_refused(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "1")
    with TestClient(main.app) as http:
        response = http.post("/v1/demo/inject", json={"request_id": new_id("clk-stub"), "kind": "clock",
                                                       "params": {"at": "12:00"}})
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")


def test_no_trip_with_a_course_only_accepts(http):
    demo = Demo(http)
    response = move(demo, "12:00")
    assert response.status_code == 200 and sim_now(demo)["now"] == MORNING.isoformat()


# --- 멱등·열린 변경안·승인과의 순서 -------------------------------------------------------------------


def test_resend_is_replayed_and_the_clock_moves_once(http):
    demo = confirmed_outdoor_course(http)
    first = move(demo, "12:00", request_id="clk-same")
    again = move(demo, "12:00", request_id="clk-same")
    assert first.status_code == again.status_code == 200 and again.json()["replayed"] is True
    assert len([e for e in events(demo, "situation.detected") if e.data.kind == "clock"]) == 1
    other = move(demo, "13:00", request_id="clk-same")  # 같은 ID, 다른 본문
    assert other.status_code == 409 and sim_now(demo)["now"] == "2026-12-19T12:00:00+09:00"


@pytest.mark.pipeline
def test_open_proposal_goes_stale_and_a_late_yes_does_not_approve_it(http):
    demo, proposal = rain_open(http)
    assert move(demo, "12:00").status_code == 200
    assert demo.proposal_status(proposal.id) == "stale" and open_proposals(demo) == []
    reply = demo.say("응", proposal_id=proposal.id)
    assert reply.template_id != "ack.approved" and itinerary_version(demo) == 1
    late = demo.http.post("/v1/proposals/%s/decision" % proposal.id, json={
        "request_id": new_id("clk-late"), "base_version": proposal.base_version, "decision": "approve",
        "input_mode": "touch"})
    assert (late.status_code, late.json()["code"]) == (409, "PROPOSAL_NOT_OPEN") and itinerary_version(demo) == 1


def test_approval_while_the_clock_is_moving_is_refused(http, monkeypatch):
    """시계 계산 중(situation_pending)에 온 승인은 받지 않고, 시계가 끝나면 그 변경안은 stale이다."""
    demo, proposal = rain_open(http)
    real, seen = main.fixed_clock, {}

    def slow(*args):
        seen["approve"] = demo.http.post("/v1/proposals/%s/decision" % proposal.id, json={
            "request_id": new_id("clk-mid"), "base_version": proposal.base_version, "decision": "approve",
            "input_mode": "touch"})
        return real(*args)

    monkeypatch.setattr(main, "fixed_clock", slow)
    assert move(demo, "12:00").status_code == 200
    assert (seen["approve"].status_code, seen["approve"].json()["code"]) == (409, "INVALID_STATE")
    assert demo.proposal_status(proposal.id) == "stale" and itinerary_version(demo) == 1


def test_approval_first_then_clock_retimes_the_new_version(http):
    demo, proposal = rain_open(http)
    approved = demo.approve(proposal.model_dump(mode="json"))
    assert approved["version"] == 2
    assert move(demo, "12:00").status_code == 200
    after = stored(demo)
    assert after.version == 2 and [x.place_id for x in after.stops] == [x["place_id"] for x in approved["stops"]]


def test_clock_and_approval_racing_settle_on_one_order(http):
    """시계 주입과 승인을 동시에 보낸다. 승인이 먼저면 v2를 다시 매기고, 시계가 먼저면 승인은 거절된다(둘 다 성립하지 않는다)."""
    demo, proposal = rain_open(http)
    clock_body = s.DemoInject(request_id=new_id("clk-race"), kind="clock", params={"at": "12:00"})

    async def both():
        decide = asyncio.to_thread(main.core.decide, proposal.id, new_id("clk-race-ok"), proposal.base_version,
                                   "approve", "touch", "fp-" + new_id("x"))
        return await asyncio.gather(main.core.inject_situation(clock_body, main.fixed_replan, main.fixed_clock),
                                    decide, return_exceptions=True)

    moved, decided = asyncio.run(both())
    assert isinstance(moved, s.DemoInjectResult)
    if isinstance(decided, ApiError):
        assert decided.code in (s.ErrorCode.INVALID_STATE, s.ErrorCode.PROPOSAL_NOT_OPEN)
        assert itinerary_version(demo) == 1 and demo.proposal_status(proposal.id) == "stale"
    else:
        assert itinerary_version(demo) == 2 and stored(demo).version == 2
    assert sim_now(demo)["now"] == "2026-12-19T12:00:00+09:00"


# --- 기록 시각 --------------------------------------------------------------------------------------


def test_records_keep_real_time_and_due_at_does_not_move(http):
    demo = confirmed_outdoor_course(http)
    due = {c["key"]: c.get("due_at") for c in demo.ledger()["conditions"]}
    assert move(demo, "15:00").status_code == 200
    assert {c["key"]: c.get("due_at") for c in demo.ledger()["conditions"]} == due
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("clk-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "parking", "value": True, "scope": "trip", "source": "touch"}]}).raise_for_status()
    [parking] = [c for c in demo.ledger()["conditions"] if c["key"] == "parking"]
    written = datetime.fromisoformat(parking["updated_at"])
    assert abs((written - datetime.now(KST)).total_seconds()) < 120  # 시연 시각(15:00)이 아니라 실제 시각
