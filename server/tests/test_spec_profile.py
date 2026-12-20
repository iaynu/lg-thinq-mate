"""명세 서버 1차: 시나리오 프로필(TRAVEL_DEMO_SCENARIO), 지역 파일 시연 선택 칸, demo16-spec.json 숫자.

숫자는 지역 파일 값의 덧셈이 아니라 엔진(plan_best·retime) 계산 결과로 확인한다. 실제 API 호출·키 없음.
"""

import importlib.util
import itertools
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from planner import region_extra
from test_mvp_demo import Demo, new_id
from travel.bridge import Call
from travel.context import KST, contexts
from travel.engine.schemas import Dwell, PlaceInfo, PlanStopInput
from travel.providers.fixture import FixtureError, load_fixture

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
PROFILE_KEYS = ("TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE", "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW")
YEOMION, DAEREUNG, WOLJEONG, CAFE = "tour-2904241", "tour-1492402", "tour-2603509", "spec-bomun-lakeside"
SPEC_START = datetime(2026, 12, 19, 10, 30, tzinfo=KST)


def hm(value) -> str:
    when = datetime.fromisoformat(value) if isinstance(value, str) else value
    return when.astimezone(KST).strftime("%H:%M")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """프로필 변수의 처음 값을 저장했다가 끝날 때 되돌린다. lifespan(scenario.apply)은 monkeypatch를 거치지 않고
    os.environ에 직접 채우므로, 처음에 없던 변수는 monkeypatch.delenv만으로는 지워지지 않고 다음 테스트에 남는다."""
    keys = (scenario.ENV, *PROFILE_KEYS)
    saved = {key: os.environ.get(key) for key in keys}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    main.state.clear()
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


# --- 프로필: 값 채우기만 ---------------------------------------------------------------------------------


def test_no_profile_fills_nothing():
    env = {"TRAVEL_FIXTURE": "yangpyeong.json"}
    assert scenario.apply(env) is None and env == {"TRAVEL_FIXTURE": "yangpyeong.json"}
    env = {scenario.ENV: "  "}
    assert scenario.apply(env) is None and env == {scenario.ENV: "  "}


def script_align_settings():
    """docs/iaynu/script-align.md의 "설정:" 줄에 적힌 환경 변수 값."""
    text = (ROOT / "docs" / "iaynu" / "script-align.md").read_text(encoding="utf-8")
    [line] = [x for x in text.splitlines() if x.startswith("설정:")]
    return {k: v for k, v in re.findall(r"`(TRAVEL_[A-Z_]+)=([^`]+)`", line) if k in PROFILE_KEYS}


def test_script_profile_is_the_script_align_setting_letter_for_letter():
    env = {scenario.ENV: "script"}
    line = scenario.apply(env)
    filled = {k: v for k, v in env.items() if k != scenario.ENV}
    assert filled == script_align_settings() == {k: v for k, v in scenario.SCRIPT.items() if v}
    assert line.startswith("시연 시나리오 script: TRAVEL_FIXTURE=demo16.json")


def test_spec_profile_fills_the_spec_fixture_and_keeps_the_via_rule_off():
    env = {scenario.ENV: "SPEC", "TRAVEL_DEMO_VIA": ""}
    scenario.apply(env)
    assert env == {scenario.ENV: "SPEC", "TRAVEL_FIXTURE": "demo16-spec.json",
                   "TRAVEL_SIM_START": "2026-12-19T10:30+09:00", "TRAVEL_SIM_FREEZE": "1",
                   "TRAVEL_DEMO_FLOW": "spec"}


@pytest.mark.parametrize("profile, key, value", [
    ("script", "TRAVEL_FIXTURE", "yangpyeong.json"),
    ("script", "TRAVEL_SIM_FREEZE", "0"),
    ("spec", "TRAVEL_DEMO_VIA", "saved_end"),
    ("spec", "TRAVEL_SIM_START", "2026-12-19T10:00+09:00"),
])
def test_a_different_value_fails_and_fills_nothing(profile, key, value):
    env = {scenario.ENV: profile, key: value}
    with pytest.raises(scenario.ScenarioError, match=key):
        scenario.apply(env)
    assert env == {scenario.ENV: profile, key: value}


