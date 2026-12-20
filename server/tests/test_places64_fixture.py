"""시연 장소 64곳 지역 파일(travel/fixtures/places64.json)과 사진 테스트.

64곳의 필수 칸·중복 ID·유형 규칙(관광지12·문화시설14·레포츠28·쇼핑38·음식점39만)·영업시간("확인 불가"는 null)·찜/주변 구성,
이동 시간 추정식, 사진 파일(P<번호>.jpg) 존재·크기·메타데이터 없음, credits.json 일치, 시연 서버 기본값 불변을 본다.
근거: docs/iaynu/places-64.md. 원본 xlsx는 저장소에 없으므로 이 테스트는 파일 안의 값끼리만 맞춘다.
"""

import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_demo16_fixture import _jpeg_header_markers
from travel.engine import EngineSnapshot, TasteProfile, TravelEngine
from travel.engine.policy import DEFAULT_POLICY
from travel.providers import FixtureProviders, check_fixture, fixture

PLACES64 = "places64.json"
PLACES_DIR = Path(__file__).resolve().parents[2] / "web" / "demo" / "assets" / "places"
ALLOWED_TYPES = {"12", "14", "28", "38", "39"}
# 엔진 업종 → 유형 번호(docs/iaynu/region-fixture.md 4절)
CATEGORY_TYPE = {"카페": "39", "빵집": "39", "식당": "39", "전시": "14", "문화시설": "14", "관광지": "12", "공원": "12",
                 "산책": "12", "해변": "12", "레포츠": "28", "쇼핑": "38", "시장": "38", "마트": "38"}
THEMES = {"rain", "rest", "day", "sea"}
CC_RE = re.compile(r"^CC BY(-SA)? \d\.\d( kr)?$")
KST = timezone(timedelta(hours=9))


def data():
    return json.loads((fixture.FIXTURE_DIR / PLACES64).read_text(encoding="utf-8"))


def places():
    return data()["places"]


def test_places64_loads_through_travel_fixture(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES64)
    check_fixture()
    fx = FixtureProviders(fixture.fixture_name())
    assert len(fx.places) == 64
    assert len({p.place_id for p in fx.places}) == 64
    assert fx.saved == data()["saved"] and len(fx.saved) == 16


def test_ids_are_unique_and_match_db_numbers():
    ps = places()
    assert len(ps) == 64
    assert len({p["place_id"] for p in ps}) == 64
    assert len({p["name"] + p["provenance"]["address"] for p in ps}) == 64
    for p in ps:
        assert re.fullmatch(r"P\d{3}", p["place_id"]), p["name"]
        assert p["provenance"]["db_no"] == p["place_id"], p["name"]


def test_every_place_has_the_required_fields():
    for p in places():
        n = p["name"]
        assert p["name"] and p["provenance"]["address"] and p["provenance"]["region"], n
        loc = p["location"]
        assert 33 <= loc["lat"] <= 39 and 124 <= loc["lng"] <= 132, n   # 남한 안
        assert p["category"] in DEFAULT_POLICY.dwell_defaults, n          # 체류 기본값이 있는 업종
        assert p["source_kind"] == "search", n
        assert p["indoor"]["source"] in ("team_survey", "none") and p["hours"]["source"] in ("team_survey", "none"), n
        for key in ("sheet_hours_status", "hours_text", "kind", "course_id", "role", "demo_theme", "selection"):
            assert p["provenance"][key], (n, key)
        assert p["provenance"]["ops"]["notes"] and p["provenance"]["video"]["main"]["url"], n
        assert isinstance(p["tags"], list)


def test_type_rule_only_the_five_allowed_types():
    """주인 결정: 관광지 12·문화시설 14·레포츠 28·쇼핑 38·음식점 39만. 업종과 유형 번호가 서로 맞아야 한다."""
    for p in places():
        ctype = p["provenance"]["contenttypeid"]
        assert ctype in ALLOWED_TYPES, p["name"]
        assert CATEGORY_TYPE[p["category"]] == ctype, (p["name"], p["category"], ctype)
    assert {p["provenance"]["contenttypeid"] for p in places()} <= ALLOWED_TYPES


