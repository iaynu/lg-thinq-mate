"""시연 장소 16곳 지역 파일(travel/fixtures/demo16.json) 테스트.

TRAVEL_FIXTURE=demo16.json으로 16곳이 로드되는지, 주제 엔진이 rain·rest·day 4곳·sea 3곳(보문호 빠짐)을 내는지, rain 4곳이 모두 실내인지,
좌표·주소·영업시간이 빠진 장소가 없는지, 출발·귀가가 울산 태화강역인지, 서버 코어가 추천 1회·코스 초안 1회 도는지 본다.
근거: docs/iaynu/places-16.md.
"""

import json
import math
import re
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo, new_id
from travel.engine import EngineSnapshot, TasteProfile, TravelEngine, theme_fits
from travel.engine.policy import DEFAULT_POLICY, THEMES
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
BOMUNHO = "tour-126134"
EXPECTED_THEMES = {
    "rain": RAIN,
    "rest": {"태화강 국가정원", "경북천년숲정원", "통도사", "월정교"},
    "day": {"대릉원", "첨성대", "동궁과 월지", "불국사"},
    "sea": {"대왕암공원", "간절곶", "양남 주상절리"},
}
THEME_KEY = {t.title: t.key for t in THEMES}
KST = timezone(timedelta(hours=9))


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


def themed(saved=()):
    """주제 엔진(둘러보기 추천, 목적지 없음)이 이 파일로 낸 목록. 출발 = 태화강역, 시각 = 시연일 10시."""
    fx = FixtureProviders(DEMO16)
    places = {p.place_id: p for p in fx.places}
    snap = EngineSnapshot(trip_id="t", conditions_version=1, now=datetime(2026, 12, 19, 10, 0, tzinfo=KST), conditions=[])
    found, _, _ = TravelEngine(fx).recommend_for(snap, fx.points["home"], fx.points["home"],
                                                 [places[i] for i in saved], TasteProfile())
    return found


def names_by_theme(found):
    names = {p["place_id"]: p["name"] for p in data()["places"]}
    out = {}
    for c in found:
        out.setdefault(THEME_KEY[c.theme], set()).add(names[c.place_id])
    return out


def test_theme_engine_gives_rain_rest_day_four_and_sea_three():
    """주인 결정(2026-12-17): 지역 파일은 그대로 두고, 바다는 3곳이다. 보문호는 호수라 엔진 규칙상 바다에 못 들어간다."""
    found = themed()
    assert names_by_theme(found) == EXPECTED_THEMES
    assert [THEME_KEY[c.theme] for c in found] == ["rain"] * 4 + ["rest"] * 4 + ["day"] * 4 + ["sea"] * 3
    assert [c.rank for c in found] == list(range(1, 16))
    assert BOMUNHO not in {c.place_id for c in found}


SAVED = ("tour-2603509", "tour-2904241", "tour-127515")  # 찜: 월정교, 여미온 황리단길점, 대왕암공원(확정 시연 대본, 주인 결정 2026-12-17)


def test_saved_places_are_the_three_of_the_script():
    names = {p["place_id"]: p["name"] for p in data()["places"]}
    assert tuple(data()["saved"]) == SAVED
    assert [names[i] for i in SAVED] == ["월정교", "여미온 황리단길점", "대왕암공원"]


def test_saved_places_do_not_change_the_themes():
    found = themed(saved=SAVED)
    assert names_by_theme(found) == EXPECTED_THEMES
    firsts = {}
    for c in found:
        firsts.setdefault(THEME_KEY[c.theme], c)
    # 찜은 그 주제 묶음의 맨 앞에 온다(기본 순서에서 월정교는 rest, 여미온은 rain, 대왕암공원은 sea)
    assert {k: (c.place_id, c.origin) for k, c in firsts.items() if k != "day"} == {
        "rain": ("tour-2904241", "saved_exact"), "rest": ("tour-2603509", "saved_exact"),
        "sea": ("tour-127515", "saved_exact")}


def test_bomunho_fits_no_sea_and_loses_day_and_rest_to_fuller_places():
    """보문호의 맞는 정도는 day 3 · rest 2이고 sea는 없다. day·rest는 더 맞는 4곳씩으로 이미 찬다."""
    fx = FixtureProviders(DEMO16)
    bomunho = next(p for p in fx.places if p.place_id == BOMUNHO)
    fits = {THEMES[i].key: score for i, score in theme_fits(bomunho)}
    assert "sea" not in fits and fits == {"day": 3, "rest": 2}


