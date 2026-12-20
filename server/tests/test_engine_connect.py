"""개발 C 엔진 연결 테스트(STUB_MODE=m3,m7): 계약 변환, 여행별 문맥, 상황 주입, REST 흐름. fixture 공급자만 쓴다."""

import asyncio
import itertools
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytest
from pydantic import TypeAdapter

import schemas as s
import stubs
from app import clock
from app.errors import ApiError
from gate_helpers import client
from travel.context import KST, contexts
from travel.engine import PlaceInfo, SimClock
from travel.engine.schemas import GeoPoint
from travel.providers import FixtureProviders
from travel.providers.interface import PlaceHit, RouteCell, RouteMatrix

_ids = itertools.count(1)
YANGPYEONG = {"place_id": "kakao:test-destination", "name": "양평", "area": "both"}
STARTED = datetime(2026, 12, 19, 10, 0, tzinfo=KST)


@pytest.fixture(autouse=True)
def real_engine(monkeypatch):
    """실제 엔진을 켜고 여행 문맥이 2026-12-19 10:00(시연 시각)에서 시작하게 한다."""
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")


def ledger(trip_id=None, version=3, **values):
    """조건 원장. 값이 (값, 여유)이면 margin_min도 넣는다."""
    conditions = []
    for key, value in values.items():
        value, margin = value if isinstance(value, tuple) else (value, None)
        conditions.append(s.TripCondition(key=key, value=value, scope="trip", source="utterance", margin_min=margin,
                                          updated_at=STARTED, version=version))
    return s.ConditionLedger(trip_id=trip_id or "ec-%d" % next(_ids), version=version, conditions=conditions)


def recommend(snapshot, saved=()):
    return stubs.load("m4").recommend(snapshot, list(saved), [])


def planner():
    return stubs.load("m5")


def by_place(candidates):
    return {c.place_id: c for c in candidates}


def check_of(item, key):
    [found] = [c for c in item.checks if c.key == key]
    return found


def fail_provider(trip_id, **fail):
    ctx = contexts.get(trip_id)
    contexts.update(trip_id, providers=FixtureProviders(fail=fail))
    return ctx


def blank_cafe_hours(trip_id):
    """카페는 11:00에 열어 10:00 출발이면 도착할 때 닫혀 있다. 그 밖의 것을 보는 테스트는 영업시간을 비운다."""
    cafe = contexts.get(trip_id).providers.place("fx-cafe")  # 검색 결과와 장소표가 같은 객체를 본다
    cafe.hours = type(cafe.hours)()


# --- 추천: 계약 모양 ---------------------------------------------------------------


def test_candidates_match_contract():
    trip = ledger(return_by="18:00", destination=YANGPYEONG)
    blank_cafe_hours(trip.trip_id)
    found = recommend(trip)
    TypeAdapter(list[s.Candidate]).validate_python([c.model_dump() for c in found])
    assert 0 < len(found) <= 5
    assert all(c.place and c.place.name for c in found)
    assert [c.rank for c in found] == list(range(1, len(found) + 1))
    # 목적지는 판정 조건이 아니다. 영업시간은 말하지 않아도 확인한다
    assert {c.key for c in found[0].checks} == {"return_by", "hours"}

    bakery, cafe = by_place(found)["fx-bakery"], by_place(found)["fx-cafe"]
    assert (bakery.origin, bakery.area, bakery.travel_min) == ("saved_exact", None, 50)
    assert bakery.place.model_dump(exclude_none=True) == {"name": "가상 소금빵 빵집", "data_source": "video", "category": "빵집",
                                         "as_of": date(2026, 12, 8)}
    assert (cafe.origin, cafe.area, cafe.travel_min) == ("destination_area", "near_destination", 54)  # 3200초 올림
    assert (cafe.place.data_source, cafe.detour_min) == ("team", 2)  # 100초 올림


