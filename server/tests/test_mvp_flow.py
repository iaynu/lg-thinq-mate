"""시연 흐름의 이어진 세 곳: 추천 문장의 장소 이름, 상황 주입 → 변경안, 번호 선택 → 코스 초안.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
from app import main, pipeline
from app.errors import ApiError
from test_mvp_demo import MORNING, Demo, new_id
from travel.context import contexts

RAIN = {"start": "10:00", "end": "16:00", "prob": 90}
DRY = {"start": "10:00", "end": "16:00", "prob": 10}


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()  # 상황 주입은 "확정 코스가 있는 진행 중 여행이 1개"를 찾는다


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def planner():
    return stubs.load("m5")


def proposals(demo):
    return main.core.proposals(demo.trip_id)


def open_proposals(demo):
    return [p for p in proposals(demo) if p.status == "open"]


def events(demo, type_):
    return [e for e in main.core.bus.history(demo.session) if e.type == type_]


def itinerary_version(demo):
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id).trip.itinerary_version


def inject(demo, kind="rain", params=RAIN, request_id=None):
    return demo.http.post("/v1/demo/inject", json={"request_id": request_id or new_id("flow-inject"), "kind": kind,
                                                   "params": params, "simulated": True})


def recommended(demo, **conditions):
    if conditions:
        demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
            "request_id": new_id("flow-cond"), "base_version": demo.ledger()["version"],
            "set": [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in conditions.items()],
        }).raise_for_status()
    return demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])


def confirmed_outdoor_course(http):
    """비를 피하는 조건에서 실내 전시관 + 야외 산책로 코스를 확정한 여행."""
    demo = Demo(http)
    listed = recommended(demo, return_by="18:00", weather={"avoid": "rain"}, hours="open_during_visit",
                         destination={"place_id": "kakao:test-destination", "name": "양평", "area": "both"})
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    demo.approve(demo.draft([ids["fx-gallery"], ids["fx-riverwalk"]], listed["list_version"]))
    return demo


def replan_with(monkeypatch, fake):
    real = planner().replan
    monkeypatch.setattr(planner(), "replan", lambda *args: fake(real, *args))


# --- 1. 장소 이름 ------------------------------------------------------------------


def candidate(rank, name=None):
    return s.Candidate(id="c%d" % rank, list_version=1, place_id="fx-%d" % rank, rank=rank, origin="saved_exact",
                       checks=[], taste=s.Taste(score=0, reasons=[]),
                       place=None if name is None else s.PlaceSummary(name=name, data_source="team"))


@pytest.mark.parametrize("first, second, spoken", [
    ("빵집", "전시관", ("빵집", "전시관")),
    (None, "", ("fx-1", "fx-2")),
])
def test_recommendation_speaks_the_name_or_the_id(first, second, spoken):
    found = pipeline.Chained(candidates=(candidate(1, first), candidate(2, second)))
    reply = pipeline._recommend_reply(found, False, False, None)
    assert (reply.values["first"], reply.values["second"]) == spoken
    one = pipeline.Chained(candidates=(candidate(1, first),))
    assert pipeline._recommend_reply(one, False, False, None).values == {"first": spoken[0]}


# --- 2. 상황 주입 → 변경안 -----------------------------------------------------------


@pytest.mark.parametrize("decision, version", [("approve", 2), ("reject", 1)])
def test_rain_opens_one_proposal_that_needs_a_decision(http, decision, version):
    demo = confirmed_outdoor_course(http)
    response = inject(demo)
    assert response.status_code == 200 and response.json()["replayed"] is False

    [proposal] = open_proposals(demo)
    assert (proposal.trigger, proposal.base_version) == ("rain", 1)
    assert "fx-riverwalk" not in [x.place_id for x in proposal.proposed.stops]
    assert itinerary_version(demo) == 1  # 승인 전에는 확정본이 그대로다
    [detected] = events(demo, "situation.detected")
    assert (detected.data.kind, detected.data.simulated, detected.data.itinerary_version) == ("rain", True, 1)
    assert events(demo, "proposal.open")[-1].data.proposal.id == proposal.id

    demo.post("/v1/proposals/%s/decision" % proposal.id, base_version=1, decision=decision, input_mode="touch")
    assert itinerary_version(demo) == version


def test_without_a_violation_no_proposal_is_opened(http):
    demo = confirmed_outdoor_course(http)
    assert inject(demo, params=DRY).status_code == 200
    assert open_proposals(demo) == []
    assert len(events(demo, "situation.detected")) == 1


@pytest.mark.parametrize("kind, params", [
    ("rain", {}), ("rain", {"start": "12:00", "end": "10:00", "prob": 90}), ("delay", {"minutes": 0}),
    ("hours", {"place_id": "fx-gallery", "close": "25:00"}), ("rest", {"minutes": 5}),
])
def test_bad_params_change_nothing(http, kind, params):
    demo = confirmed_outdoor_course(http)
    before, count = contexts.get(demo.trip_id), len(proposals(demo))
    response = inject(demo, kind, params)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert contexts.get(demo.trip_id) is before
    assert len(proposals(demo)) == count and events(demo, "situation.detected") == []


def test_same_request_is_answered_without_computing_again(http, monkeypatch):
    demo, calls = confirmed_outdoor_course(http), []
    replan_with(monkeypatch, lambda real, *args: calls.append(args) or real(*args))
    first, second = inject(demo, request_id="flow-same"), inject(demo, request_id="flow-same")
    assert (first.json()["replayed"], second.json()["replayed"]) == (False, True)
    assert len(calls) == 1 and len(open_proposals(demo)) == 1
    assert len(events(demo, "situation.detected")) == 1


def test_a_second_injection_replaces_the_open_proposal(http):
    demo = confirmed_outdoor_course(http)
    inject(demo)
    [first] = open_proposals(demo)
    assert inject(demo).status_code == 200
    [second] = open_proposals(demo)
    assert second.id != first.id and demo.proposal_status(first.id) == "stale"


def test_without_a_confirmed_course_the_request_is_only_accepted(http):
    demo = Demo(http)
    response = inject(demo, params={})
    assert response.status_code == 200 and proposals(demo) == []
    assert events(demo, "situation.detected") == []


def test_two_confirmed_trips_cannot_be_chosen(http):
    first, second = confirmed_outdoor_course(http), confirmed_outdoor_course(http)
    response = inject(first)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert open_proposals(first) == open_proposals(second) == []
    second.post("/v1/trips/%s/end" % second.trip_id)  # 끝난 여행은 세지 않는다
    assert inject(first).status_code == 200 and len(open_proposals(first)) == 1


def test_course_changed_while_computing_opens_nothing(http, monkeypatch):
    demo = confirmed_outdoor_course(http)

    def confirm_another_course(real, *args):
        draft = real(*args)
        with main.core.store.transaction():
            record = main.core.store.get_trip(demo.trip_id)
            record.trip = record.trip.model_copy(update={"itinerary_version": 2})
        return draft

    replan_with(monkeypatch, confirm_another_course)
    response = inject(demo)
    assert (response.status_code, response.json()["code"]) == (409, "STALE_VERSION")
    assert open_proposals(demo) == [] and events(demo, "situation.detected") == []


def test_slow_engine_and_route_failure_are_not_500(http, monkeypatch):
    demo = confirmed_outdoor_course(http)

    def slow(real, *args):
        time.sleep(0.3)
        return real(*args)

    def no_route(real, *args):
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "장소·경로 정보를 가져오지 못했습니다")

    monkeypatch.setattr(main.core, "engine_timeout_s", 0.05)
    for fake in (slow, no_route):
        with monkeypatch.context() as patch:
            replan_with(patch, fake)
            response = inject(demo)
        assert (response.status_code, response.json()["code"]) == (503, "PROVIDER_UNAVAILABLE")
        assert open_proposals(demo) == []


# --- 여행 모드 밖의 상황 주입 --------------------------------------------------------


def set_mode(demo, mode):
    demo.http.put("/v1/sessions/%s/mode" % demo.session,
                  json={"request_id": new_id("flow-mode"), "mode": mode}).raise_for_status()


def situation_pending(demo):
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id).situation_pending


@pytest.mark.parametrize("mode", ["daily", "care"])
def test_outside_travel_mode_a_situation_is_refused(http, mode):
    demo = confirmed_outdoor_course(http)
    set_mode(demo, mode)
    before, count = contexts.get(demo.trip_id), len(proposals(demo))

    response = inject(demo, request_id="flow-outside-" + mode)
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert contexts.get(demo.trip_id) is before and not situation_pending(demo)
    assert len(proposals(demo)) == count and events(demo, "situation.detected") == []

    set_mode(demo, "travel")  # 거절은 저장되지 않는다: 같은 요청을 여행 모드에서 다시 보내면 적용한다
    assert inject(demo, request_id="flow-outside-" + mode).status_code == 200
    assert [p.trigger for p in open_proposals(demo)] == ["rain"]


def test_a_trip_outside_travel_mode_is_not_a_situation_target(http):
    idle, travelling = confirmed_outdoor_course(http), confirmed_outdoor_course(http)
    set_mode(idle, "daily")
    assert inject(travelling).status_code == 200
    assert len(open_proposals(travelling)) == 1 and open_proposals(idle) == []


def test_leaving_travel_mode_while_computing_opens_nothing(http, monkeypatch):
    demo = confirmed_outdoor_course(http)

    def leave(real, *args):
        draft = real(*args)
        main.core.change_mode(demo.session, s.ModeChange(request_id=new_id("flow-leave"), mode="daily"))
        return draft

    replan_with(monkeypatch, leave)
    assert inject(demo).status_code == 200
    assert open_proposals(demo) == [] and not situation_pending(demo)
    assert len(events(demo, "situation.detected")) == 1  # 비는 여행에 남는다


# --- 3. 번호 선택 → 코스 초안 ---------------------------------------------------------


def listed_trip(http):
    demo = Demo(http)
    return demo, recommended(demo)


@pytest.mark.pipeline
def test_number_then_yes_confirms_the_course(http):
    demo, listed = listed_trip(http)
    reply = demo.say("1번으로 해줘", list_version=listed["list_version"])
    assert (reply.template_id, reply.text) == ("ask.confirm_course", "이 코스로 확정할까요?")

    [proposal] = open_proposals(demo)
    assert reply.pending_question.proposal_id == proposal.id
    assert [x.place_id for x in proposal.proposed.stops] == [listed["candidates"][0]["place_id"]]
    assert itinerary_version(demo) == 0  # 번호를 말한 것만으로는 확정되지 않는다

    assert demo.say("응", proposal_id=proposal.id).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
    assert itinerary_version(demo) == 1


@pytest.mark.pipeline
def test_number_after_a_condition_change_rereads_the_list(http):
    demo, listed = listed_trip(http)
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("flow-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}],
    }).raise_for_status()
    assert demo.say("1번으로 해줘", list_version=listed["list_version"]).template_id == "clarify.reread_list"
    assert proposals(demo) == []


def select_intent(*ranks):
    return s.Intent(type=s.IntentType.SELECT_CANDIDATE, slots={"ranks": list(ranks)}, confidence=1.0, source="rule")


def heard_as(monkeypatch, intent):
    """규칙에 없는 말(여러 번호 등)은 LLM이 해석한다. 그 결과만 대신 넣는다."""
    m2 = stubs.load("m2")

    async def understand(text, ctx):
        return intent

    monkeypatch.setattr(m2, "understand", understand)


@pytest.mark.pipeline
def test_number_out_of_range_opens_nothing(http, monkeypatch):
    demo, listed = listed_trip(http)
    # 규칙은 목록에 없는 번호를 말 이해에서 되묻는다
    reply = demo.say("9번으로 해줘", list_version=listed["list_version"])
    assert reply.template_id == "clarify.rank_out_of_range"
    heard_as(monkeypatch, select_intent(1, 9))
    assert demo.say("일 번이랑 구 번", list_version=listed["list_version"]).template_id == "clarify.reread_list"
    assert proposals(demo) == []


@pytest.mark.pipeline
def test_several_numbers_are_planned_in_the_spoken_order(http, monkeypatch):
    demo, listed = listed_trip(http)
    real, asked = planner().plan, []
    monkeypatch.setattr(planner(), "plan", lambda stops, ledger: asked.append(stops) or real(stops, ledger))
    heard_as(monkeypatch, select_intent(2, 1, 2))
    assert demo.say("2번 1번", list_version=listed["list_version"]).template_id == "ask.confirm_course"
    assert asked == [[listed["candidates"][1]["place_id"], listed["candidates"][0]["place_id"]]]
    [proposal] = open_proposals(demo)
    assert sorted(x.place_id for x in proposal.proposed.stops) == sorted(asked[0])


@pytest.mark.pipeline
def test_list_changed_while_planning_opens_no_draft_and_asks_nothing(http, monkeypatch):
    demo, listed = listed_trip(http)
    real = planner().plan

    def recommend_again(stops, ledger):
        asyncio.run(main.core.recommend(demo.trip_id, s.RecommendRequest(
            request_id=new_id("flow-again"), base_version=ledger.version), main.fixed_recommend))
        return real(stops, ledger)

    monkeypatch.setattr(planner(), "plan", recommend_again)
    reply = demo.say("1번으로 해줘", list_version=listed["list_version"])
    assert (reply.template_id, reply.pending_question) == ("clarify.reread_list", None)
    assert proposals(demo) == []
    assert demo.say("응").template_id != "ack.approved" and itinerary_version(demo) == 0


@pytest.mark.pipeline
def test_course_failure_opens_nothing_and_asks_nothing(http, monkeypatch):
    demo, listed = listed_trip(http)

    def broken(stops, ledger):
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "장소·경로 정보를 가져오지 못했습니다")

    monkeypatch.setattr(planner(), "plan", broken)
    reply = demo.say("1번으로 해줘", list_version=listed["list_version"])
    assert (reply.template_id, reply.pending_question) == ("course.failed", None)
    assert proposals(demo) == []