def test_the_same_value_is_fine_and_an_unknown_name_fails():
    env = {scenario.ENV: "script", "TRAVEL_FIXTURE": "demo16.json", "TRAVEL_SIM_FREEZE": " 1 "}
    scenario.apply(env)
    assert env["TRAVEL_DEMO_VIA"] == "saved_end"
    with pytest.raises(scenario.ScenarioError, match="script, spec 또는 places216"):
        scenario.apply({scenario.ENV: "video"})


def test_server_start_fills_the_profile_and_logs_one_line(monkeypatch, caplog):
    monkeypatch.setenv(scenario.ENV, "spec")
    with caplog.at_level(logging.WARNING, logger="app.scenario"):
        with TestClient(main.app):
            import os
            assert {k: os.environ.get(k) for k in PROFILE_KEYS} == {
                "TRAVEL_FIXTURE": "demo16-spec.json", "TRAVEL_SIM_START": "2026-12-19T10:30+09:00",
                "TRAVEL_SIM_FREEZE": "1", "TRAVEL_DEMO_VIA": None, "TRAVEL_DEMO_FLOW": "spec"}
    assert [r.getMessage() for r in caplog.records if r.name == "app.scenario"] == [
        "시연 시나리오 spec: TRAVEL_FIXTURE=demo16-spec.json, TRAVEL_SIM_START=2026-12-19T10:30+09:00, "
        "TRAVEL_SIM_FREEZE=1, TRAVEL_DEMO_VIA=(끔), TRAVEL_DEMO_FLOW=spec"]


def test_server_start_warns_when_the_profile_is_on_but_m5_is_a_stub(monkeypatch, caplog):
    monkeypatch.setenv(scenario.ENV, "spec")
    monkeypatch.setenv("STUB_MODE", "1")
    with caplog.at_level(logging.WARNING, logger="app.scenario"):
        with TestClient(main.app):
            pass
    lines = [r.getMessage() for r in caplog.records if r.name == "app.scenario"]
    assert len(lines) == 2 and lines[0].startswith("시연 시나리오 spec: ")
    assert lines[1] == "시연 시나리오(spec)가 켜졌지만 M5가 stub입니다(STUB_MODE): 프로필의 지역 파일·시연 시계를 쓰지 않습니다"


def test_server_start_fails_on_a_clash(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "spec")
    monkeypatch.setenv("TRAVEL_DEMO_VIA", "saved_end")
    with pytest.raises(scenario.ScenarioError):
        with TestClient(main.app):
            pass


def test_server_start_without_a_profile_logs_nothing(caplog):
    with caplog.at_level(logging.WARNING, logger="app.scenario"):
        with TestClient(main.app):
            pass
    assert not [r for r in caplog.records if r.name == "app.scenario"]


# --- 지역 파일 선택 칸 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["demo16.json", "gyeongju.json", "yangpyeong.json"])
def test_existing_fixtures_have_no_extras_and_plan_inputs_stay_the_same(monkeypatch, name):
    monkeypatch.setenv("TRAVEL_FIXTURE", name)
    assert region_extra.extras() == region_extra.Extras()
    data = load_fixture(name)
    assert not set(region_extra.KEYS) & set(data)
    place = PlaceInfo(**data["places"][0])
    assert region_extra.stop_input(place) == PlanStopInput(place=place)  # 업종 기본값 그대로(dwell 없음)