def test_on_route_area_uses_corridor_only():
    found = by_place(recommend(ledger(return_by="18:00", destination={**YANGPYEONG, "area": "on_route"})))
    assert (found["fx-cafe"].origin, found["fx-cafe"].area) == ("destination_area", "on_route")
    assert "fx-museum" not in found  # 우회 한도(5분)를 넘는다
    assert check_of(found["fx-cafe"], "return_by").state == "unknown"  # 코스에 넣기 전에는 귀가 시각을 모른다


def test_without_destination_saved_and_discover_in_themes_and_no_detour():
    """목적지가 없으면 찜 + 출발 위치 주변 검색(discover)을 묶음(theme)으로 낸다. 우회·위치 구분은 없다."""
    found = recommend(ledger())
    origins = {c.place_id: c.origin for c in found}
    assert {p for p, o in origins.items() if o != "discover"} == {"fx-bakery", "fx-gallery"}
    assert set(origins.values()) == {"saved_exact", "preloaded", "discover"}  # 전시관은 사전 적재(찜)다
    assert all(c.theme for c in found)
    assert all(c.detour_min is None and c.area is None for c in found)


def test_saved_argument_replaces_context_saved():
    def place(place_id, status="confirmed"):
        return s.ExtractedPlace(id="x-" + place_id, content_ids=[], status=status, place_id=place_id, name="이름",
                                method="auto")
    found = recommend(ledger(), [place("fx-cafe"), place("fx-museum", "rejected"), place("없는-곳")])
    saved = [(c.place_id, c.origin, c.place.data_source) for c in found if c.origin == "saved_exact"]
    assert saved == [("fx-cafe", "saved_exact", "video")]   # 문맥의 찜(빵집·전시관)은 찜이 아니라 검색으로만 나온다
    assert {c.origin for c in found if c.place_id in ("fx-bakery", "fx-gallery", "fx-museum")} == {"discover"}


def test_nameless_place_is_not_recommended():
    trip = ledger()
    places = contexts.get(trip.trip_id).places
    contexts.add_places(trip.trip_id, [places["fx-bakery"].model_copy(update={"name": None})])
    contexts.get(trip.trip_id).providers.place("fx-bakery").name = None  # 검색 결과도 이름이 없다
    found = [c.place_id for c in recommend(trip)]
    assert "fx-bakery" not in found and "fx-gallery" in found


def test_detour_is_null_once_a_course_was_drafted():
    trip = ledger(destination=YANGPYEONG)
    blank_cafe_hours(trip.trip_id)
    assert by_place(recommend(trip))["fx-cafe"].detour_min == 2
    planner().plan(["fx-bakery"], trip)
    assert by_place(recommend(trip))["fx-cafe"].detour_min is None


def test_unlocated_destination_is_an_error_not_a_plain_list():
    with pytest.raises(ApiError) as failed:
        recommend(ledger(destination={"place_id": "kakao:unknown", "name": "모르는 곳", "area": "both"}))
    assert failed.value.code == s.ErrorCode.NOT_FOUND


def test_destination_by_coordinates():
    trip = ledger(destination={"place_id": "p", "name": "좌표만", "area": "near_destination", "lat": 37.4915, "lng": 127.4875})
    assert "fx-riverwalk" in by_place(recommend(trip))


# --- 시각 조건 ---------------------------------------------------------------------


def test_return_by_hhmm_is_judged_on_trip_date():
    check = check_of(by_place(recommend(ledger(return_by="18:00")))["fx-bakery"], "return_by")
    assert (check.state, check.reason_code, check.basis_clock) == ("met", "return_ok", "sim")
    assert "12:00" in check.evidence and "18:00" in check.evidence  # 10:00 + 50분 + 20분 + 50분
    assert check.fetched_at == check.basis_time  # 계산한 판정에는 조회 시각이 없다(임시)


def test_past_return_by_is_violated_not_moved_to_tomorrow():
    """09:00 전에 정한 귀가 09:00(원장 due_at이 오늘)은 10:00에는 지났다. due_at이 없는 옛 값은 test_contract_151_c.py."""
    trip = ledger(return_by="09:00")
    trip.conditions[0].due_at = STARTED.replace(hour=9)
    check = check_of(recommend(trip)[0], "return_by")
    assert (check.state, check.reason_code) == ("violated", "return_late")


