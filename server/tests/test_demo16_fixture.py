"""시연 장소 16곳 지역 파일(travel/fixtures/demo16.json) 테스트.

TRAVEL_FIXTURE=demo16.json으로 16곳이 로드되는지, 주제(rain·rest·day·sea)마다 4곳인지, rain 4곳이 모두 실내인지,
좌표·주소·영업시간이 빠진 장소가 없는지, 출발·귀가가 울산 태화강역인지, 서버 코어가 추천 1회·코스 초안 1회 도는지 본다.
근거: docs/iaynu/places-16.md.
"""

import json
import math
from datetime import date

from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo, new_id
from travel.engine.policy import DEFAULT_POLICY
from travel.providers import FixtureProviders, check_fixture, fixture

DEMO16 = "demo16.json"
NAMES = {"국립경주박물관", "장생포 고래박물관", "여미온 황리단길점", "보문호", "태화강 국가정원", "통도사", "대왕암공원",
         "월정교", "대릉원", "동궁과 월지", "양남 주상절리", "불국사", "울산시립미술관", "간절곶", "첨성대", "경북천년숲정원"}
DB_NO = {"국립경주박물관": "242", "장생포 고래박물관": "243", "여미온 황리단길점": "238", "보문호": "237",
         "태화강 국가정원": "244", "통도사": "245", "대왕암공원": "246", "월정교": "234", "대릉원": "247", "동궁과 월지": "28",
         "양남 주상절리": "235", "불국사": "248", "울산시립미술관": "249", "간절곶": "250", "첨성대": "27",
         "경북천년숲정원": "236"}
RAIN = {"국립경주박물관", "장생포 고래박물관", "여미온 황리단길점", "울산시립미술관"}
TAEHWAGANG_STATION = (35.53867, 129.35327)


def data():
    return json.loads((fixture.FIXTURE_DIR / DEMO16).read_text(encoding="utf-8"))


def by_name():
    return {p["name"]: p for p in data()["places"]}


def test_demo16_loads_through_travel_fixture(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", DEMO16)
    check_fixture()
    fx = FixtureProviders(fixture.fixture_name())
    assert len(fx.places) == 16
    assert {p.name for p in fx.places} == NAMES
    assert len({p.place_id for p in fx.places}) == 16


def test_only_the_listed_places_with_their_db_numbers():
    """표에 없는 곳(석굴암 등)은 넣지 않는다."""
    places = by_name()
    assert set(places) == NAMES
    for name, p in places.items():
        assert p["provenance"]["db_no"] == DB_NO[name], name
        assert p["place_id"] == "tour-" + p["provenance"]["contentid"], name
    assert not any("석굴암" in n for n in places)


def test_each_theme_has_four_places_and_every_place_one_theme():
    d = data()
    themes = d["demo_themes"]
    assert list(themes) == ["rain", "rest", "day", "sea"]
    assert all(len(ids) == 4 for ids in themes.values()), themes
    ids = [i for group in themes.values() for i in group]
    assert sorted(ids) == sorted(p["place_id"] for p in d["places"])
    for p in d["places"]:
        assert p["place_id"] in themes[p["provenance"]["demo_theme"]], p["name"]


def test_rain_places_are_the_four_indoor_places():
    places = by_name()
    rain = {n for n, p in places.items() if p["provenance"]["demo_theme"] == "rain"}
    assert rain == RAIN
    for name, p in places.items():
        assert p["indoor"]["value"] is (name in RAIN), name


def test_no_place_misses_coordinates_address_or_hours():
    day = date.fromisoformat(data()["day"])
    for p in data()["places"]:
        loc = p["location"]
        assert 35.0 < loc["lat"] < 36.2 and 128.9 < loc["lng"] < 129.6, p["name"]
        assert p["provenance"]["address"].strip(), p["name"]
        assert p["provenance"]["hours_text"].strip(), p["name"]
        assert "재확인" in p["provenance"]["hours_checked"], p["name"]
        assert p["hours"]["value"], p["name"]
        for span in p["hours"]["value"]:
            assert span["open"][:10] == span["close"][:10] == day.isoformat(), p["name"]
            assert span["open"] < span["close"], p["name"]
        assert p["indoor"]["value"] in (True, False), p["name"]
        assert DEFAULT_POLICY.dwell_for(p["category"]) is not None, p["category"]


def test_start_and_return_is_taehwagang_station(monkeypatch):
    d = data()
    assert d["home"] == "home" and d["home_name"] == "태화강역"
    assert (d["points"]["home"]["lat"], d["points"]["home"]["lng"]) == TAEHWAGANG_STATION
    monkeypatch.setenv("TRAVEL_FIXTURE", DEMO16)
    from travel import context
    ctx = context._fixture_context("trip-demo16", None)
    assert (ctx.home.lat, ctx.home.lng) == TAEHWAGANG_STATION
    assert (ctx.position.lat, ctx.position.lng) == TAEHWAGANG_STATION


def test_legs_are_estimates_from_straight_lines_for_every_pair():
    d = data()
    assert d["legs_source"] == "estimate"
    locs = {k: (v["lat"], v["lng"]) for k, v in d["points"].items()}
    locs.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in d["places"]})
    assert len(d["legs"]) == len(locs) * (len(locs) - 1)
    for key, leg in d["legs"].items():
        a, b = (locs[k] for k in key.split(">"))
        lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
        h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
        m = round(2 * 6_371_000 * math.asin(math.sqrt(h)) * 1.3)
        assert leg == {"s": round(m / (40.0 / 3.6)), "m": m}, key


def test_demo16_recommends_and_drafts_a_course(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", DEMO16)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("d16"), "base_version": demo.ledger()["version"], "query": "경주",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"])
        ids = {p["place_id"] for p in data()["places"]}
        picks = [c["id"] for c in listed["candidates"] if c["place_id"] in ids][:2]
        assert len(picks) == 2, listed["candidates"]
        proposal = demo.draft(picks, listed["list_version"])
        assert proposal["status"] == "open"
        assert len(proposal["proposed"]["stops"]) == 2
