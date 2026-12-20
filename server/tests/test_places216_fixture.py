"""시연 장소 216곳 지역 파일(travel/fixtures/places216.json)과 사진 테스트.

216곳의 필수 칸·DB 번호 중복·유형 규칙(관광지12·문화시설14·레포츠28·쇼핑38·음식점39만)·영업시간("확인 불가"는 null)·
지역(찜 1 + 추천 후보 5)·서비스 테마(6개 × 6개 지역)·영상 핀·기존 64곳·demo16과의 겹침·이동 시간 추정식, 사진 파일(P<번호>.jpg)↔credits.json 일치,
시연 서버 기본값 불변을 본다. 근거: docs/iaynu/places-216.md. 원본 zip은 저장소에 없으므로 이 테스트는 파일 안의 값끼리만 맞춘다.
"""

import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import main
from test_demo16_fixture import _jpeg_header_markers
from test_mvp_demo import Demo, new_id
from test_places64_fixture import ALLOWED_TYPES, CATEGORY_TYPE, CC_RE, PLACES_DIR, _jpeg_size
from travel import region_first
from travel.engine import EngineSnapshot, TasteProfile, TravelEngine
from travel.engine.policy import DEFAULT_POLICY
from travel.providers import FixtureProviders, check_fixture, fixture

PLACES216 = "places216.json"
THEMES = ("근교 나들이", "자연과 힐링", "바다와 드라이브", "실내 나들이", "역사와 문화", "체험과 액티비티")
KST = timezone(timedelta(hours=9))
# 영업시간 값이 원문에 적힌 시각과 글자로 안 맞는 두 곳(기존 64곳과 같은 원문·같은 값, #136에서 확인한 값)
HOURS_NOT_IN_TEXT = {"P122", "P019"}
# 사진출처.csv가 CC로 적었고 이미 올라가 있는 사진(#136). 216곳에서 다시 올리지 않는다. P156은 병합 전에 뺀 사진이라 여기 없다(사진 PR에서 권리 확인 전 줄로 올림).
REUSED_PHOTOS = {"P018", "P057", "P213", "P217", "P218", "P219", "P221", "P222", "P225", "P226", "P227", "P229", "P230", "P231", "P237"}
# 얼굴이 식별되는 사진(주인 결정 2026-12-20으로 올림). credits 줄에 people·consent false가 있어야 하고, 이 목록과 번호가 같아야 한다.
FACE_PHOTOS = {"P122": "방송 출연자 3명", "P123": "방송 출연자 3명", "P125": "방송 출연자 3명", "P152": "방송 출연자 3명",
               "P224": "여성 2명", "P228": "남성 노인 1명", "P232": "방송 출연자 2명"}
BLURRED_PHOTOS = {"P465"}       # 간판 전화번호를 흐리게 처리한 판만 올림
UNVERIFIED_SET = "places216-unverified"
NOTE_BASE = "권리 확인 전 시연용. 공개 저장소에 올라가 있음. 시연 뒤 확인·정리"
# 사진 안에 블로그 이름이 찍힌 사진(눈으로 읽은 것), 그 밖의 이름·기관·업체 표시 사진, 간판·광고에 적힌 휴대전화 번호가 읽히는 사진
BLOG_MARKED = {"P305", "P306", "P337", "P367", "P371", "P378", "P383", "P384", "P390", "P425", "P452", "P461", "P462", "P465"}
OTHER_MARKED = {"P308", "P319", "P322", "P340", "P375", "P379", "P389", "P393", "P444", "P449"}
PHONE_VISIBLE = {"P342", "P449"}
UNVERIFIED_LICENSES = ("재사용 조건 미확인", "미확인", "유튜브 썸네일 · 별도 허락 미확인", "CC BY 2.0 kr")   # CSV 값 그대로(P156만 CC 표기)
KNOWN_TAGS = {"실내", "전시", "산책", "대숲", "숲", "강변 전망", "역사", "유적", "문화재", "바다", "해변", "해안"}


def data():
    return json.loads((fixture.FIXTURE_DIR / PLACES216).read_text(encoding="utf-8"))


def places():
    return data()["places"]


def places64():
    return json.loads((fixture.FIXTURE_DIR / "places64.json").read_text(encoding="utf-8"))


