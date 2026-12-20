"""216곳 전체 시연 ①: 검색 전용 보조 카탈로그(지역 파일의 search_catalog).

spec(demo16-spec.json)은 places216.json을 보조 카탈로그로 둔다. 장소 검색과 검색으로 고른 곳 담기(include_place_ids)만
216곳 전체에서 되고, 추천 후보 풀·찜·목적지·구간(본 파일 장소끼리)은 그대로다. 그래서 spec 숫자(14:52·17:20·17:55·18:15,
tests/test_spec_profile.py)는 바뀌지 않는다. 보조 장소가 낀 구간만 추정식(직선 × 1.3 ÷ 40km/h)으로 채운다.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import new_id
from travel.providers import fixture
from travel.providers.fixture import FixtureError, FixtureProviders, catalog_extra, estimate_leg, search_catalog

SPEC = "demo16-spec.json"
PLACES216 = "places216.json"
# spec과 이름이 같은 216곳의 장소(216 id → spec id). 검색·담기에서는 spec 쪽 하나만 쓴다
SAME_NAME = {"P043": "tour-129778", "P021": "tour-2603509", "P018": "tour-128526", "P019": "tour-126207"}
JECHEON_CABLE = "P349"   # 제천 청풍호반케이블카(216곳에만 있다)


def raw(name):
    return json.loads((fixture.FIXTURE_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.delenv("TRAVEL_DEMO_SCENARIO", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", SPEC)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:30+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def search(http, q, **params):
    response = http.get("/v1/places/search", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()["hits"]


def new_trip(http):
    trip_id = http.post("/v1/trips", json={"session_id": new_id("sc"), "request_id": new_id("sc")}).json()["id"]
    url = "/v1/trips/%s/" % trip_id
    version = http.get(url + "conditions").json()["version"]
    said = http.post(url + "destination", json={
        "request_id": new_id("sc"), "base_version": version, "query": "경주",
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
    assert said["status"] == "set"
    return trip_id, url, http.get(url + "conditions").json()["version"]


# --- 파일 ------------------------------------------------------------------------------------------------


def test_only_the_spec_file_has_a_search_catalog():
    assert raw(SPEC)["search_catalog"] == PLACES216
    for name in ("demo16.json", PLACES216, "yangpyeong.json"):
        assert search_catalog(raw(name), name) is None
        assert FixtureProviders(name).extra == {}


def test_catalog_extra_drops_same_ids_and_names():
    spec = FixtureProviders(SPEC)
    assert len(spec.places) == 17
    assert len(spec.extra) == 216 - len(SAME_NAME) - 1  # P409는 spec 대릉원과 같은 곳(search_catalog_same)
    assert not set(SAME_NAME) & set(spec.extra) and JECHEON_CABLE in spec.extra
    assert not {p.name for p in spec.places} & {p.name for p in spec.extra.values()}
    assert spec.extra_day.isoformat() == raw(PLACES216)["day"]


@pytest.mark.parametrize("value, message", [(SPEC, "다른 지역 파일"), (3, "다른 지역 파일"), ("nope.json", "없습니다")])
def test_bad_catalog_values_fail(value, message):
    data = {**raw(SPEC), "search_catalog": value}
    with pytest.raises(FixtureError, match=message):
        name = search_catalog(data, SPEC)
        catalog_extra(name, [])


def test_a_catalog_cannot_chain(monkeypatch):
    chained = {**raw(PLACES216), "search_catalog": "demo16.json"}
    monkeypatch.setattr(fixture, "load_fixture", lambda name: chained)
    with pytest.raises(FixtureError, match="둘 수 없습니다"):
        catalog_extra(PLACES216, [])


# --- 구간: 본 파일끼리는 그대로, 보조 장소가 낀 구간만 추정 -------------------------------------------------------


def test_spec_legs_are_untouched_and_only_catalog_legs_are_estimated():
    spec = FixtureProviders(SPEC)
    legs = raw(SPEC)["legs"]
    assert not spec.legs_fallback
    for key, leg in legs.items():
        assert spec._legs[key] == leg and not spec._legs.estimated(key)
    # 본 파일 장소끼리 없는 구간은 예전처럼 없다(spec은 전체 추정을 끈다)
    keys = [*raw(SPEC)["points"], *(p.place_id for p in spec.places)]
    missing = ["{}>{}".format(a, b) for a in keys for b in keys if a != b and "{}>{}".format(a, b) not in legs]
    assert all(spec._legs.get(k) is None for k in missing[:50])
    assert spec._legs.get("home>gyeongju-nowhere") is None
    # 보조 장소가 낀 구간은 추정한다(양쪽 방향 같은 값)
    cable = spec.extra[JECHEON_CABLE].location
    there, back = spec._legs["home>" + JECHEON_CABLE], spec._legs[JECHEON_CABLE + ">home"]
    assert there == back == estimate_leg(spec.points["home"], cable)
    assert spec._legs.estimated("home>" + JECHEON_CABLE)


def test_trip_context_shifts_catalog_hours_to_the_trip_day(monkeypatch):
    from datetime import date

    monkeypatch.setenv("TRAVEL_FIXTURE", SPEC)

    from travel.context import make_providers

    made = make_providers(date(2026, 12, 25))
    opened = [p for p in made.extra.values() if p.hours.value]
    assert opened and all(i.open.date() == date(2026, 12, 25) for p in opened for i in p.hours.value)


# --- 검색 ------------------------------------------------------------------------------------------------


def test_spec_search_finds_all_216(server):
    hits = search(server, "제천")
    jecheon = [p["place_id"] for p in raw(PLACES216)["places"] if p["provenance"]["region"] == "제천"]
    assert len(jecheon) == 6 and {h["place_id"] for h in hits} == set(jecheon)
    assert all(h["addable"] for h in hits)
    assert any(h["place_id"] == JECHEON_CABLE and h["photo"] == JECHEON_CABLE + ".jpg" for h in hits)


@pytest.mark.parametrize("catalog_id, spec_id", sorted(SAME_NAME.items()))
def test_same_name_places_come_back_once_with_the_spec_id(server, catalog_id, spec_id):
    name = next(p["name"] for p in raw(SPEC)["places"] if p["place_id"] == spec_id)
    ids = [h["place_id"] for h in search(server, name, limit=50) if h["place"]["name"] == name]
    assert ids == [spec_id]


def test_spec_saved_place_stays_saved_and_catalog_saved_does_not(server):
    spec_saved = set(raw(SPEC)["saved"])
    for hit in search(server, "경주", limit=50):
        assert hit["saved"] == (hit["place_id"] in spec_saved)


# --- 담기: 보조 장소를 골라 코스 초안까지, 추천 후보는 그대로 -------------------------------------------------------


def test_spec_recommend_without_picks_is_unchanged(server, monkeypatch):
    trip_id, url, version = new_trip(server)
    plain = server.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version}).json()
    spec_ids = {p["place_id"] for p in raw(SPEC)["places"]}
    assert plain["candidates"] and all(c["place_id"] in spec_ids for c in plain["candidates"])

    # 보조 카탈로그를 끈 같은 파일과 같은 후보·같은 숫자
    no_catalog = {k: v for k, v in raw(SPEC).items() if k != "search_catalog"}
    real = fixture.load_fixture
    monkeypatch.setattr(fixture, "load_fixture", lambda name: no_catalog if name == SPEC else real(name))
    trip2, url2, version2 = new_trip(server)
    again = server.post(url2 + "recommend", json={"request_id": new_id("sc"), "base_version": version2}).json()
    keep = ("place_id", "rank", "travel_min", "detour_min", "origin")
    assert [{k: c[k] for k in keep} for c in again["candidates"]] == [{k: c[k] for k in keep} for c in plain["candidates"]]


def test_a_catalog_pick_goes_first_and_can_be_drafted(server):
    trip_id, url, version = new_trip(server)
    picked = server.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version,
                                                  "include_place_ids": [JECHEON_CABLE]}).json()
    first = picked["candidates"][0]
    assert (first["place_id"], first["rank"], first["origin"]) == (JECHEON_CABLE, 1, "saved_exact")
    assert first["travel_min"] is not None and first["travel_min"] > 60      # 울산 → 제천 추정 구간
    rest = {c["place_id"] for c in picked["candidates"][1:]}
    assert rest <= {p["place_id"] for p in raw(SPEC)["places"]}            # 나머지는 spec 후보 그대로
    made = server.post("/v1/itineraries", json={"request_id": new_id("sc"), "trip_id": trip_id,
                                                "candidate_ids": [first["id"]], "list_version": picked["list_version"]})
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["proposal"]["status"] == "open"                              # 승인 전: 확정 일정 없음(게이트 그대로)
    assert [s["place_id"] for s in body["proposal"]["proposed"]["stops"]] == [JECHEON_CABLE]


def test_a_same_name_pick_uses_the_spec_place(server):
    trip_id, url, version = new_trip(server)
    picked = server.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version,
                                                  "include_place_ids": ["P021", SAME_NAME["P021"]]}).json()
    ids = [c["place_id"] for c in picked["candidates"]]
    assert ids[0] == SAME_NAME["P021"] and "P021" not in ids                # 216 id는 무시, spec 월정교는 맨 앞


def test_places216_far_pick_is_kept_even_past_the_list_cap(monkeypatch):
    """216곳 모드: 양양을 목적지로 정한 뒤 제천의 곳을 담아도(귀가 조건을 어기는 먼 곳) 목록 맨 앞에 남는다. 목록 길이는 그대로다."""
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.delenv("TRAVEL_DEMO_SCENARIO", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        trip_id = http.post("/v1/trips", json={"session_id": new_id("sc"), "request_id": new_id("sc"),
                                               "start": "양양"}).json()["id"]
        url = "/v1/trips/%s/" % trip_id
        version = http.get(url + "conditions").json()["version"]
        assert http.post(url + "destination", json={
            "request_id": new_id("sc"), "base_version": version, "query": "양양",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()["status"] == "set"
        version = http.get(url + "conditions").json()["version"]
        plain = http.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version}).json()
        picked = http.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version,
                                                    "include_place_ids": [JECHEON_CABLE]}).json()
    ids = [c["place_id"] for c in picked["candidates"]]
    assert ids[0] == JECHEON_CABLE and len(ids) == len(plain["candidates"])
    assert ids[1:] == [c["place_id"] for c in plain["candidates"]][: len(ids) - 1]


def test_spec_destinations_and_points_are_the_base_file():
    """보조 카탈로그의 지역 이름(35개)은 목적지로 더하지 않는다(음성 목적지 답의 부분 일치가 넓어진다, Fable 검토 #157)."""
    spec = FixtureProviders(SPEC)
    assert spec.destinations == raw(SPEC)["destinations"]
    assert set(spec.points) == set(raw(SPEC)["points"])


def test_spec_region_card_add_cannot_set_the_region(server):
    """spec에서 검색 카드 [담기]가 지역(제천)을 목적지로 정하려 하면 정해지지 않는다(화면은 "목적지 하나로 정하지 못해,
    고른 곳만 담았어요"). 목적지 경주가 있는 여행이면 고른 곳은 맨 앞에 담긴다(test_a_catalog_pick_goes_first...)."""
    trip_id, url, version = new_trip(server)
    said = server.post(url + "destination", json={"request_id": new_id("sc"), "base_version": version,
                                                  "query": "제천"}).json()
    assert said["status"] != "set"
    ledger = server.get(url + "conditions").json()
    assert next(c["value"] for c in ledger["conditions"] if c["key"] == "destination")["name"] == "경주"
    picked = server.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": ledger["version"],
                                                  "include_place_ids": [JECHEON_CABLE]}).json()
    assert picked["candidates"][0]["place_id"] == JECHEON_CABLE


