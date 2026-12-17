"""개발 C 어댑터의 계약 1.5.1 맞춤: 자정을 넘는 시각(due_at), Stop.place, similar·route 인자.

STUB_MODE=m3,m7(실제 엔진, 양평 fixture), TRAVEL_SIM_START 2026-12-19 10:00. 외부 연결은 없다."""

import inspect
import itertools
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
from app import main
from app.core import apply_patch
from app.errors import ApiError
from app.times import due_at
from stubs import m4 as stub_m4
from stubs import m5 as stub_m5
from test_ask_questions import press
from test_destination_voice import Voice
from test_mvp_flow import inject, open_proposals
from travel.context import KST, contexts
from travel.engine.schemas import OpenInterval

_ids = itertools.count(1)
DESTINATION = {"place_id": "kakao:test-destination", "name": "양평", "area": "both"}
CAFE_DESTINATION = {"place_id": "fx-cafe", "name": "가상 강변 카페", "area": "both"}
COURSE = ["fx-gallery", "fx-riverwalk"]


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


@pytest.fixture(autouse=True)
def real_engine(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    start_at(monkeypatch, "10:00")
    main.state.clear()


def start_at(monkeypatch, clock_text):
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T%s:00+09:00" % clock_text)


def planner():
    return stubs.load("m5")


def new_trip_id():
    return "c151-%d" % next(_ids)


def said(now, **values):
    """서버가 저장하는 모양의 원장: apply_patch가 now 기준으로 due_at을 정한다."""
    sets = [s.TripConditionInput(key=k, value=v, scope="trip", source="utterance") for k, v in values.items()]
    empty = s.ConditionLedger(trip_id=new_trip_id(), version=1, conditions=[])
    return apply_patch(empty, sets, [], now)


def without_due_at(ledger):
    """due_at이 없던 옛 원장 값."""
    return ledger.model_copy(update={"conditions": [c.model_copy(update={"due_at": None}) for c in ledger.conditions]})


def state(itinerary, key):
    [found] = [c for c in itinerary.checks if c.key == key]
    return found.state, found.reason_code


# --- 1. 자정 귀가 -------------------------------------------------------------------


@pytest.mark.parametrize("ledger_of", [lambda x: x, without_due_at], ids=["due_at", "old"])
def test_midnight_return_is_met_for_an_early_course(ledger_of):
    course = planner().plan(COURSE, ledger_of(said(at(19, 10), return_by="00:00")))
    assert course.return_eta < at(20, 0)
    assert state(course, "return_by") == ("met", "return_ok")


@pytest.mark.parametrize("ledger_of", [lambda x: x, without_due_at], ids=["due_at", "old"])
def test_late_course_still_violates_an_evening_return(monkeypatch, ledger_of):
    start_at(monkeypatch, "15:00")
    course = planner().plan(COURSE, ledger_of(said(at(19, 15), return_by="18:00")))
    assert course.return_eta > at(19, 18)
    assert state(course, "return_by") == ("violated", "return_late")


def test_passed_due_at_is_not_moved_to_tomorrow(monkeypatch):
    """귀가 18:00은 10:00에 정했고 지금은 18:30이다. 원장의 날짜(오늘)를 그대로 읽는다."""
    ledger = said(at(19, 10), return_by="18:00")
    start_at(monkeypatch, "18:30")
    assert state(planner().plan(COURSE, ledger), "return_by") == ("violated", "return_late")


def test_old_value_without_due_at_follows_the_server_rule(monkeypatch):
    """due_at이 없는 값은 서버(app.times.due_at)처럼 지금 이후 처음 오는 그 시각이다: 18:30의 "18:00"은 내일이다."""
    ledger = without_due_at(said(at(19, 10), return_by="18:00"))
    start_at(monkeypatch, "18:30")
    assert due_at("18:00", at(19, 18, 30)) == at(20, 18)
    assert state(planner().plan(COURSE, ledger), "return_by") == ("met", "return_ok")


@pytest.mark.parametrize("ledger_of", [lambda x: x, without_due_at], ids=["due_at", "old"])
@pytest.mark.parametrize("arrive", ["15:00", "00:00"])
def test_arrival_and_midnight_return_together(ledger_of, arrive):
    back = "00:00" if arrive == "15:00" else "01:00"
    ledger = said(at(19, 10), destination=CAFE_DESTINATION, arrive_by=arrive, return_by=back)
    course = planner().plan(["fx-cafe"], ledger_of(ledger))
    assert state(course, "arrive_by") == ("met", "arrive_ok")
    assert state(course, "return_by") == ("met", "return_ok")


def injected_hours(close, ledger, course):
    event = {"kind": "hours", "params": {"place_id": "fx-gallery", "close": close}}
    return planner().replan(event, course, ledger)


@pytest.mark.parametrize("close", ["00:00", "01:00"])
def test_injected_close_after_midnight_keeps_the_place_open(close):
    ledger = said(at(19, 10), return_by="00:00")
    course = planner().plan(COURSE, ledger)
    with pytest.raises(ApiError) as failed:
        injected_hours(close, ledger, course)
    assert failed.value.reason == "no_violation"
    assert contexts.get(ledger.trip_id).injected_close["fx-gallery"].astimezone(KST).day == 20


@pytest.mark.parametrize("sim, close", [("10:00", "09:00"), ("10:00", "11:00"), ("12:00", "11:00")])
def test_injected_close_in_the_daytime_is_still_today(monkeypatch, sim, close):
    start_at(monkeypatch, sim)
    ledger = said(at(19, int(sim[:2])), return_by="00:00")
    course = planner().plan(COURSE, ledger)
    draft = injected_hours(close, ledger, course)
    assert "fx-gallery" not in [x.place_id for x in draft["proposed"].stops]
    assert contexts.get(ledger.trip_id).injected_close["fx-gallery"].astimezone(KST).day == 19


@pytest.mark.parametrize("close, day_hour", [("01:00", (19, 1)), ("00:00", (19, 0))])
def test_injected_close_belongs_to_the_session_open_since_last_evening(monkeypatch, close, day_hour):
    """00:30에 시작한 여행. 전시관은 전날 18:00부터 03:00까지 영업 중이고 오늘 밤에도 연다.
    새벽 마감은 지금 영업 중인 구간의 것이다: 하루 뒤(20일)로 밀면 닫는 것이 숨는다."""
    start_at(monkeypatch, "00:30")
    ledger = said(at(19, 0, 30), return_by="06:00")
    gallery = contexts.get(ledger.trip_id).places["fx-gallery"]
    hours = gallery.hours.model_copy(update={"value": [
        OpenInterval(open=at(18, 18), close=at(19, 3)), OpenInterval(open=at(19, 18), close=at(20, 3))]})
    contexts.add_places(ledger.trip_id, [gallery.model_copy(update={"hours": hours})])
    course = planner().plan(["fx-gallery", "fx-riverwalk"], ledger)
    assert all(c.state != "violated" for c in course.checks if c.key == "hours")
    draft = injected_hours(close, ledger, course)
    assert "fx-gallery" not in [x.place_id for x in draft["proposed"].stops]
    assert contexts.get(ledger.trip_id).injected_close["fx-gallery"] == at(*day_hour)


def injected_rain(start, end):
    ledger = said(at(19, 10), return_by="00:00")
    course = planner().plan(COURSE, ledger)
    event = {"kind": "rain", "params": {"start": start, "end": end, "prob": 90}}
    try:
        planner().replan(event, course, ledger)
    except ApiError as exc:
        if exc.code != s.ErrorCode.INVALID_STATE:  # 밤비는 낮 코스를 바꾸지 않는다(no_violation)
            raise
    return {(x.start, x.end) for x in contexts.get(ledger.trip_id).injected_weather}


@pytest.mark.parametrize("start, end, expected", [
    ("22:00", "00:00", (at(19, 22), at(20, 0))),
    ("23:00", "01:00", (at(19, 23), at(20, 1))),
    ("18:00", "05:59", (at(19, 18), at(20, 5, 59))),
    ("00:00", "02:00", (at(20, 0), at(20, 2))),
    ("13:00", "15:00", (at(19, 13), at(19, 15))),
])
def test_injected_rain_across_midnight(start, end, expected):
    assert injected_rain(start, end) == {expected}


@pytest.mark.parametrize("start, end", [("15:00", "14:00"), ("00:00", "00:00"), ("23:00", "06:00"),
                                        ("05:00", "03:00"), ("15:00", "05:00"), ("17:59", "00:00")])
def test_injected_rain_out_of_order_is_still_refused(start, end):
    with pytest.raises(ApiError) as failed:
        injected_rain(start, end)
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR


# --- 2. Stop.place · 앱 API ---------------------------------------------------------


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def post(http, url, **body):
    response = http.post(url, json={"request_id": "c151-req-%d" % next(_ids), **body})
    assert response.status_code < 300, response.text
    return response.json()


def confirmed_course(http, **conditions):
    """조건 저장 → 추천 → 코스 초안 → 확정. (여행 ID, 추천 응답, 초안, 확정본)."""
    trip_id = post(http, "/v1/trips", session_id="c151-session-%d" % next(_ids))["id"]
    sets = [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in conditions.items()]
    patched = http.patch("/v1/trips/%s/conditions" % trip_id,
                         json={"request_id": "c151-req-%d" % next(_ids), "base_version": 1, "set": sets})
    assert patched.status_code == 200, patched.text
    listed = post(http, "/v1/trips/%s/recommend" % trip_id, base_version=2)
    draft, itinerary = draft_and_approve(http, trip_id, listed, COURSE, 0)
    return trip_id, listed, draft, itinerary


def draft_and_approve(http, trip_id, listed, place_ids, base_version):
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    proposal = post(http, "/v1/itineraries", trip_id=trip_id, candidate_ids=[ids[p] for p in place_ids],
                    list_version=listed["list_version"])["proposal"]
    decided = post(http, "/v1/itineraries/%s/approve" % proposal["itinerary_id"], base_version=base_version,
                   proposal_id=proposal["id"], input_mode="touch")
    return proposal, decided["itinerary"]


def names(itinerary):
    return [x["place"] and x["place"]["name"] for x in itinerary["stops"]]


def test_app_flow_with_midnight_return_and_place_names(http):
    trip_id, listed, draft, confirmed = confirmed_course(http, return_by="00:00", destination=DESTINATION)
    ledger = http.get("/v1/trips/%s/conditions" % trip_id).json()
    [condition] = [c for c in ledger["conditions"] if c["key"] == "return_by"]
    assert condition["due_at"] == "2026-12-20T00:00:00+09:00"
    for candidate in listed["candidates"]:
        assert all(c["state"] != "violated" for c in candidate["checks"] if c["key"] == "return_by")
    for itinerary in (draft["proposed"], confirmed):
        [check] = [c for c in itinerary["checks"] if c["key"] == "return_by"]
        assert (check["state"], check["reason_code"]) == ("met", "return_ok")
        assert sorted(names(itinerary)) == ["가상 강변 산책로", "가상 전시관"]
    assert {x["place"]["data_source"] for x in confirmed["stops"]} == {"team"}


def test_replan_and_revert_proposals_carry_place_names(http):
    trip_id, listed, _, first = confirmed_course(http, return_by="00:00", weather={"avoid": "rain"},
                                                 destination=DESTINATION)
    post(http, "/v1/demo/inject", kind="rain", params={"start": "10:00", "end": "16:00", "prob": 90}, simulated=True)
    [changed] = [p for p in main.core.proposals(trip_id) if p.status == "open"]
    assert changed.trigger == "rain" and changed.proposed.stops
    assert all(x.place is not None and x.place.name for x in changed.proposed.stops)

    post(http, "/v1/proposals/%s/decision" % changed.id, decision="reject", base_version=1, input_mode="touch")
    draft_and_approve(http, trip_id, listed, ["fx-riverwalk"], 1)
    reverted = post(http, "/v1/trips/%s/revert" % trip_id, base_version=2)["proposal"]
    assert reverted["trigger"] == "revert"
    assert sorted(names(reverted["proposed"])) == sorted(names(first))
    assert all(names(reverted["proposed"]))


@pytest.mark.pipeline
def test_midnight_button_then_reorder_depart_and_nearby(http):
    """main의 새 길(준비 질문의 [자정], 순서 바꾸기, 출발, 근처 들르기)에서도 자정 귀가를 지키고 장소 이름이 남는다."""
    voice = Voice(http)
    voice.start_with_destination()  # 목적지 우선 흐름(1.5.3: 말로 시작하면 동행을 먼저 묻는다)
    voice.say("양평")
    asked = voice.post("/v1/trips/%s/ask" % voice.trip_id, key="return_by")["reply"]["pending_question"]
    assert "00:00" in [c["value"] for c in asked["choices"]]
    press(voice, "00:00", asked["question_id"])
    [home] = [c for c in voice.ledger()["conditions"] if c["key"] == "return_by"]
    assert datetime.fromisoformat(home["due_at"]).astimezone(KST) == at(20, 0)

    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    voice.draft([ids[x] for x in COURSE], listed["list_version"])
    [draft] = open_proposals(voice)
    voice.say("순서 바꿔줘", proposal_id=draft.id)
    [turned] = open_proposals(voice)
    assert [x.place_id for x in turned.proposed.stops] == [x.place_id for x in draft.proposed.stops][::-1]
    assert voice.say("응", proposal_id=turned.id).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
    assert voice.say("다음 목적지로 가자").template_id == "ack.depart"
    assert inject(voice, "nearby", {}).status_code == 200
    [near] = open_proposals(voice)
    assert near.trigger == "nearby" and "fx-bakery" in [x.place_id for x in near.proposed.stops]
    for course in (draft.proposed, turned.proposed, near.proposed):
        assert all(x.place and x.place.name for x in course.stops)
        assert [c.state for c in course.checks if c.key == "return_by"] == ["met"]


def test_stop_without_a_known_name_has_no_place():
    ledger = said(at(19, 10))
    places = contexts.get(ledger.trip_id).places
    contexts.add_places(ledger.trip_id, [places["fx-gallery"].model_copy(update={"name": None})])
    course = planner().plan(COURSE, ledger)
    assert {x.place_id: x.place and x.place.name for x in course.stops} == {
        "fx-gallery": None, "fx-riverwalk": "가상 강변 산책로"}


# --- 3. 인자 모양 -------------------------------------------------------------------


@pytest.mark.parametrize("slot, name, stub", [("m4", "similar", stub_m4), ("m5", "route", stub_m5)])
def test_signature_matches_the_stub(slot, name, stub):
    real = getattr(stubs.load(slot), name)
    assert list(inspect.signature(real).parameters) == list(inspect.signature(getattr(stub, name)).parameters)


@pytest.mark.parametrize("call", [
    lambda ledger: stubs.load("m4").similar(None, [], ledger), lambda ledger: planner().route(None, ledger),
])
def test_unconnected_functions_still_fail_clearly(call):
    with pytest.raises(ApiError) as failed:
        call(said(at(19, 10)))
    assert failed.value.code == s.ErrorCode.INVALID_STATE
    assert "원장" not in failed.value.message and "여행 ID" not in failed.value.message