def test_places216_loads_through_travel_fixture(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    check_fixture()
    fx = FixtureProviders(fixture.fixture_name())
    assert len(fx.places) == 216
    assert len({p.place_id for p in fx.places}) == 216
    assert fx.saved == data()["saved"] and len(fx.saved) == 36


def test_ids_are_unique_and_match_db_numbers():
    ps = places()
    assert len(ps) == 216
    assert len({p["place_id"] for p in ps}) == 216
    assert len({p["name"] for p in ps}) == 216
    assert len({p["name"] + p["provenance"]["address"] for p in ps}) == 216
    for p in ps:
        assert re.fullmatch(r"P\d{3}", p["place_id"]), p["name"]
        assert p["provenance"]["db_no"] == p["place_id"], p["name"]


def test_every_place_has_the_required_fields():
    for p in places():
        n = p["name"]
        pv = p["provenance"]
        assert p["name"] and pv["address"] and pv["region"], n
        loc = p["location"]
        assert 33 <= loc["lat"] <= 39 and 124 <= loc["lng"] <= 132, n   # 남한 안
        assert p["category"] in DEFAULT_POLICY.dwell_defaults, n          # 체류 기본값이 있는 업종
        assert p["source_kind"] == "search", n
        assert p["indoor"]["source"] in ("team_survey", "none") and p["hours"]["source"] in ("team_survey", "none"), n
        for key in ("sheet_hours_status", "hours_text", "hours_basis", "kind", "course_id", "role", "service_theme", "selection",
                    "origin", "region_order", "saved_place", "feature", "coord_basis"):
            assert pv[key], (n, key)
        assert pv["ops"]["notes"] and pv["ops"]["source"]["text"] and pv["video"]["url"].startswith("https://www.youtube.com/"), n
        assert set(p["tags"]) <= KNOWN_TAGS, n
        # 주인 결정: 찜 기준 직선거리 열은 넣지 않는다
        assert not any("distance" in k or "직선" in k for k in pv), n


def test_type_rule_only_the_five_allowed_types():
    """주인 결정: 관광지 12·문화시설 14·레포츠 28·쇼핑 38·음식점 39만. 업종과 유형 번호가 서로 맞아야 한다."""
    for p in places():
        ctype = p["provenance"]["contenttypeid"]
        assert ctype in ALLOWED_TYPES, p["name"]
        assert CATEGORY_TYPE[p["category"]] == ctype, (p["name"], p["category"], ctype)
    assert Counter(p["provenance"]["contenttypeid"] for p in places()) == {"12": 128, "39": 37, "14": 34, "38": 12, "28": 5}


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
    sheet_unknown = [p for p in d["places"] if p["provenance"]["sheet_hours_status"] == "확인 불가"]
    assert len(sheet_unknown) == 56                      # README: 56곳은 운영시간 불명확
    assert all(p["hours"]["value"] is None for p in sheet_unknown)
    # 시트는 시간을 적었지만 점포별로 달라 하나로 못 정한 곳: 전주남부시장 1곳
    assert [p["place_id"] for p in d["places"] if p["hours"]["value"] is None and p not in sheet_unknown] == ["P228"]
    assert unknown == 57


def test_hours_values_appear_in_the_sheet_text():
    """기계로 하는 점검: 여는·닫는 시각이 원문에 적힌 시각(HH:MM 또는 N시)이고, 상시 개방이면 원문에 상시·24시간이 있다."""
    for p in places():
        v, text = p["hours"]["value"], p["provenance"]["hours_text"]
        if v is None or p["place_id"] in HOURS_NOT_IN_TEXT:
            continue
        written = {(int(h), m) for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", text)} | {(int(h), "00") for h in re.findall(r"(\d{1,2})시", text)}
        if len(v) == 1 and v[0]["open"].endswith("T00:00:00+09:00") and v[0]["close"].endswith("T23:59:00+09:00"):
            assert re.search(r"상시|24시간", text), p["name"]
            continue
        for iv in v:
            for edge in ("open", "close"):
                t = datetime.fromisoformat(iv[edge])
                hour = t.hour + (24 if t.day == 20 else 0)
                assert (hour, "%02d" % t.minute) in written or (t.hour, "%02d" % t.minute) in written, (p["name"], edge, text)


def test_indoor_follows_the_sheet():
    for p in places():
        sheet = p["provenance"]["sheet_indoor"]
        expected = {"실내": True, "실외": False}.get(sheet)   # 실내·실외 섞임 = 확인 불가(null)
        assert p["indoor"]["value"] is expected, (p["name"], sheet)
        assert (p["indoor"]["source"] == "none") == (expected is None), p["name"]
    assert Counter(p["provenance"]["sheet_indoor"] for p in places()) == {"실외": 94, "실내": 68, "실내·실외": 54}


def test_thirty_six_regions_of_six_with_one_saved_each():
    d = data()
    ps = {p["place_id"]: p for p in d["places"]}
    assert [c["course_id"] for c in d["courses"]] == ["C%02d" % i for i in range(1, 37)]
    assert len({c["region"] for c in d["courses"]}) == 36
    seen = []
    for c in d["courses"]:
        ids = [c["saved"]] + c["nearby"]
        seen += ids
        assert len(c["nearby"]) == 5 and len(set(ids)) == 6, c["course_id"]       # 찜 1 + 추천 후보 5
        assert {ps[i]["provenance"]["course_id"] for i in ids} == {c["course_id"]}
        assert {ps[i]["provenance"]["region"] for i in ids} == {c["region"]}
        assert {ps[i]["provenance"]["service_theme"] for i in ids} == {c["theme"]}
        assert ps[c["saved"]]["provenance"]["role"] == "찜"
        assert all(ps[i]["provenance"]["role"] == "주변 추천" for i in c["nearby"])
        assert all(ps[i]["provenance"]["saved_place"] == c["saved"] for i in ids)
        assert [ps[i]["provenance"]["region_order"] for i in ids] == [1, 2, 3, 4, 5, 6]   # 추천 순서는 카드 표시용
        assert c["video"]["url"].startswith("https://www.youtube.com/")
        assert {ps[i]["provenance"]["video"]["region_video_url"] for i in ids} == {c["video"]["url"]}
        assert d["destinations"][c["region"]] == c["course_id"]
    assert sorted(seen) == sorted(ps)                     # 216곳이 빠짐·겹침 없이 36개 지역에 나뉜다
    assert d["saved"] == [c["saved"] for c in d["courses"]]
    assert Counter(p["provenance"]["role"] for p in ps.values()) == {"찜": 36, "주변 추천": 180}


def test_six_service_themes_of_six_regions():
    """테마 필터는 서비스 테마를 쓴다('추천 주제'는 옛 분류라 sheet_theme에만 남는다)."""
    d = data()
    assert tuple(d["service_themes"]) == THEMES
    for theme, course_ids in d["service_themes"].items():
        assert len(course_ids) == 6, theme
        assert {c["theme"] for c in d["courses"] if c["course_id"] in course_ids} == {theme}
    assert sorted(c for v in d["service_themes"].values() for c in v) == sorted(c["course_id"] for c in d["courses"])
    assert Counter(p["provenance"]["service_theme"] for p in places()) == {t: 36 for t in THEMES}
    assert "demo_themes" not in d                          # 옛 주제 키(rain·rest·day·sea)는 쓰지 않는다
    # 옛 분류와 다른 곳이 있다는 것 자체가 이유다: 기본 20·기존 64 연계 일부
    assert any(p["provenance"]["sheet_theme"] != p["provenance"]["service_theme"] for p in places())


def test_origin_counts_and_legacy_marks():
    ps = places()
    assert Counter(p["provenance"]["origin"] for p in ps) == {"신규": 168, "기존 64 연계": 28, "기본 20": 20}
    assert {p["place_id"] for p in ps if p["provenance"]["origin"] == "신규"} == {"P%d" % i for i in range(301, 469)}


def test_video_pins_follow_the_sheet_rules():
    """시간 핀 103(시작 초 있음, 0은 영상 처음), 장소 영상 103·지역 대표 10(시각 미확인 = 시작 초 null)."""
    ps = places()
    assert Counter(p["provenance"]["video"]["link"] for p in ps) == {"시간 핀": 103, "장소 영상": 103, "지역 대표 영상": 10}
    for p in ps:
        v = p["provenance"]["video"]
        if v["link"] == "시간 핀":
            assert isinstance(v["start_s"], int) and v["start_s"] >= 0 and v["pin_time"], p["name"]
            assert v["url"].endswith("&t=%ds" % v["start_s"]), p["name"]
        else:
            assert v["start_s"] is None and v["pin_time"] is None, p["name"]
        assert v["whole_url"].startswith("https://www.youtube.com/watch?v="), p["name"]


def test_overlap_with_places64_is_the_same_places_with_new_region_numbers():
    """DB 번호가 같은 48곳은 이름·주소·좌표·업종·유형·영업시간이 places64와 같고, 코스 번호만 다시 매겨졌다. 64곳 중 16곳은 빠졌다."""
    mine = {p["place_id"]: p for p in places()}
    old = {p["place_id"]: p for p in places64()["places"]}
    shared = set(mine) & set(old)
    assert len(shared) == 48
    assert sorted(set(old) - set(mine)) == ["P201", "P202", "P203", "P204", "P205", "P206", "P207", "P208", "P209", "P210", "P211",
                                           "P212", "P241", "P242", "P243", "P244"]
    for pid in shared:
        a, b = mine[pid], old[pid]
        assert (a["name"], a["location"], a["category"], a["hours"]["value"], a["indoor"]["value"]) == \
               (b["name"], b["location"], b["category"], b["hours"]["value"], b["indoor"]["value"]), pid
        assert a["provenance"]["address"] == b["provenance"]["address"] and a["provenance"]["contenttypeid"] == b["provenance"]["contenttypeid"], pid
        assert a["provenance"]["region"] == b["provenance"]["region"] and a["provenance"]["role"] == b["provenance"]["role"], pid
        # 코스 번호는 C01~C16 → C01~C36으로 다시 매겨졌다. 같은 번호로 남은 곳은 강릉(C13)·부산(C14)·여수(C15)의 12곳뿐이다.
        assert (a["provenance"]["course_id"] == b["provenance"]["course_id"]) == (b["provenance"]["course_id"] in ("C13", "C14", "C15")), pid
    assert {p["provenance"]["origin"] for pid, p in mine.items() if pid in shared} == {"기본 20", "기존 64 연계"}


def test_overlap_with_demo16_is_four_gyeongju_places_with_other_ids():
    """demo16의 16곳과 이름이 겹치는 곳은 경주 4곳(ID 형식이 다르다). 좌표 차이는 60m 이하고 업종·영업시간은 같다."""
    d16 = json.loads((fixture.FIXTURE_DIR / "demo16.json").read_text(encoding="utf-8"))
    names16 = {p["name"]: p for p in d16["places"]}
    pairs = [(p, names16[p["name"]]) for p in places() if p["name"] in names16]
    assert sorted(a["place_id"] for a, _ in pairs) == ["P018", "P019", "P021", "P043"]
    assert {b["place_id"] for _, b in pairs} == {"tour-126207", "tour-129778", "tour-128526", "tour-2603509"}
    for a, b in pairs:
        la1, lo1, la2, lo2 = map(math.radians, (a["location"]["lat"], a["location"]["lng"], b["location"]["lat"], b["location"]["lng"]))
        h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
        assert 2 * 6_371_000 * math.asin(math.sqrt(h)) <= 60, a["name"]
        assert a["category"] == b["category"] and a["hours"]["value"] == b["hours"]["value"], a["name"]
    assert not {p["place_id"] for p in places()} & {p["place_id"] for p in d16["places"]}
    # 이름은 다르지만 같은 장소로 보이는 쌍(합치지 않고 보고만 한다): P409 경주 대릉원 일원 ↔ demo16 대릉원, 404m·같은 업종·같은 영업시간
    mine = next(p for p in places() if p["place_id"] == "P409")
    theirs = next(p for p in d16["places"] if p["name"] == "대릉원")
    assert mine["category"] == theirs["category"] and mine["hours"]["value"] == theirs["hours"]["value"]
    assert abs(mine["location"]["lat"] - theirs["location"]["lat"]) < 0.005 and abs(mine["location"]["lng"] - theirs["location"]["lng"]) < 0.005


def test_same_address_pairs_are_different_places():
    """주소가 같은 쌍 6개는 같은 부지의 다른 시설(이름·업종이 다르다). 합치지 않고 보고만 한다."""
    by = {}
    for p in places():
        by.setdefault(p["provenance"]["address"], []).append(p["place_id"])
    same = sorted(sorted(v) for v in by.values() if len(v) > 1)
    assert same == [["P372", "P373"], ["P392", "P396"], ["P404", "P405"], ["P439", "P440"], ["P451", "P452"], ["P457", "P458"]]


def test_legs_are_estimates_from_straight_lines():
    d = data()
    assert d["legs_source"] == "estimate"
    locs = {k: (v["lat"], v["lng"]) for k, v in d["points"].items()}
    locs.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in d["places"]})
    # 지역 안(지역 점 + 6곳) 7×6=42개 × 36 + 집 ↔ (지역 점 36 + 장소 216) 양방향 504
    assert len(d["legs"]) == 36 * 42 + 252 * 2
    for key, leg in d["legs"].items():
        a, b = (locs[k] for k in key.split(">"))
        lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
        h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
        m = round(2 * 6_371_000 * math.asin(math.sqrt(h)) * 1.3)
        near = min(m, 30_000)  # 도로 거리 앞 30km는 40km/h, 넘는 부분은 80km/h(주인 결정 2026-12-21)
        assert leg == {"s": round(near / (40.0 / 3.6) + (m - near) / (80.0 / 3.6)), "m": m}, key
    # 지역 사이 구간은 없다(없는 구간은 엔진이 녹화되지 않은 구간으로 본다)
    ps = {p["place_id"]: p["provenance"]["course_id"] for p in d["places"]}
    assert all(ps[a] == ps[b] for a, b in (k.split(">") for k in d["legs"] if k.split(">")[0] in ps and k.split(">")[1] in ps))