def test_p409_is_the_spec_daereungwon():
    """P409 경주 대릉원 일원은 spec 대릉원과 같은 곳이라 검색·담기에서 뺀다(담으면 추정 구간이라 대본 숫자가 달라진다)."""
    assert raw(SPEC)["search_catalog_same"] == {"P409": "tour-1492402"}
    assert "P409" not in FixtureProviders(SPEC).extra


def test_p409_does_not_show_in_search_or_add(server):
    names = [h["place_id"] for h in search(server, "대릉원", limit=50)]
    assert names == ["tour-1492402"]
    trip_id, url, version = new_trip(server)
    picked = server.post(url + "recommend", json={"request_id": new_id("sc"), "base_version": version,
                                                  "include_place_ids": ["P409"]}).json()
    assert "P409" not in [c["place_id"] for c in picked["candidates"]]


@pytest.mark.parametrize("same, message", [({"P409": "nope"}, "search_catalog_same"), (["P409"], "search_catalog_same")])
def test_bad_same_table_fails(same, message):
    from travel.providers.fixture import catalog_same

    with pytest.raises(FixtureError, match=message):
        catalog_same({**raw(SPEC), "search_catalog_same": same}, SPEC)


def test_spec_gyeongju_still_resolves_to_the_spec_point(server):
    trip_id, url, version = new_trip(server)
    ledger = server.get(url + "conditions").json()
    dest = next(c["value"] for c in ledger["conditions"] if c["key"] == "destination")
    assert dest["name"] == "경주"