def test_file_theme_notes_match_the_engine_except_bomunho():
    """demo_themes·provenance.demo_theme은 처음 배정표(로더·엔진은 읽지 않음)다. 보문호(sea)만 엔진 결과와 다르다."""
    d = data()
    assert list(d["demo_themes"]) == ["rain", "rest", "day", "sea"]
    engine = {c.place_id: THEME_KEY[c.theme] for c in themed()}
    for p in d["places"]:
        assert p["place_id"] in d["demo_themes"][p["provenance"]["demo_theme"]], p["name"]
        if p["place_id"] == BOMUNHO:
            assert p["provenance"]["demo_theme"] == "sea" and p["place_id"] not in engine
        else:
            assert engine[p["place_id"]] == p["provenance"]["demo_theme"], p["name"]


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


def test_demo16_browse_recommend_lists_fifteen_in_four_themes(monkeypatch):
    """목적지 없이 둘러보기 추천: 주제 4개, 15곳(sea 3곳이라 shortage), 보문호 없음."""
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", DEMO16)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        demo = Demo(http)
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        assert [THEME_KEY[t] for t in listed["themes"]] == ["rain", "rest", "day", "sea"]
        assert len(listed["candidates"]) == 15 and listed["shortage"] is True
        assert [c["rank"] for c in listed["candidates"]] == list(range(1, 16))
        assert BOMUNHO not in {c["place_id"] for c in listed["candidates"]}
        assert sum(THEME_KEY[c["theme"]] == "sea" for c in listed["candidates"]) == 3


def test_photos_are_named_by_place_id_and_listed_in_credits():
    """사진 이름은 tour-<contentid>.jpg이고 credits.json이 16곳을 모두 적는다(출처 확인 전, 시연용)."""
    from pathlib import Path
    places_dir = Path(__file__).resolve().parents[2] / "web" / "demo" / "assets" / "places"
    doc = json.loads((places_dir / "credits.json").read_text(encoding="utf-8"))
    assert doc["status"] == "출처 확인 전, 시연용"
    credits = doc["photos"]
    places = data()["places"]
    # 장소 64곳·216곳의 사진 줄(키 P<번호>, set places64·places216-unverified)은 test_places64_fixture.py·test_places216_fixture.py가 본다.
    # 시연 16곳 줄(tour-*)은 그대로 16개다.
    assert {k for k in credits if not re.fullmatch(r"P\d{3}", k)} == {p["place_id"] for p in places}
    for p in places:
        assert p["provenance"]["photo_file"] == p["place_id"] + ".jpg", p["name"]
        row = credits[p["place_id"]]
        assert row["file"] == p["provenance"]["photo_file"] and row["name"] == p["name"]
        assert all(row[k] for k in ("author", "license", "source_url")), p["name"]
    assert (places_dir / "README.md").is_file()
    ignore = (places_dir.parents[3] / ".gitignore").read_text(encoding="utf-8")
    assert "web/demo/assets/places/*" in ignore
    assert "!web/demo/assets/places/tour-*.jpg" in ignore


def test_committed_photos_are_the_small_copies_without_exif():
    """올린 사진은 화면용으로 줄인 16장뿐이다. 원본(큰 파일, EXIF·GPS)이 섞이지 않았는지 본다."""
    from pathlib import Path
    places_dir = Path(__file__).resolve().parents[2] / "web" / "demo" / "assets" / "places"
    # P<번호 3자리>.jpg(장소 64곳 사진)만 뺀다(그쪽은 test_places64_fixture.py가 본다). 나머지 사진 파일은 모두 16장과 비교한다.
    photos = sorted(p for p in places_dir.iterdir()
                    if p.name not in ("README.md", "credits.json") and not re.fullmatch(r"P\d{3}\.jpg", p.name))
    assert [p.name for p in photos] == sorted(pl["place_id"] + ".jpg" for pl in data()["places"])
    total = 0
    for p in photos:
        raw = p.read_bytes()
        total += len(raw)
        assert len(raw) <= 450 * 1024, p.name
        assert "APP1" not in _jpeg_header_markers(raw), p.name  # EXIF·XMP(GPS 포함)는 APP1에 든다
    assert total <= 5.5 * 1024 * 1024


def _jpeg_header_markers(raw):
    """JPEG 머리(SOS 앞)의 마커 이름. APP1=0xE1, APP2=0xE2(색 프로필)."""
    assert raw[:2] == b"\xff\xd8"
    names, i = [], 2
    while i + 4 <= len(raw):
        assert raw[i] == 0xFF
        marker = raw[i + 1]
        if marker == 0xDA:  # SOS: 그림 데이터 시작
            break
        names.append("APP%d" % (marker - 0xE0) if 0xE0 <= marker <= 0xEF else "%02X" % marker)
        i += 2 + int.from_bytes(raw[i + 2:i + 4], "big")
    return names