def test_engine_browses_each_region_from_its_point(monkeypatch):
    """지역 점에서 둘러보기 추천이 돈다. 주변 지역이 없는 곳(부산·태안·목포·전주·안동)은 그 지역 6곳이 그대로 나온다.
    수도권·남해안처럼 반경 50km 안에 다른 지역이 있으면 지역 밖 장소가 섞인다(docs/iaynu/places-216.md 6절)."""
    fx = FixtureProviders(PLACES216)
    snap = EngineSnapshot(trip_id="t", conditions_version=1, now=datetime(2026, 12, 19, 10, 0, tzinfo=KST), conditions=[])
    for course in data()["courses"]:
        found, _, _ = TravelEngine(fx).recommend_for(snap, fx.points[course["course_id"]], fx.points["home"], [], TasteProfile())
        own = {course["saved"], *course["nearby"]}
        ids = {c.place_id for c in found}
        assert ids & own, course["region"]                     # 어느 지역이든 그 지역 장소가 한 곳 이상 나온다
        if course["region"] in ("부산", "태안", "목포", "전주", "안동"):
            assert ids == own, course["region"]


def test_server_flow_drafts_a_course_in_gyeongju(monkeypatch):
    """시연 서버를 이 파일로 켜면 목적지 '경주'(귀가 18:00)에서 후보가 나오고 2곳 코스 초안이 만들어진다(출발은 태화강역).
    구간 추정 대체를 끄면(TRAVEL_LEGS_FALLBACK=off) 예전처럼 지역 사이 코스를 거절한다. 켠 흐름은 test_legs_fallback.py."""
    monkeypatch.setenv("TRAVEL_LEGS_FALLBACK", "off")
    monkeypatch.setattr(region_first, "regions", lambda: None)  # 다른 지역 후보가 목록에 들게 지역 우선(3단계)은 끈다
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("p216"), "base_version": demo.ledger()["version"], "query": "경주",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
        gyeongju = {p["place_id"] for p in places() if p["provenance"]["region"] == "경주"}
        # 경주 곳 두 개를 고른 곳으로 넣는다(include_place_ids). 속도 나눔(앞 30km 40km/h·그 뒤 80km/h) 뒤로는 다른 지역 곳도
        # 18:00 안에 돌아와 목록 상한(5)을 나눠 가지므로, 경주 곳이 목록에 두 개 든다고 가정하지 않는다
        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"],
                           include_place_ids=sorted(gyeongju)[:2])
        picks = [c["id"] for c in listed["candidates"] if c["place_id"] in gyeongju][:2]
        assert len(picks) == 2, listed["candidates"]
        proposal = demo.draft(picks, listed["list_version"])
        assert proposal["status"] == "open" and len(proposal["proposed"]["stops"]) == 2
        # 지역 사이 구간은 파일에 없다: 추정 대체를 끄면 경주 장소와 다른 지역 장소를 한 일정에 담을 때 서버가 거절한다(503)
        other = next(c["id"] for c in listed["candidates"] if c["place_id"] not in gyeongju)
        mixed = http.post("/v1/itineraries", json={"request_id": new_id("p216"), "trip_id": demo.trip_id,
                                                   "candidate_ids": [picks[0], other], "list_version": listed["list_version"]})
        assert mixed.status_code == 503