@pytest.mark.parametrize("value", ["여섯 시", "25:00", "6:00", 18, ["18:00"]])
def test_unreadable_time_is_unknown(value):
    check = check_of(recommend(ledger(return_by=value))[0], "return_by")
    assert (check.state, check.reason_code) == ("unknown", "invalid_condition_value")


@pytest.mark.parametrize("value,state,reason,flags", [
    # 빵집: 10:00 + 50분 + 체류 20분 + 목적지까지 16분 40초 = 11:26:40
    ("12:00", "met", "arrive_ok", []),
    (("11:37", None), "met", "arrive_ok", []),
    (("11:36", None), "met", "arrive_margin_short", ["margin_short"]),
    (("11:36", 5), "met", "arrive_ok", []),
    ("11:26", "violated", "arrive_late", []),
])
def test_arrive_by_states(value, state, reason, flags):
    trip = ledger(arrive_by=value, destination=YANGPYEONG)
    check = check_of(by_place(recommend(trip))["fx-bakery"], "arrive_by")
    assert (check.state, check.reason_code, check.flags) == (state, reason, flags)


def test_arrive_by_unknown_without_destination_or_eta():
    assert check_of(recommend(ledger(arrive_by="15:00"))[0], "arrive_by").state == "unknown"
    trip = ledger(arrive_by="15:00", destination=YANGPYEONG)
    fail_provider(trip.trip_id, route="network")
    assert check_of(recommend(trip)[0], "arrive_by").state == "unknown"
    # 코스에 목적지가 없으면 목적지 도착 시각을 지어내지 않는다
    assert check_of(planner().plan(["fx-bakery"], ledger(arrive_by="15:00", destination=YANGPYEONG)), "arrive_by").state \
        == "unknown"


def test_arrive_by_when_destination_is_a_stop():
    cafe = {"place_id": "fx-cafe", "name": "가상 강변 카페", "area": "both"}
    trip = ledger(arrive_by="11:00", destination=cafe)
    check = check_of(by_place(recommend(trip))["fx-cafe"], "arrive_by")
    assert check.state == "met" and "10:53" in check.evidence  # 후보가 목적지 자체: 체류를 더하지 않는다
    assert check_of(planner().plan(["fx-cafe"], trip), "arrive_by").state == "met"


@pytest.mark.parametrize("values", [
    {"place_type": 3}, {"max_distance": {"m": "가까이", "basis": "total"}}, {"companions": ["a"]}, {"weather": 1},
    {"hours": {}}, {"parking": "응"}, {"crowd": 5}, {"walking": []},
])
def test_odd_condition_values_do_not_crash(values):
    assert all(c.checks[0].state in ("unknown", "not_applicable", "met", "violated") for c in recommend(ledger(**values)))


# --- 실패 --------------------------------------------------------------------------


def test_route_failure_leaves_travel_min_null():
    trip = ledger(return_by="18:00", destination=YANGPYEONG)
    fail_provider(trip.trip_id, route="timeout")
    found = recommend(trip)
    assert found and all(c.travel_min is None and c.detour_min is None for c in found)
    assert {check_of(c, "return_by").state for c in found} == {"unknown"}


@pytest.mark.parametrize("kind,code", [("timeout", "PROVIDER_UNAVAILABLE"), ("network", "PROVIDER_UNAVAILABLE"),
                                       ("auth", "PROVIDER_UNAVAILABLE"), ("quota", "PROVIDER_RATE_LIMITED")])
