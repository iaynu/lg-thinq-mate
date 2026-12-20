"""구간 추정 대체(places216 실사용 1단계, travel/providers/fixture.py Legs).

지역 파일에 없는 구간(지역 사이)은 estimate가 켜져 있을 때만 지역 파일을 만든 추정식(직선거리 × 1.3 ÷ 40km/h)으로 채운다.
파일에 있는 구간은 덮지 않는다. demo16·demo16-spec·places64는 켜지 않으므로 결과가 그대로다. 시연 프로필 spec은 스위치를 끈다.
"""

import json
from itertools import product

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from test_mvp_demo import Demo, new_id
from travel import region_first
from travel.context import contexts
from travel.engine.schemas import GeoPoint
from travel.providers import FixtureProviders, fixture
from travel.providers.fixture import LEGS_FALLBACK_ENV, FixtureError, Legs, estimate_leg

PLACES216 = "places216.json"


def raw(name):
    return json.loads((fixture.FIXTURE_DIR / name).read_text(encoding="utf-8"))


def region_of(name=PLACES216):
    return {p["place_id"]: p["provenance"]["region"] for p in raw(name)["places"]}


def saved_of(region):
    return next(c["saved"] for c in raw(PLACES216)["courses"] if c["region"] == region)


def every_point(fx):
    return [*fx.points.values(), *(p.location for p in fx.places if p.location is not None)]


def matrix(fx):
    return [[(c.seconds, c.meters, c.error) for c in row] for row in fx.route_matrix(every_point(fx)).cells]


@pytest.fixture(autouse=True)
def no_switch(monkeypatch):
    monkeypatch.delenv(LEGS_FALLBACK_ENV, raising=False)


# --- 추정식과 켜는 방법 ----------------------------------------------------------------


def test_estimate_is_the_same_formula_that_built_the_file():
    """파일의 모든 구간(places216 2,016개)을 서버의 추정식으로 다시 내면 글자 그대로 같다: 식이 정확히 같다."""
    d = raw(PLACES216)
    fx = FixtureProviders(PLACES216)
    for key, leg in d["legs"].items():
        a, b = (fx._loc(k) for k in key.split(">"))
        assert estimate_leg(a, b) == leg, key


def test_places216_turns_it_on_by_its_file_flag_and_off_switch_wins(monkeypatch):
    assert raw(PLACES216)["legs_fallback"] == "estimate"
    assert FixtureProviders(PLACES216).legs_fallback
    monkeypatch.setenv(LEGS_FALLBACK_ENV, "off")
    assert not FixtureProviders(PLACES216).legs_fallback


@pytest.mark.parametrize("name", ["demo16.json", "demo16-spec.json", "places64.json", "yangpyeong.json", "gyeongju.json"])
def test_other_files_do_not_turn_it_on(name):
    assert "legs_fallback" not in raw(name)
    assert not FixtureProviders(name).legs_fallback


def test_unknown_switch_value_fails_at_start(monkeypatch):
    monkeypatch.setenv(LEGS_FALLBACK_ENV, "yes")
    with pytest.raises(FixtureError):
        FixtureProviders(PLACES216)


def test_spec_profile_turns_the_switch_off():
    env = {scenario.ENV: "spec"}
    scenario.apply(env)
    assert LEGS_FALLBACK_ENV not in env
    with pytest.raises(scenario.ScenarioError):
        scenario.apply({scenario.ENV: "spec", LEGS_FALLBACK_ENV: "estimate"})
    off = {scenario.ENV: "spec", LEGS_FALLBACK_ENV: "off"}   # 끄는 값은 받는다(시작 실패 아님)
    scenario.apply(off)
    assert LEGS_FALLBACK_ENV not in off


# --- 구간표 ------------------------------------------------------------------------------


def test_recorded_leg_is_never_replaced_by_the_estimate():
    far = {"a": GeoPoint(lat=35.0, lng=129.0), "b": GeoPoint(lat=37.0, lng=128.0)}
    legs = Legs({"a>b": {"s": 7, "m": 9}}, far.get)
    assert legs["a>b"] == {"s": 7, "m": 9} and not legs.estimated("a>b")
    assert legs["b>a"] == estimate_leg(far["b"], far["a"]) and legs.estimated("b>a")
    assert legs.get("a>a") is None and legs.get("a>zz") is None and legs.get("nokey") is None
    assert Legs({"a>b": {"s": 7, "m": 9}}).get("b>a") is None   # 끄면 추정하지 않는다


def test_gyeongju_legs_keep_the_file_values():
    """경주 안 구간은 파일 값 그대로다(추정 표시가 붙지 않는다)."""
    d, fx = raw(PLACES216), FixtureProviders(PLACES216)
    region = region_of()
    inside = [k for k in d["legs"] if all(region.get(x) == "경주" for x in k.split(">"))]
    assert len(inside) == 30
    for key in inside:
        a, b = (fx._loc(k) for k in key.split(">"))
        cell = fx.route_matrix([a, b]).cells[0][1]
        assert (cell.seconds, cell.meters) == (d["legs"][key]["s"], d["legs"][key]["m"]) and not fx._legs.estimated(key)