def test_places216_is_not_read_by_default():
    """시연 서버는 places216.json을 기본으로 읽지 않는다. 환경 변수로 고를 때만 쓴다(TRAVEL_FIXTURE, 또는 216곳 시연 모드
    TRAVEL_DEMO_SCENARIO=places216: app/scenario.py의 프로필. 프로필은 변수를 줄 때만 채우고 기본 프로필은 없다)."""
    from app import scenario

    assert fixture.DEFAULT_FIXTURE != PLACES216
    assert scenario.name({}) is None and scenario.apply({}) is None
    app_dir = Path(__file__).resolve().parents[1] / "app"
    assert not any("places216" in f.read_text(encoding="utf-8") for f in app_dir.glob("*.py") if f.name != "scenario.py")


# ---- 사진 ---------------------------------------------------------------------------------------
# 주인 결정(2026-12-20): 재사용 조건 미확인 사진도 시연용으로 올린다. credits.json 줄은 사실 그대로(확인된 것처럼 쓰지 않음)이고
# set 이름은 places216-unverified로 구분한다. 이 PR의 사진은 한 커밋에 모아 두어 나중에 되돌릴 수 있다.

def credits():
    return json.loads((PLACES_DIR / "credits.json").read_text(encoding="utf-8"))["photos"]