def test_provider_failures_become_contract_errors(kind, code):
    trip = ledger(destination=YANGPYEONG)
    itinerary = planner().plan(["fx-bakery"], trip)
    fail_provider(trip.trip_id, search=kind, route=kind)
    contexts.update(trip.trip_id, saved_ids=())
    calls = [lambda: recommend(trip), lambda: planner().plan(["fx-bakery"], trip),
             lambda: planner().replan({"kind": "revert", "current": itinerary}, itinerary, trip),
             lambda: planner().replan({"kind": "rest"}, itinerary, trip),
             lambda: planner().replan({"kind": "delay", "params": {"minutes": 5}}, itinerary, trip)]
    for call in calls:
        with pytest.raises(ApiError) as failed:
            call()
        assert failed.value.code.value == code


def test_search_failure_keeps_saved():
    trip = ledger(destination=YANGPYEONG)
    fail_provider(trip.trip_id, search="network")
    assert {c.place_id for c in recommend(trip)} == {"fx-bakery", "fx-gallery"}


def test_weather_failure_is_unknown():
    trip = ledger(weather={"avoid": "rain"}, destination=YANGPYEONG)
    ok = check_of(by_place(recommend(trip))["fx-riverwalk"], "weather")
    assert (ok.state, ok.reason_code) == ("met", "no_rain_expected")
    fail_provider(trip.trip_id, weather="network")
    assert check_of(by_place(recommend(trip))["fx-riverwalk"], "weather").state == "unknown"


# --- 코스 --------------------------------------------------------------------------


def test_recommended_places_can_be_planned():
    trip = ledger(return_by="18:00", hours="open_during_visit", destination=YANGPYEONG, version=7)
    ids = [c.place_id for c in recommend(trip)][:2]
    course = planner().plan(ids, trip)
    s.Itinerary.model_validate(course.model_dump())
    assert course.condition_version == 7 and course.status == "draft"
    assert {x.place_id for x in course.stops} == set(ids)
    assert STARTED < course.stops[0].arrive < course.stops[-1].depart < course.return_eta
    assert check_of(course, "return_by").state == "met"
    assert sorted(c.evidence.split(":")[0] for c in course.checks if c.key == "hours") == ["가상 소금빵 빵집", "가상 전시관"]


def test_unknown_place_is_not_found():
    with pytest.raises(ApiError) as failed:
        planner().plan(["없는-곳"], ledger())
    assert failed.value.code == s.ErrorCode.NOT_FOUND


class SearchedPlace:
    """장소표에 없던 곳을 검색 결과로 내는 공급자."""

    place = PlaceInfo(place_id="new-cafe", name="새로 찾은 카페", category="카페", location=GeoPoint(lat=37.49, lng=127.48))

    def search_places(self, query, area):
        return [PlaceHit(place=self.place)]

    def route_matrix(self, points, depart_at=None):
        return RouteMatrix(points=points, cells=[[RouteCell(seconds=0 if a == b else 600, meters=1000) for b in points]
                                                 for a in points])


def test_searched_place_is_kept_for_plan():
    trip = ledger(return_by="18:00", destination=YANGPYEONG)
    assert "new-cafe" not in contexts.get(trip.trip_id).places
    contexts.update(trip.trip_id, providers=SearchedPlace())
    assert "new-cafe" in by_place(recommend(trip))
    assert [x.place_id for x in planner().plan(["new-cafe"], trip).stops] == ["new-cafe"]


def test_check_judges_candidate_and_itinerary_again():
    trip = ledger(return_by="18:00", destination=YANGPYEONG)
    candidate = by_place(recommend(trip))["fx-bakery"]
    assert stubs.load("m4").check(candidate, trip)[0].state == "met"
    course = planner().plan(["fx-bakery"], trip)
    assert stubs.load("m4").check(course, trip)[-1].key == "return_by"


# --- 상황 주입 ----------------------------------------------------------------------


def outdoor_course():
    trip = ledger(return_by="18:00", weather={"avoid": "rain"}, hours="open_during_visit")
    return trip, planner().plan(["fx-gallery", "fx-riverwalk"], trip)


RAIN = {"kind": "rain", "params": {"start": "10:00", "end": "16:00", "prob": 90}}


