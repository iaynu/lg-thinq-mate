"""개발 C 어댑터의 계약 1.5.1 맞춤: 자정을 넘는 시각(due_at), similar·route 인자.

STUB_MODE=m3,m7(실제 엔진, 양평 fixture), TRAVEL_SIM_START 2026-12-19 10:00. 외부 연결은 없다."""

import inspect
import itertools
from datetime import datetime

import pytest

import schemas as s
import stubs
from app import main
from app.core import apply_patch
from app.errors import ApiError
from app.times import due_at
from stubs import m4 as stub_m4
from stubs import m5 as stub_m5
from travel.context import KST, contexts

_ids = itertools.count(1)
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
    ("00:00", "02:00", (at(20, 0), at(20, 2))),
    ("13:00", "15:00", (at(19, 13), at(19, 15))),
])
def test_injected_rain_across_midnight(start, end, expected):
    assert injected_rain(start, end) == {expected}


@pytest.mark.parametrize("start, end", [("15:00", "14:00"), ("00:00", "00:00"), ("23:00", "06:00")])
def test_injected_rain_out_of_order_is_still_refused(start, end):
    with pytest.raises(ApiError) as failed:
        injected_rain(start, end)
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR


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