def photo_files():
    return {p.name for p in PLACES_DIR.iterdir() if re.fullmatch(r"P\d{3}\.jpg", p.name)}


def uploaded_unverified():
    return {p["place_id"] for p in places() if p["provenance"]["photo"].get("unverified")}


def test_every_place_has_a_photo():
    """216곳 전부 사진이 있다: #136이 올린 CC 15장 + 권리 확인 전 201장."""
    ps = places()
    used = {p["place_id"] for p in ps if p["provenance"]["photo_file"]}
    assert len(used) == 216
    assert REUSED_PHOTOS <= used and uploaded_unverified() == used - REUSED_PHOTOS and len(uploaded_unverified()) == 201
    rows = credits()
    old64 = {p["place_id"]: p for p in places64()["places"]}
    for p in ps:
        photo, pid = p["provenance"]["photo"], p["place_id"]
        assert p["provenance"]["photo_file"] == pid + ".jpg" == photo["file"], pid
        assert pid + ".jpg" in photo_files(), pid
        if pid in REUSED_PHOTOS:
            # #136이 올린 같은 줄(set places64)이 있고 출처 값이 같다. 다시 올리거나 줄을 더하지 않았다.
            assert photo["status"].startswith("올림") and photo["reason"] is None
            assert rows[pid]["set"] == "places64" and rows[pid]["file"] == pid + ".jpg", pid
            for k in ("author", "license", "source_url"):
                assert rows[pid][k] == photo[k] == old64[pid]["provenance"]["photo"][k], (pid, k)
            assert CC_RE.match(photo["license"]), pid
        else:
            assert photo["status"] == "올림(권리 확인 전, 시연용)" and photo["unverified"] is True and photo["reason"], pid