def test_rain_gives_a_better_course():
    trip, course = outdoor_course()
    assert not [c for c in course.checks if c.state == "violated"]
    before = contexts.get(trip.trip_id)
    draft = planner().replan(RAIN, course, trip)
    proposed = s.Itinerary.model_validate(draft["proposed"].model_dump())
    assert proposed.condition_version == trip.version
    assert "fx-riverwalk" not in {x.place_id for x in proposed.stops}
    assert not [c for c in proposed.checks if c.state == "violated"]
    assert "fx-riverwalk" in draft["diff"]["removed_place_ids"]
    assert before.injected_weather == ()  # 이미 읽은 문맥은 바뀌지 않는다


def test_hours_injection_changes_the_course_and_can_be_corrected():
    trip, course = outdoor_course()
    event = {"kind": "hours", "params": {"place_id": "fx-gallery", "close": "11:00"}}
    draft = planner().replan(event, course, trip)
    assert "fx-gallery" in draft["diff"]["removed_place_ids"]
    recommend(trip)  # 추천이 주입한 값을 원래 정보로 굳히지 않는다
    event["params"]["close"] = "18:00"
    with pytest.raises(ApiError) as failed:
        planner().replan(event, course, trip)
    assert failed.value.reason == "no_violation"


def test_no_violation_and_no_solution_are_told_apart():
    trip, course = outdoor_course()
    with pytest.raises(ApiError) as failed:
        planner().replan({"kind": "delay", "params": {"minutes": 1}}, course, trip)
    assert (failed.value.code, failed.value.reason) == (s.ErrorCode.INVALID_STATE, "no_violation")
    trip = ledger(return_by="10:30")
    with pytest.raises(ApiError) as failed:  # 바로 귀가해도 10:30까지 올 수 없다(영업시간에는 걸리지 않는 지연)
        planner().replan({"kind": "delay", "params": {"minutes": 60}}, course, trip)
    assert (failed.value.code, failed.value.reason) == (s.ErrorCode.INVALID_STATE, "no_solution")


def test_rest_adds_a_real_place():
    trip, course = outdoor_course()
    draft = planner().replan({"kind": "rest"}, course, trip)
    assert draft["diff"]["added_place_ids"] == ["fx-cafe"]


def test_repeated_delay_does_not_pile_up():
    trip, course = outdoor_course()
    event = {"kind": "delay", "params": {"minutes": 30}}
    for _ in range(2):
        with pytest.raises(ApiError):
            planner().replan(event, course, trip)
    assert contexts.get(trip.trip_id).head_delay_s == 1800


@pytest.mark.parametrize("event", [
    {"kind": "rain"}, {"kind": "rain", "params": {"start": "10:00", "end": "09:00", "prob": 90}},
    {"kind": "rain", "params": {"start": "10:00", "end": "12:00", "prob": 101}},
    {"kind": "rain", "params": {"start": "10:00", "end": "12:00", "prob": "90"}},
    {"kind": "rain", "params": {"start": "열 시", "end": "12:00", "prob": 90}},
    {"kind": "delay", "params": {}}, {"kind": "delay", "params": {"minutes": 1.5}},
    {"kind": "delay", "params": {"minutes": True}}, {"kind": "delay", "params": {"minutes": -5}},
    {"kind": "hours", "params": {"place_id": "fx-gallery", "close": "25:00"}},
    {"kind": "hours", "params": {"place_id": "fx-gallery", "close": "11:00", "open": "09:00"}},
    {"kind": "rest", "params": {"minutes": 5}}, {"kind": "delay", "params": [1]}, {"kind": "눈"}, {},
])
def test_bad_params_are_rejected_without_touching_the_context(event):
    trip, course = outdoor_course()
    before = contexts.get(trip.trip_id)
    with pytest.raises(ApiError) as failed:
        planner().replan(event, course, trip)
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR
    assert contexts.get(trip.trip_id) is before