def test_legs_between_regions_are_estimated_and_symmetric():
    fx = FixtureProviders(PLACES216)
    yy, cc = saved_of("양양"), saved_of("춘천")
    a, b = fx._loc(yy), fx._loc(cc)
    there, back = fx.route_matrix([a, b]).cells[0][1], fx.route_matrix([b, a]).cells[0][1]
    assert there.error is None and {"s": there.seconds, "m": there.meters} == estimate_leg(a, b)
    assert (there.seconds, there.meters) == (back.seconds, back.meters)          # 방향과 상관없이 같다
    assert fx._legs.estimated(f"{yy}>{cc}") and fx._legs.estimated(f"{cc}>{yy}")
    assert fx.route_path([a, b]).source == "synthetic"                            # 시뮬레이션 도로도 만든다


def test_switched_off_keeps_the_old_refusal(monkeypatch):
    monkeypatch.setenv(LEGS_FALLBACK_ENV, "off")
    fx = FixtureProviders(PLACES216)
    a, b = fx._loc(saved_of("양양")), fx._loc(saved_of("춘천"))
    assert fx.route_matrix([a, b]).cells[0][1].error == "not_supported"


@pytest.mark.parametrize("name", ["demo16.json", "demo16-spec.json", "places64.json"])
def test_demo_files_give_the_same_matrix(name, monkeypatch):
    """demo16·demo16-spec·places64의 모든 점 사이 경로표가 파일 구간과 같다(없는 칸은 예전처럼 not_supported).
    demo16·demo16-spec은 구간이 모두 있어 스위치를 켜도 같다."""
    fx = FixtureProviders(name)
    legs = raw(name)["legs"]
    keys = [fx._key(p) for p in every_point(fx)]
    expected = [[(0, 0, None) if a == b else
                 ((legs[f"{a}>{b}"]["s"], legs[f"{a}>{b}"]["m"], None) if f"{a}>{b}" in legs else (None, None, "not_supported"))
                 for b in keys] for a in keys]
    assert matrix(fx) == expected
    if name != "places64.json":
        assert all(f"{a}>{b}" in legs for a, b in product(keys, keys) if a != b)
        monkeypatch.setenv(LEGS_FALLBACK_ENV, "estimate")
        assert matrix(FixtureProviders(name)) == expected


# --- 서버 흐름 ---------------------------------------------------------------------------


def test_server_drafts_a_course_across_two_regions(monkeypatch):
    """places216으로 서버를 켜고 양양·춘천 찜 두 곳을 한 코스에 담으면 503이 아니라 초안이 나온다.
    귀가 시각 검사는 그대로다(태화강역 출발·귀가라 귀가 조건을 넘긴다)."""
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    monkeypatch.setattr(region_first, "regions", lambda: None)  # 두 지역 찜이 한 목록에 들게 지역 우선(3단계)은 끈다
    main.state.clear()
    yy, cc = saved_of("양양"), saved_of("춘천")
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("leg"), "base_version": demo.ledger()["version"], "query": "양양",
            # 18:00: 양양 곳은 모두 귀가 조건을 넘겨, 찜 두 곳이 넘기는 곳들 사이에서 목록에 든다(속도 나눔 뒤 22:00이면
            # 양양 한 곳짜리는 21:23 귀가로 조건 안이라 춘천 찜이 목록 상한에서 밀린다)
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
        demo.post(url + "recommend", base_version=demo.ledger()["version"])   # 여행 문맥을 만든다
        contexts.update(demo.trip_id, saved_ids=(yy, cc))                     # 두 지역 찜(지역 우선 추천은 3단계)
        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"])
        ids = [c["id"] for c in listed["candidates"] if c["place_id"] in (yy, cc)]
        assert len(ids) == 2, listed["candidates"]
        made = http.post("/v1/itineraries", json={"request_id": new_id("leg"), "trip_id": demo.trip_id,
                                                  "candidate_ids": ids, "list_version": listed["list_version"]})
        assert made.status_code == 200, made.text
        proposal = made.json()["proposal"]
        assert proposal["status"] == "open"
        assert {s["place_id"] for s in proposal["proposed"]["stops"]} == {yy, cc}
        assert any(v["key"] == "return_by" and v["state"] == "violated" for v in proposal["violations"])


# --- 속도 나눔(주인 결정 2026-12-21) ------------------------------------------------------------


def test_split_speed_keeps_short_legs_and_shortens_long_ones():
    """도로 거리 30km까지는 예전 식(평균 40km/h)과 같고, 넘는 부분만 80km/h다. 울산 집 → 양양·제천·경주."""
    from travel.providers.fixture import leg_seconds

    for m in (0, 1, 4_857, 29_999, 30_000):
        assert leg_seconds(m) == round(m / (40 / 3.6))
    assert leg_seconds(30_000) == 2700 and leg_seconds(110_000) == 2700 + 3600
    d = raw(PLACES216)
    home = d["points"]["home"]
    hours = {name: round(d["legs"]["home>" + d["destinations"][name]]["s"] / 3600, 1) for name in ("양양", "제천", "경주")}
    assert hours == {"양양": 4.9, "제천": 3.6, "경주": 0.9}, (hours, home)


def test_demo16_family_keeps_its_recorded_legs():
    """demo16·demo16-spec은 이 식으로 다시 만들지 않는다(기록값 그대로): spec 숫자(14:52·17:20·17:55·18:15)가 그대로다."""
    for name in ("demo16.json", "demo16-spec.json"):
        fx = FixtureProviders(name)
        for key, leg in raw(name)["legs"].items():
            assert fx._legs[key] == leg