def test_unverified_credits_rows_state_the_sheet_values_as_they_are():
    """권리 확인 전 줄은 CSV 값 그대로다. 라이선스가 있는 것처럼 쓰지 않는다(P156만 CSV가 CC로 적었고 그대로 적되 확인 전으로 둔다)."""
    rows = {k: v for k, v in credits().items() if v.get("set") == UNVERIFIED_SET}
    assert set(rows) == uploaded_unverified() and len(rows) == 201
    ps = {p["place_id"]: p for p in places()}
    for pid, row in rows.items():
        photo = ps[pid]["provenance"]["photo"]
        assert row["file"] == pid + ".jpg" and row["name"] == ps[pid]["name"] and row["db_no"] == pid
        assert (row["author"], row["license"]) == (photo["author"], photo["license"]) and row["author"], pid
        assert row["license"] in UNVERIFIED_LICENSES, pid
        assert row["source_url"] == (photo["source_url"] or ""), pid
        assert row["verified"] is False and row["usage_terms"] and row["retrieved"], pid
        assert row["note"].startswith(NOTE_BASE), pid
        assert "공개 서비스 전 사진별 이용 조건과 권리자 확인 필요" not in row["note"], pid
        assert row["modified"], pid
        if row["license"] != "CC BY 2.0 kr":
            assert not CC_RE.match(row["license"]), pid
    # 재사용 조건 미확인 168장(P301~P468, 신규 168곳)은 이용 조건 칸이 CSV 문장 그대로다
    open_tour = {k for k, v in rows.items() if v["license"] == "재사용 조건 미확인"}
    assert open_tour == {"P%d" % i for i in range(301, 469)}
    assert {rows[k]["usage_terms"] for k in open_tour} == {"공개 서비스 적용 전 사진별 이용 조건과 권리자 확인"}
    assert Counter(v["license"] for v in rows.values()) == {"재사용 조건 미확인": 168, "유튜브 썸네일 · 별도 허락 미확인": 21, "미확인": 11, "CC BY 2.0 kr": 1}
    assert "병합 전에 뺀" in rows["P156"]["note"]
    sets = Counter(v.get("set", "tour") for v in credits().values())
    assert sets == {"tour": 16, "places64": 21, UNVERIFIED_SET: 201}