def test_unknown_place_in_hours_is_not_found():
    trip, course = outdoor_course()
    before = contexts.get(trip.trip_id)
    with pytest.raises(ApiError) as failed:
        planner().replan({"kind": "hours", "params": {"place_id": "없는-곳", "close": "11:00"}}, course, trip)
    assert failed.value.code == s.ErrorCode.NOT_FOUND and contexts.get(trip.trip_id) is before


def test_revert_without_current_has_no_made_up_diff():
    trip, course = outdoor_course()
    assert planner().replan({"kind": "revert", "target_version": 1}, course, trip)["diff"] == {}


# --- 시계 --------------------------------------------------------------------------


def test_server_clock_is_real_and_aware_even_with_sim_start():
    now = planner().clock.now()
    assert now.utcoffset() == timedelta(hours=9)
    assert abs((datetime.now(KST) - now).total_seconds()) < 5
    assert abs((datetime.now(KST) - clock.now()).total_seconds()) < 5


def test_without_sim_start_uses_server_time(monkeypatch):
    monkeypatch.delenv("TRAVEL_SIM_START")
    noon = datetime(2027, 3, 2, 12, 0, tzinfo=KST)
    monkeypatch.setattr(planner().clock, "now", lambda: noon)
    found = by_place(recommend(ledger(return_by="18:00", hours="open_during_visit")))["fx-bakery"]
    check = check_of(found, "return_by")
    assert (check.state, check.basis_clock, check.basis_time) == ("met", "real", noon)
    assert check_of(found, "hours").state == "met"  # fixture 영업시간은 여행 날짜로 옮겨진다


@pytest.mark.parametrize("value", ["2026-12-19T10:00", "열 시", "10:00"])
def test_bad_sim_start_is_a_clear_error(monkeypatch, value):
    monkeypatch.setenv("TRAVEL_SIM_START", value)
    trip = ledger()
    with pytest.raises(ApiError) as failed:
        recommend(trip)
    assert "TRAVEL_SIM_START" in failed.value.message


# --- 동시 호출 ----------------------------------------------------------------------


def test_eight_threads_do_not_mix_trips():
    """여행마다 시연 시각과 찜을 다르게 두고 8개 스레드에서 섞어 부른다."""
    saved = ["fx-bakery", "fx-gallery", "fx-cafe", "fx-museum", "fx-riverwalk", "fx-bakery", "fx-gallery", "fx-cafe"]
    trips = [ledger(return_by="20:00", version=i + 1) for i in range(8)]
    for i, trip in enumerate(trips):
        contexts.start(trip.trip_id, SimClock(STARTED + timedelta(minutes=i), real_now=lambda: STARTED))
        contexts.update(trip.trip_id, saved_ids=(saved[i],))

    def work(n):
        i = n % 8
        [candidate] = [c for c in recommend(trips[i]) if c.origin in ("saved_exact", "preloaded")]
        course = planner().plan([candidate.place_id], trips[i])
        return i, candidate, course

    with ThreadPoolExecutor(8) as pool:
        for i, candidate, course in pool.map(work, range(160)):
            assert candidate.place_id == saved[i]
            assert candidate.checks[0].basis_time == STARTED + timedelta(minutes=i)
            assert (course.condition_version, course.stops[0].place_id) == (i + 1, saved[i])
    for i, trip in enumerate(trips):
        assert contexts.get(trip.trip_id).saved_ids == (saved[i],)
        planner().discard_trip(trip.trip_id)


def test_same_trip_recommend_and_replan_together():
    trip, course = outdoor_course()
    with_destination = trip.model_copy(update={"conditions": trip.conditions + ledger(destination=YANGPYEONG).conditions})

    def work(n):
        return recommend(with_destination) if n % 2 else planner().replan(RAIN, course, trip)

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(work, range(80)))
    assert all(results)
    assert {p.place_id for p in contexts.get(trip.trip_id).places.values()} >= {"fx-bakery", "fx-gallery", "fx-market"}