def test_hours_are_one_day_intervals_or_unknown():
    """영업시간 없음·점포별 상이는 null("확인 불가"). 있으면 시연 날짜 하루 구간이고 닫는 시각이 여는 시각보다 늦다."""
    d = data()
    unknown = 0
    for p in d["places"]:
        h = p["hours"]
        if h["value"] is None:
            unknown += 1
            assert h["source"] == "none", p["name"]
            continue
        assert h["source"] == "team_survey" and h["value"], p["name"]
        for iv in h["value"]:
            a, b = datetime.fromisoformat(iv["open"]), datetime.fromisoformat(iv["close"])
            assert a.date().isoformat() == d["day"] and a < b, p["name"]
            assert b - a <= timedelta(hours=24), p["name"]
    # 시트가 시간을 못 적은 곳 + 점포별로 달라 하나로 못 정한 곳(출처 상이 1곳 포함)
    assert unknown == sum(1 for p in d["places"] if p["provenance"]["sheet_hours_status"] == "확인 불가") + 2
    # 시트가 "확인 불가"로 적은 곳은 모두 null이다
    assert all(p["hours"]["value"] is None for p in d["places"] if p["provenance"]["sheet_hours_status"] == "확인 불가")


def test_indoor_follows_the_sheet():
    for p in places():
        sheet = p["provenance"]["sheet_indoor"]
        expected = {"실내": True, "실외": False}.get(sheet)   # 실내·실외 섞임 = 확인 불가(null)
        assert p["indoor"]["value"] is expected, (p["name"], sheet)
        assert (p["indoor"]["source"] == "none") == (expected is None), p["name"]


def test_sixteen_courses_of_four_with_one_saved_each():
    d = data()
    ps = {p["place_id"]: p for p in d["places"]}
    assert [c["course_id"] for c in d["courses"]] == ["C%02d" % i for i in range(1, 17)]
    assert len(d["courses"]) == 16 and len({c["region"] for c in d["courses"]}) == 16
    seen = []
    for c in d["courses"]:
        ids = [c["saved"]] + c["nearby"]
        seen += ids
        assert len(ids) == 4 and len(set(ids)) == 4, c["course_id"]
        assert {ps[i]["provenance"]["course_id"] for i in ids} == {c["course_id"]}
        assert {ps[i]["provenance"]["region"] for i in ids} == {c["region"]}
        assert ps[c["saved"]]["provenance"]["role"] == "찜"
        assert all(ps[i]["provenance"]["role"] == "주변 추천" for i in c["nearby"])
        assert all(ps[i]["provenance"]["demo_theme"] == c["theme"] for i in ids)
        assert all(ps[i]["provenance"]["saved_place"] == c["saved"] for i in ids)
        assert c["theme"] in THEMES and c["visit_order"] and c["adjust_note"] and c["video"]["url"]
        assert d["destinations"][c["region"]] == c["course_id"]
    assert sorted(seen) == sorted(ps)                     # 64곳이 빠짐·겹침 없이 16코스에 나뉜다
    assert d["saved"] == [c["saved"] for c in d["courses"]]
    assert {k: len(v) for k, v in d["demo_themes"].items()} == {t: 16 for t in THEMES}
    assert Counter(p["provenance"]["role"] for p in ps.values()) == {"찜": 16, "주변 추천": 48}


def test_legs_are_estimates_from_straight_lines():
    d = data()
    assert d["legs_source"] == "estimate"
    locs = {k: (v["lat"], v["lng"]) for k, v in d["points"].items()}
    locs.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in d["places"]})
    # 지역 안(지역 점 + 4곳) 20개 × 16 + 집 ↔ (지역 점 16 + 장소 64) 양방향 160
    assert len(d["legs"]) == 16 * 20 + 80 * 2
    for key, leg in d["legs"].items():
        a, b = (locs[k] for k in key.split(">"))
        lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
        h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
        m = round(2 * 6_371_000 * math.asin(math.sqrt(h)) * 1.3)
        near = min(m, 30_000)  # 도로 거리 앞 30km는 40km/h, 넘는 부분은 80km/h(주인 결정 2026-12-21)
        assert leg == {"s": round(near / (40.0 / 3.6) + (m - near) / (80.0 / 3.6)), "m": m}, key


def test_engine_recommends_the_four_places_of_a_region():
    """엔진이 이 파일을 읽어 지역 점에서 둘러보기 추천을 낸다(대전·경주는 반경 50km 안에 그 지역 4곳뿐)."""
    fx = FixtureProviders(PLACES64)
    snap = EngineSnapshot(trip_id="t", conditions_version=1, now=datetime(2026, 12, 19, 10, 0, tzinfo=KST), conditions=[])
    for course in data()["courses"]:
        if course["course_id"] not in ("C01", "C09"):
            continue
        found, _, _ = TravelEngine(fx).recommend_for(snap, fx.points[course["course_id"]], fx.points["home"], [], TasteProfile())
        assert {c.place_id for c in found} == {course["saved"], *course["nearby"]}, course["region"]