def test_rows_with_people_are_exactly_the_decided_list():
    """얼굴이 식별되는 사진: people 칸이 있는 줄의 번호가 정해 둔 목록과 같아야 한다. consent는 false이고 인물과 무관하다는 문구가 있다."""
    rows = credits()
    assert {k for k, v in rows.items() if "people" in v} == set(FACE_PHOTOS)
    ps = {p["place_id"]: p for p in places()}
    assert {pid for pid, p in ps.items() if "people" in p["provenance"]["photo"]} == set(FACE_PHOTOS)
    for pid, who in FACE_PHOTOS.items():
        row = rows[pid]
        assert row["people"] == who + " 얼굴 식별 가능" == ps[pid]["provenance"]["photo"]["people"], pid
        assert row["consent"] is False and row["set"] == UNVERIFIED_SET and row["verified"] is False, pid
        assert "얼굴이 보임(방송 출연자 등), 권리 확인 전 시연용" in row["note"], pid
        assert "사진 속 인물은 이 프로젝트와 무관하며 출연·추천·제휴를 뜻하지 않는다" in row["note"], pid
    # 얼굴 사진은 모두 유튜브 썸네일이다. 흐린 사진에는 people이 없다.
    assert all(rows[pid]["license"].startswith("유튜브 썸네일") for pid in FACE_PHOTOS)
    assert not (BLURRED_PHOTOS & set(FACE_PHOTOS))


def test_blurred_photo_is_credited_as_modified_and_really_blurred():
    rows = credits()
    for pid in BLURRED_PHOTOS:
        assert "간판 전화번호를 흐리게 처리" in rows[pid]["modified"] and rows[pid]["blurred"] == "간판 전화번호", pid
        assert "번호가 읽히지 않는 것을 확인" in rows[pid]["note"], pid
    assert {k for k, v in rows.items() if "blurred" in v} == BLURRED_PHOTOS
    try:
        from PIL import Image
    except ImportError:          # Pillow는 저장소 의존성이 아니다. 없으면 credits 줄만 본다.
        return
    # P465: 전화번호가 있던 영역(가로 11~29%·세로 37~42%)은 거의 평평하다(원본은 글자라 변화가 크다. 흐리기 전 평균 변화 약 22, 지금 약 1.5).
    im = Image.open(PLACES_DIR / "P465.jpg").convert("L")
    w, h = im.size
    box = im.crop((int(0.12 * w), int(0.37 * h), int(0.29 * w), int(0.42 * h)))
    px, bw = list(box.getdata()), box.width
    rough = sum(abs(px[i] - px[i + 1]) for i in range(len(px) - 1) if (i + 1) % bw) / len(px)
    assert rough < 5, rough


def test_photo_reasons_keep_the_sheet_values():
    """올린 201장(보류 8장 포함)의 이유 칸이 시트 값을 그대로 가진다: 재사용 조건 미확인 168·유튜브 썸네일 21·출처 불명 11·사진 제외(P156) 1."""
    reasons = Counter(re.sub(r"[(;].*", "", p["provenance"]["photo"]["reason"]).strip() for p in places() if p["provenance"]["photo"]["reason"])
    assert reasons == {"재사용 조건 미확인": 168, "유튜브 썸네일, 별도 허락 미확인": 21, "출처 불명": 11, "사진 제외": 1}
    assert {p["place_id"] for p in places() if p["provenance"]["photo"]["license"] == "재사용 조건 미확인"} == {"P%d" % i for i in range(301, 469)}
    assert next(p for p in places() if p["place_id"] == "P156")["provenance"]["photo"]["license"] == "CC BY 2.0 kr"


def test_photo_files_stay_small_jpegs_without_metadata():
    """사진 폴더의 P<번호>.jpg 전부(64곳 몫 포함)가 화면용 JPEG이고 메타데이터가 없다. 시연 16곳 줄·사진은 그대로다."""
    files = sorted(PLACES_DIR / n for n in photo_files())
    used = {p["place_id"] for p in places() if p["provenance"]["photo_file"]}
    p64_only = {p["place_id"] for p in places64()["places"] if p["provenance"]["photo_file"]} - {p["place_id"] for p in places()}
    assert {f.stem for f in files} == used | p64_only and len(files) == 222
    for f in files:
        raw = f.read_bytes()
        assert len(raw) <= 150 * 1024 + 1024, f.name
        assert raw[:2] == b"\xff\xd8", f.name
        markers = _jpeg_header_markers(raw)
        assert "APP1" not in markers and "APP2" not in markers, f.name
        assert max(_jpeg_size(raw)) <= 1000, f.name
    old = {k: v for k, v in credits().items() if k.startswith("tour-")}
    assert len(old) == 16 and all("set" not in v for v in old.values())
    assert len(list(PLACES_DIR.glob("tour-*.jpg"))) == 16