def test_spec_extras_go_into_the_plan_input(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16-spec.json")
    extras = region_extra.extras()
    assert extras.dwell_min == {YEOMION: 55, DAEREUNG: 45, WOLJEONG: 35, CAFE: 20}
    assert extras.wait_min == {CAFE: 5} and extras.stay_min(CAFE) == 25 and extras.stay_min("tour-126166") is None
    assert extras.rain == (region_extra.RainWindow("11:00", "15:00", 80),)
    places = {p["place_id"]: PlaceInfo(**p) for p in load_fixture("demo16-spec.json")["places"]}
    assert region_extra.stop_input(places[CAFE]).dwell == Dwell(min=25, max=25, source="estimate")
    assert region_extra.stop_input(places["tour-126166"]) == PlanStopInput(place=places["tour-126166"])


@pytest.mark.parametrize("extra, message", [
    ({"demo_dwell_min": {"nowhere": 10}}, "places에 없는 곳"),
    ({"demo_dwell_min": {WOLJEONG: -1}}, "정수 분"),
    ({"demo_dwell_min": {WOLJEONG: 30.5}}, "정수 분"),
    ({"demo_dwell_min": {WOLJEONG: True}}, "정수 분"),
    ({"demo_dwell_min": [WOLJEONG]}, "모양"),
    ({"demo_wait_min": {WOLJEONG: 5}}, "demo_dwell_min이 있는 곳만"),
    ({"demo_rain": {"start": "11:00"}}, "목록"),
    ({"demo_rain": [{"start": "15:00", "end": "11:00", "prob": 80}]}, "demo_rain\\[0\\]"),
    ({"demo_rain": [{"start": "11:00", "end": "15:00", "prob": 101}]}, "demo_rain\\[0\\]"),
    ({"demo_rain": [{"start": "11:00", "end": "15:00"}]}, "demo_rain\\[0\\]"),
])
def test_bad_extras_fail(extra, message):
    data = {**load_fixture("demo16.json"), **extra}
    with pytest.raises(FixtureError, match=message):
        region_extra.parse("demo16.json", data)


def test_server_start_checks_the_extras(monkeypatch):
    monkeypatch.setattr(region_extra, "_load", lambda name: (_ for _ in ()).throw(FixtureError("잘못된 칸")))
    with pytest.raises(FixtureError, match="잘못된 칸"):
        with TestClient(main.app):
            pass


# --- demo16-spec.json -----------------------------------------------------------------------------------


def test_spec_fixture_is_the_generator_output_and_demo16_is_untouched():
    path = SERVER / "scripts" / "make_demo16_spec.py"
    spec = importlib.util.spec_from_file_location("make_demo16_spec", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TARGET.read_text(encoding="utf-8") == module.render(module.build())
    base, made = load_fixture("demo16.json"), load_fixture("demo16-spec.json")
    assert [p["place_id"] for p in made["places"]] == [p["place_id"] for p in base["places"]] + [CAFE]
    changed = {k for k in base["legs"] if base["legs"][k] != made["legs"][k]}
    assert changed == {"home>" + YEOMION, "home>" + DAEREUNG, "home>" + WOLJEONG,
                       YEOMION + ">home", DAEREUNG + ">home", WOLJEONG + ">home"} | {x + ">home" for x in GYEONGJU_MORE}
    for x in GYEONGJU_MORE:  # 경주의 다른 6곳: 돌아오는 구간 80분, 카페 10분. 가는 방향은 demo16.json 그대로
        assert (made["legs"][x + ">home"]["s"], made["legs"][x + ">" + CAFE]["s"]) == (80 * 60, 10 * 60)
        assert made["legs"]["home>" + x] == base["legs"]["home>" + x]
    assert [made["legs"]["home>" + x]["s"] for x in (YEOMION, DAEREUNG, WOLJEONG)] == [46 * 60, 47 * 60, 47 * 60 + 30]
    # 코스 세 곳 → 보문호반길은 모두 10분(추정식이면 여미온 12.4분·대릉원 11.8분). 어느 순서로 확정해도 카페 시각이 같다
    assert [made["legs"][x + ">" + CAFE]["s"] for x in (YEOMION, DAEREUNG, WOLJEONG)] == [10 * 60] * 3
    assert made["legs"][CAFE + ">home"]["s"] == 80 * 60
    assert made["saved"] == [WOLJEONG] and made["demo_themes"] == base["demo_themes"]
    assert "demo_dwell_min" not in base  # demo16.json에는 선택 칸이 없다(확정 대본 그대로)


def spec_plan(stops, at, position_id=None, trip_id="spec-numbers"):
    """지역 파일 demo16-spec.json, 멈춘 시연 시계 at에서 엔진 plan_best(순서 고정)를 직접 부른다."""
    from planner.demo_clock import frozen_clock
    ctx = contexts.start(trip_id, frozen_clock(at))
    if position_id is not None:
        contexts.update(trip_id, position=ctx.places[position_id].location)
    ledger = s.ConditionLedger(trip_id=trip_id, version=1, conditions=[])
    call = Call(ledger)
    inputs = [region_extra.stop_input(call.places[i]) if isinstance(i, str) else i(call.places) for i in stops]
    try:
        return call.engine.plan_best(inputs, call.position, call.ctx.home, call.snapshot, "x", 1,
                                     fixed_order=True).itinerary
    finally:
        contexts.discard(trip_id)


@pytest.mark.parametrize("last", [WOLJEONG, YEOMION, DAEREUNG])
def test_spec_s10_s12_numbers_come_from_the_engine(monkeypatch, last):
    """16:00 마지막 방문지(월정교, 또는 [빠른 순서 적용하기] 없이 승인했을 때의 여미온·대릉원)에서 바로 귀가 17:20,
    카페(이동 10, 체류 20 + 대기 5) 17:55, 대기 25분이면 18:15."""
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16-spec.json")
    at = datetime(2026, 12, 19, 16, 0, tzinfo=KST)
    assert hm(spec_plan([], at, last).return_eta) == "17:20"
    cafe = spec_plan([CAFE], at, last)
    assert (hm(cafe.stops[0].arrive), hm(cafe.stops[0].depart), hm(cafe.return_eta)) == ("16:10", "16:35", "17:55")
    longer = spec_plan([lambda places: PlanStopInput(place=places[CAFE], dwell=Dwell(min=45, max=45))], at, last)
    assert hm(longer.return_eta) == "18:15"


# 경주의 다른 시연 장소 6곳(scripts/make_demo16_spec.py GYEONGJU_MORE): 첨성대·동궁과 월지·국립경주박물관·경북천년숲정원·
# 보문호·불국사
GYEONGJU_MORE = {"tour-126207": "첨성대", "tour-128526": "동궁과 월지", "tour-129778": "국립경주박물관",
                 "tour-3032505": "경북천년숲정원", "tour-126134": "보문호", "tour-126166": "불국사"}


@pytest.mark.parametrize("last", sorted(GYEONGJU_MORE))
def test_spec_s10_s12_numbers_are_the_same_from_any_gyeongju_place(monkeypatch, last):
    """16:00에 경주의 다른 곳(코스의 마지막 방문지)에 있어도 바로 귀가 17:20, 카페 17:55, 대기 25분이면 18:15."""
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16-spec.json")
    at = datetime(2026, 12, 19, 16, 0, tzinfo=KST)
    assert hm(spec_plan([], at, last).return_eta) == "17:20"
    cafe = spec_plan([CAFE], at, last)
    assert (hm(cafe.stops[0].arrive), hm(cafe.return_eta)) == ("16:10", "17:55")
    longer = spec_plan([lambda places: PlanStopInput(place=places[CAFE], dwell=Dwell(min=45, max=45))], at, last)
    assert hm(longer.return_eta) == "18:15"


FOURTH = ["tour-126207", "tour-128526", "tour-129778", "tour-126166"]  # 첨성대·동궁과 월지·국립경주박물관·불국사


@pytest.mark.pipeline
@pytest.mark.parametrize("fourth", FOURTH)
def test_three_places_and_a_fourth_give_17_20_17_55_18_15_through_the_api(monkeypatch, fourth):
    """세 곳 + (첨성대|동궁과 월지|국립경주박물관|불국사)를 확정하고 네 곳을 모두 들른 뒤 시계 16:00: 바로 귀가 17:20,
    카페 제안 17:55, 대기 25분 주입 뒤 새 안 18:15. 순서는 엔진이 정한다(마지막 방문지가 어디든 같은 값)."""
    from test_mvp_flow import events, inject

    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo = Demo(http)
        http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
            "request_id": new_id("spec-cond"), "base_version": demo.ledger()["version"],
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).raise_for_status()
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        if fourth not in ids:
            pytest.skip("추천 목록에 없다: %s" % GYEONGJU_MORE[fourth])
        draft = demo.draft([ids[x] for x in (YEOMION, DAEREUNG, WOLJEONG, fourth)], listed["list_version"])
        assert len(draft["proposed"]["stops"]) == 4
        demo.post("/v1/proposals/%s/decision" % draft["id"], base_version=0, decision="approve", input_mode="touch")
        for _ in range(4):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        assert inject(demo, kind="clock", params={"at": "16:00"}).status_code == 200
        with main.core.store.transaction():
            trip = main.core.store.get_trip(demo.trip_id)
        assert hm(trip.itineraries[trip.trip.itinerary_version].return_eta) == "17:20"
        offer = demo.say("커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
        assert offer.template_id == "rest.offer" and "오후 5시 55분" in offer.text
        assert demo.say("그럼 카페에 들르자.", proposal_id=offer.pending_question.proposal_id).template_id ==             "clarify.visit_rest"
        assert inject(demo, kind="rest", params={"wait_min": 25}).status_code == 200
        [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.trigger == "rest"
                    and e.data.proposal.id != offer.pending_question.proposal_id]
        assert hm(opened.data.proposal.proposed.return_eta) == "18:15"


@pytest.mark.pipeline
@pytest.mark.parametrize("order", list(itertools.permutations((YEOMION, DAEREUNG, WOLJEONG))),
                         ids=lambda o: "-".join({YEOMION: "yeomion", DAEREUNG: "daereung", WOLJEONG: "woljeong"}[x] for x in o))
def test_three_places_in_any_confirmed_order_give_17_20_17_55_18_15_through_the_api(monkeypatch, order):
    """S7에서 [빠른 순서 적용하기]를 누르지 않거나 순서를 바꿔 승인해도(마지막 방문지가 여미온·대릉원·월정교 어디든)
    세 곳을 들른 뒤 시계 16:00: 바로 귀가 17:20, 카페 제안 "오후 5시 55분", 대기 25분 주입 뒤 새 안 18:15."""
    from test_mvp_flow import events, inject

    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo = Demo(http)
        http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
            "request_id": new_id("spec-cond"), "base_version": demo.ledger()["version"],
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).raise_for_status()
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        proposal = demo.draft([ids[x] for x in (YEOMION, DAEREUNG, WOLJEONG)], listed["list_version"])
        places = lambda p: [x["place_id"] for x in p["proposed"]["stops"]]
        for rank, place_id in enumerate(order[:2], start=1):
            if places(proposal)[rank - 1] != place_id:
                response = http.post("/v1/proposals/%s/revise" % proposal["id"], json={
                    "request_id": new_id("spec-rev"), "base_version": proposal["base_version"],
                    "op": "move", "place_id": place_id, "to_rank": rank})
                assert response.status_code == 200, response.text
                proposal = response.json()["proposal"]
        assert places(proposal) == list(order)
        demo.approve(proposal)
        for _ in range(3):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        assert inject(demo, kind="clock", params={"at": "16:00"}).status_code == 200
        with main.core.store.transaction():
            trip = main.core.store.get_trip(demo.trip_id)
        stored = trip.itineraries[trip.trip.itinerary_version]
        assert [x.place_id for x in stored.stops] == list(order) and all(x.visited for x in stored.stops)
        assert hm(stored.return_eta) == "17:20"
        offer = demo.say("커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
        assert offer.template_id == "rest.offer" and "오후 5시 55분" in offer.text
        assert demo.say("그럼 카페에 들르자.", proposal_id=offer.pending_question.proposal_id).template_id ==             "clarify.visit_rest"
        assert inject(demo, kind="rest", params={"wait_min": 25}).status_code == 200
        [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.trigger == "rest"
                    and e.data.proposal.id != offer.pending_question.proposal_id]
        assert hm(opened.data.proposal.proposed.return_eta) == "18:15"


def test_spec_s7_order_and_numbers(monkeypatch):
    """S7: 여미온 → 대릉원 → 월정교가 가장 빠른 순서이고(마지막 방문지 월정교 = 16:00 정차 장면) 여미온 도착 11:16.
    귀가 예정은 서버 계산값이다(명세 14:20 → 14:52, 월정교부터 14:22 → 14:54, +2분). 대사는 spec-align.md 5절."""
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16-spec.json")
    course = spec_plan([YEOMION, DAEREUNG, WOLJEONG], SPEC_START)
    assert [hm(x.arrive) for x in course.stops] == ["11:16", "12:11", "12:57"]
    assert hm(course.return_eta) == "14:52"
    moved = spec_plan([WOLJEONG, YEOMION, DAEREUNG], SPEC_START)
    assert hm(moved.return_eta) == "14:54"


@pytest.mark.pipeline
def test_spec_course_flow_through_the_api(monkeypatch):
    """명세 프로필로 서버를 켜고 버튼 흐름: 초안(엔진 순서) → 월정교부터(늦어짐) → 빠른 순서(되돌아옴) → 승인 → 출발 3번 →
    시계 16:00 → 확정본 같은 버전, 귀가 17:20."""
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo = Demo(http)
        http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
            "request_id": new_id("spec-cond"), "base_version": demo.ledger()["version"],
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).raise_for_status()
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        draft = demo.draft([ids[WOLJEONG], ids[DAEREUNG], ids[YEOMION]], listed["list_version"])
        order = lambda p: [x["place_id"] for x in p["proposed"]["stops"]]
        assert order(draft) == [YEOMION, DAEREUNG, WOLJEONG] and hm(draft["proposed"]["return_eta"]) == "14:52"

        def revise(proposal, **body):
            response = http.post("/v1/proposals/%s/revise" % proposal["id"], json={
                "request_id": new_id("spec-rev"), "base_version": proposal["base_version"], **body})
            assert response.status_code == 200, response.text
            return response.json()["proposal"]

        moved = revise(draft, op="move", place_id=WOLJEONG, to_rank=1)
        assert order(moved) == [WOLJEONG, YEOMION, DAEREUNG] and moved["diff"]["return_delta_min"] == 2
        fast = revise(moved, op="fastest")
        assert order(fast) == order(draft) and fast["diff"]["return_delta_min"] == -2
        confirmed = demo.approve(fast)
        assert confirmed["version"] == 1
        for _ in range(3):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        response = http.post("/v1/demo/inject", json={"request_id": new_id("spec-clock"), "kind": "clock",
                                                       "params": {"at": "16:00"}})
        assert response.status_code == 200, response.text
        with main.core.store.transaction():
            record = main.core.store.get_trip(demo.trip_id)
        assert record.trip.itinerary_version == 1  # 버전은 그대로(시각만 다시 매김)
        stored = record.itineraries[1]
        assert [x.place_id for x in stored.stops] == order(draft) and all(x.visited for x in stored.stops)
        assert hm(stored.return_eta) == "17:20"
        assert http.get("/v1/demo/clock", params={"session_id": demo.session}).json() == {
            "now": "2026-12-19T16:00:00+09:00", "basis_clock": "sim", "frozen": True}
