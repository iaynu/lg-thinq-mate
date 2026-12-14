"""상황 변경안 고르기(planner._situation): 비·영업시간은 빈 코스를 내지 않고, 실내로 바꾸는 안을 빼기보다 먼저 낸다."""

import pytest

from app.errors import ApiError
from test_engine_connect import RAIN, ledger, planner
from travel.context import contexts


@pytest.fixture(autouse=True)
def real_engine(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")


def course_of(*ids):
    trip = ledger(return_by="18:00", weather={"avoid": "rain"}, hours="open_during_visit")
    return trip, planner().plan(list(ids), trip)


def stop_ids(draft):
    return [x.place_id for x in draft["proposed"].stops]


def only_places(trip, *ids):
    contexts.edit(trip.trip_id, lambda ctx: {"places": {i: ctx.places[i] for i in ids}})


def test_rain_swaps_the_only_outdoor_stop_for_an_indoor_one():
    trip, course = course_of("fx-riverwalk")
    draft = planner().replan(RAIN, course, trip)
    [added] = stop_ids(draft)
    assert added != "fx-riverwalk" and contexts.get(trip.trip_id).places[added].indoor.value is True
    assert draft["diff"]["removed_place_ids"] == ["fx-riverwalk"]


@pytest.mark.parametrize("event", [RAIN, {"kind": "hours", "params": {"place_id": "fx-riverwalk", "close": "10:30"}}])
def test_no_empty_course_when_nothing_can_replace_the_stop(event):
    trip, course = course_of("fx-riverwalk")
    only_places(trip, "fx-riverwalk")
    with pytest.raises(ApiError) as failed:
        planner().replan(event, course, trip)
    assert failed.value.reason == "no_solution"


def test_visited_stops_do_not_count_as_remaining():
    trip, course = course_of("fx-gallery", "fx-riverwalk")
    stops = [x.model_copy(update={"visited": x.place_id == "fx-gallery"}) for x in course.stops]
    only_places(trip, "fx-gallery", "fx-riverwalk")
    with pytest.raises(ApiError) as failed:  # 남는 것이 다녀온 곳뿐인 안은 내지 않는다
        planner().replan(RAIN, course.model_copy(update={"stops": stops}), trip)
    assert failed.value.reason == "no_solution"


def test_long_delay_still_proposes_going_straight_home():
    trip, course = course_of("fx-riverwalk")
    draft = planner().replan({"kind": "delay", "params": {"minutes": 400}}, course, trip)
    assert stop_ids(draft) == [] and draft["reason"] == "지연으로 바로 귀가"


def test_rain_keeps_the_stop_it_does_not_hit():
    trip, course = course_of("fx-gallery", "fx-riverwalk")
    draft = planner().replan(RAIN, course, trip)
    assert "fx-gallery" in stop_ids(draft) and "fx-riverwalk" not in stop_ids(draft)
    assert len(stop_ids(draft)) == 2  # 빼지 않고 실내로 바꾼다