def test_discarded_context_is_not_revived_by_late_updates():
    trip = ledger()
    recommend(trip)
    assert contexts.discard(trip.trip_id) is True
    assert contexts.update(trip.trip_id, course_drafted=True) is None
    contexts.add_places(trip.trip_id, [])
    assert contexts.discard(trip.trip_id) is False


# --- REST 흐름 ----------------------------------------------------------------------


def post(url, **body):
    return client.post(url, json={"request_id": "ec-req-%d" % next(_ids), **body})


def new_trip(**values):
    trip = post("/v1/trips", session_id="ec-session-%d" % next(_ids)).json()
    sets = [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in values.items()]
    patched = client.patch("/v1/trips/%s/conditions" % trip["id"],
                           json={"request_id": "ec-req-%d" % next(_ids), "base_version": 1, "set": sets})
    assert patched.status_code == 200, patched.text
    return trip["id"]


def draft_and_approve(trip_id, candidate_ids, base_version):
    proposal = post("/v1/itineraries", trip_id=trip_id, candidate_ids=candidate_ids, list_version=1).json()["proposal"]
    assert proposal["status"] == "open"
    decided = post("/v1/itineraries/%s/approve" % proposal["itinerary_id"], base_version=base_version,
                   proposal_id=proposal["id"], input_mode="touch")
    assert decided.status_code == 200, decided.text
    return decided.json()["itinerary"]


def test_rest_recommend_draft_approve_revert_end():
    trip_id = new_trip(return_by="18:00", hours="open_during_visit", destination=YANGPYEONG)
    response = post("/v1/trips/%s/recommend" % trip_id, base_version=2)
    assert response.status_code == 200, response.text
    candidates = response.json()["candidates"]
    ids = {c["place_id"]: c["id"] for c in candidates}
    assert all(c["place"]["name"] for c in candidates) and candidates[0]["travel_min"] == 50

    first = draft_and_approve(trip_id, [ids["fx-bakery"], ids["fx-gallery"]], 0)
    assert (first["version"], first["status"], first["condition_version"]) == (1, "confirmed", 2)
    second = draft_and_approve(trip_id, [ids["fx-riverwalk"]], 1)
    assert [x["place_id"] for x in second["stops"]] == ["fx-riverwalk"]

    reverted = post("/v1/trips/%s/revert" % trip_id, base_version=2)
    assert reverted.status_code == 200, reverted.text
    proposal = reverted.json()["proposal"]
    assert proposal["trigger"] == "revert" and proposal["base_version"] == 2
    assert [x["place_id"] for x in proposal["proposed"]["stops"]] == [x["place_id"] for x in first["stops"]]
    assert proposal["diff"]["removed_place_ids"] == ["fx-riverwalk"]  # 지금 확정본과 비교한 차이
    assert sorted(proposal["diff"]["added_place_ids"]) == ["fx-bakery", "fx-gallery"]

    assert post("/v1/trips/%s/end" % trip_id).status_code == 200
    assert contexts.discard(trip_id) is False  # 종료가 문맥을 버렸다


def test_rest_provider_failure_is_503_and_keeps_state():
    trip_id = new_trip(return_by="18:00")
    listed = post("/v1/trips/%s/recommend" % trip_id, base_version=2).json()
    fail_provider(trip_id, route="network")
    failed = post("/v1/itineraries", trip_id=trip_id, candidate_ids=[listed["candidates"][0]["id"]], list_version=1)
    assert (failed.status_code, failed.json()["code"], failed.json()["retryable"]) == (503, "PROVIDER_UNAVAILABLE", True)
    post("/v1/trips/%s/end" % trip_id)


@pytest.mark.parametrize("call", [
    lambda: stubs.load("m4").similar(None, [], ledger()), lambda: planner().route(None, ledger()),
    lambda: asyncio.run(planner().vehicle_stream().__anext__()),
])
def test_unconnected_functions_fail_clearly(call):
    with pytest.raises(ApiError) as failed:
        call()
    assert failed.value.code == s.ErrorCode.INVALID_STATE