def test_places64_is_not_read_by_default():
    """시연 서버는 places64.json을 기본으로 읽지 않는다. 환경 변수로 고를 때만 쓴다."""
    assert fixture.DEFAULT_FIXTURE != PLACES64
    app_dir = Path(__file__).resolve().parents[1] / "app"
    assert not any("places64" in f.read_text(encoding="utf-8") for f in app_dir.glob("*.py"))


def photo_files():
    return sorted(p for p in PLACES_DIR.iterdir() if re.fullmatch(r"P\d{3}\.jpg", p.name))


def test_photos_exist_for_every_uploaded_place_and_nothing_else():
    """places64의 사진 21장은 그대로다. 사진 폴더에는 places216-unverified 사진(P<번호>.jpg)이 더 있을 수 있다(그쪽은 test_places216_fixture.py가 본다)."""
    ps = places()
    uploaded = {p["place_id"] for p in ps if p["provenance"]["photo_file"]}
    credits = json.loads((PLACES_DIR / "credits.json").read_text(encoding="utf-8"))["photos"]
    assert {f.name for f in photo_files()} >= {pid + ".jpg" for pid in uploaded}
    assert len(uploaded) == 21
    assert {pid for pid, v in credits.items() if v.get("set") == "places64"} == uploaded
    for p in ps:
        photo = p["provenance"]["photo"]
        if p["provenance"]["photo_file"]:
            assert p["provenance"]["photo_file"] == p["place_id"] + ".jpg" == photo["file"], p["name"]
            assert photo["status"] == "올림" and photo["reason"] is None
        else:
            # 라이선스·작가·원본 URL이 분명하지 않은 사진은 places64에서 올리지 않고 이유를 남긴다.
            # (같은 번호의 사진이 있다면 places216 사진 PR이 권리 확인 전 줄로 올린 것이다.)
            assert photo["file"] is None and photo["status"] == "올리지 않음" and photo["reason"], p["name"]
            if (PLACES_DIR / (p["place_id"] + ".jpg")).exists():
                assert credits[p["place_id"]]["set"] == "places216-unverified", p["name"]


def test_uploaded_photos_are_small_jpegs_without_metadata():
    total = 0
    for f in photo_files():
        raw = f.read_bytes()
        total += len(raw)
        assert len(raw) <= 150 * 1024 + 1024, f.name          # 장당 약 150KB
        assert raw[:2] == b"\xff\xd8", f.name
        markers = _jpeg_header_markers(raw)
        assert "APP1" not in markers and "APP2" not in markers, f.name   # EXIF·XMP(GPS)·색 프로필 없음
        assert max(_jpeg_size(raw)) <= 1000, f.name
    assert total <= len(photo_files()) * 160 * 1024


def _jpeg_size(raw):
    """SOF 마커에서 (너비, 높이)."""
    i = 2
    while i < len(raw):
        assert raw[i] == 0xFF
        marker = raw[i + 1]
        length = int.from_bytes(raw[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(raw[i + 7:i + 9], "big"), int.from_bytes(raw[i + 5:i + 7], "big")
        i += 2 + length
    raise AssertionError("SOF 없음")


def test_credits_match_the_uploaded_photos():
    credits = json.loads((PLACES_DIR / "credits.json").read_text(encoding="utf-8"))["photos"]
    mine = {k: v for k, v in credits.items() if v.get("set") == "places64"}
    ps = {p["place_id"]: p for p in places()}
    uploaded = {pid for pid, p in ps.items() if p["provenance"]["photo_file"]}
    assert set(mine) == uploaded                               # 올린 사진마다 한 줄, 안 올린 사진은 줄 없음
    for pid, row in mine.items():
        p = ps[pid]
        assert row["file"] == p["provenance"]["photo_file"] and row["name"] == p["name"] and row["db_no"] == pid
        assert CC_RE.match(row["license"]), pid                 # 출처·라이선스가 분명한 것(CC)만
        assert row["license_url"].startswith("https://creativecommons.org/licenses/"), pid
        assert row["author"] and row["source_url"].startswith("https://"), pid
        assert "작가 미상" not in row["author"] and "채널" not in row["author"], pid
        assert row["modified"], pid                             # CC BY(-SA) 변경 표시
        assert (p["provenance"]["photo"]["author"], p["provenance"]["photo"]["license"]) == (row["author"], row["license"])
    # 시연 16곳 줄은 그대로(작가·라이선스·URL 모두 "확인 전" 또는 표의 값). 그 밖의 줄은 P<번호> 키뿐이다(places64·places216-unverified).
    old = {k: v for k, v in credits.items() if not re.fullmatch(r"P\d{3}", k)}
    assert len(old) == 16 and all(k.startswith("tour-") and "set" not in v for k, v in old.items())
    assert all(v.get("set") in ("places64", "places216-unverified") for k, v in credits.items() if k not in old)