def test_readme_and_credits_say_the_unverified_photos_are_demo_only_and_the_repo_is_public():
    text = (PLACES_DIR / "README.md").read_text(encoding="utf-8")
    note = json.loads((PLACES_DIR / "credits.json").read_text(encoding="utf-8"))["note"]
    for t in (text, note):
        assert "places216-unverified" in t and "공개(PUBLIC)" in t
        assert "권리 확인 전 시연용" in t and "주인 결정 2026-12-20" in t
        assert "재사용을 허락하지 않" in t and "Issue" in t and "시연(12/22) 뒤 확인·정리" in t
    assert "이력에는 남는다" in text and "이력 다시 쓰기" in text
    # 얼굴 사진 목록과 주의 문구
    for pid in FACE_PHOTOS:
        assert pid in text, pid
    assert "사진 속 인물은 이 프로젝트와 무관하며 출연·추천·제휴를 뜻하지 않는다" in text
    assert "발표 영상·슬라이드·캡처 같은 다른 공개물에는 이 7장을 쓰지 않는다" in text
    assert "저작권(채널·방송사)과 초상권(사진 속 본인)은 따로" in text
    assert "간판 전화번호를 흐리게 처리" in text
    # 확인 안 된 법적 결론을 쓰지 않는다
    for bad in ("공정 이용", "비영리라 괜찮", "책임 없"):
        assert bad not in text and bad not in note


def test_marked_photos_are_noted_for_the_cleanup_after_the_demo():
    """블로그 이름·출처 표시·읽히는 전화번호가 있는 사진은 줄에 표시되고, README의 시연 뒤 확인 우선 목록과 같다."""
    rows = credits()
    assert {k for k, v in rows.items() if v.get("mark") == "블로그"} == BLOG_MARKED
    assert {k for k, v in rows.items() if v.get("mark") not in (None, "블로그")} == OTHER_MARKED
    assert {k for k, v in rows.items() if "phone_visible" in v} == PHONE_VISIBLE
    for pid in BLOG_MARKED:
        assert "사진에 블로그 이름 표시 있음, 시연 뒤 확인 시 우선" in rows[pid]["note"], pid
    for pid in OTHER_MARKED:
        assert "사진에 출처 표시 있음(" in rows[pid]["note"] and "시연 뒤 확인 시 우선" in rows[pid]["note"], pid
    for pid in PHONE_VISIBLE:
        assert "읽힘(흐리지 않음), 시연 뒤 확인 시 우선" in rows[pid]["note"], pid
    assert "사진에 트럭 옆면 광고에 적힌 휴대전화 번호가 읽힘" in rows["P342"]["note"]
    assert "사진에 가게 간판 두 곳의 휴대전화 번호가 읽힘" in rows["P449"]["note"]
    # P342는 주인 결정으로 흐리지 않았다(흐린 사진은 P465뿐). 시험이 이를 고정한다.
    assert {k for k, v in rows.items() if "blurred" in v} == BLURRED_PHOTOS == {"P465"}
    by_id = {p["place_id"]: p["provenance"]["photo"] for p in places()}
    assert {k for k, v in by_id.items() if v.get("mark") == "블로그"} == BLOG_MARKED
    assert {k for k, v in by_id.items() if "phone_visible" in v} == PHONE_VISIBLE
    text = (PLACES_DIR / "README.md").read_text(encoding="utf-8")
    for pid in sorted(BLOG_MARKED | OTHER_MARKED | PHONE_VISIBLE | {"P131"}):
        assert pid in text, pid
    assert "P342(트럭 옆면 광고에 적힌 휴대전화 번호" in text and "번호 있어도 그냥 진행해" in text
    assert "P449(가게 간판 두 곳의 휴대전화 번호" in text and "주인이 P449를 직접 보고 정한 것은 아니다" in text
    assert "영업용인지 개인 번호인지는 사진으로 가릴 수 없다" in text and "같은 종류인 P465는 먼저 흐려 두었다" in text
    # 번호 표현을 하나로 통일했다(옛 표현이 남아 있지 않다)
    docs = (Path(__file__).resolve().parents[2] / "docs" / "iaynu" / "places-216.md").read_text(encoding="utf-8")
    notes = " ".join(v.get("note", "") for v in credits().values())
    for old in ("영업용 전화번호", "작은 전화번호", "개인으로 보이는", "개인 번호로 보이는", "개인 휴대전화 번호"):
        assert old not in text and old not in docs and old not in notes, old
    assert "요청이 오면 먼저 뺄 사진" in text and "P131" in text
