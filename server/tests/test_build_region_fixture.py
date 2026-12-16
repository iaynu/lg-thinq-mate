"""지역 파일 변환기(scripts/build_region_fixture.py)와 만들어 둔 경주 파일(gyeongju.json) 테스트.

가짜 자료로 변환기를 돌려 지역 코드만 바꿔도 같은 방식으로 파일이 나오는지 보고, 커밋된 경주 파일이 로더를 통과하고
TRAVEL_FIXTURE=gyeongju.json으로 서버 코어(추천 1회, 코스 초안 1회)가 도는지 확인한다. 실제 national_places.json은 읽지 않는다.
"""

import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app import main
from scripts import build_region_fixture as brf
from test_mvp_demo import Demo, new_id
from travel.providers import FixtureError, FixtureProviders, check_fixture, fixture

GYEONGJU = "gyeongju.json"
SCENARIO = {"tour-126207": "경주 첨성대", "tour-2658227": "경주 황리단길", "tour-1492402": "경주 대릉원 일원",
            "tour-126214": "천마총(대릉원)"}


def committed():
    return json.loads((fixture.FIXTURE_DIR / GYEONGJU).read_text(encoding="utf-8"))


# ---- 가짜 자료로 변환기 ---------------------------------------------------------------

def item(cid, title, t, regn="11", signgu="110", addr="서울특별시 종로구", lat="37.5700", lng="126.9800",
         cls="", copyright_="Type1"):
    return {"contentid": str(cid), "contenttypeid": str(t), "title": title, "addr1": addr,
            "lDongRegnCd": regn, "lDongSignguCd": signgu, "mapx": lng, "mapy": lat, "lclsSystm3": cls,
            "cpyrhtDivCd": copyright_, "firstimage": "", "cat1": "", "cat2": "", "cat3": "", "tel": "",
            "createdtime": "", "modifiedtime": "", "lclsSystm1": "", "lclsSystm2": ""}


def fake_national():
    """지역 코드 11(가상 '마을'), 좌표가 있는 장소와 빠진 장소, 제외 유형, 다른 지역을 섞었다."""
    items = [
        item(1, "가짜 첨성", 12, lat="37.5701", lng="126.9801", cls="HS011200"),   # 시나리오(관광지)
        item(2, "가짜 바다", 12, lat="37.5800", lng="126.9900", cls="NA020900"),   # 해변
        item(3, "가짜 숲길", 12, lat="37.5750", lng="126.9850", cls="VE040100"),   # 산책
        item(4, "가짜 공원", 12, lat="37.5690", lng="126.9700", cls="VE030400"),   # 공원
        item(5, "가짜 전시관", 14, lat="37.5710", lng="126.9810", cls="VE070100"),  # 전시
        item(6, "가짜 도서관", 14, lat="37.5720", lng="126.9820", cls="VE090300"),  # 문화시설
        item(7, "가짜 카페", 39, lat="37.5730", lng="126.9830", cls="FD050100"),   # 카페
        item(8, "가짜 빵집", 39, lat="37.5740", lng="126.9840", cls="FD030100"),   # 빵집
        item(9, "가짜 시장", 38, lat="37.5760", lng="126.9860", cls="SH060200"),   # 시장
        item(10, "가짜 레포츠", 28, lat="37.5770", lng="126.9870", cls="LS010400"),  # 레포츠(코스 제외)
        item(11, "가짜 숙소", 32, lat="37.5780", lng="126.9880", cls="AC030200"),   # 제외
        item(12, "가짜 코스", 25, lat="37.5785", lng="126.9885", cls="HS010100"),   # 제외
        item(13, "가짜 축제", 15, lat="37.5786", lng="126.9886", cls="EV010500"),   # 제외
        item(14, "좌표 없는 곳", 12, lat="", lng="", cls="NA020900"),              # 좌표 없음
        item(15, "다른 지역 바다", 12, regn="47", signgu="130", addr="경상북도 경주시", lat="35.8", lng="129.2",
             cls="NA020900"),
    ]
    return {"source": "테스트 자료", "downloaded_at": "2026-12-15T15:47:25+09:00", "items": items}


def run_build(tmp_path, data, extra=()):
    src = tmp_path / "input.json"          # 저장소 밖의 임시 폴더
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    fixtures = tmp_path / "fixtures"
    argv = ["--input", str(src), "--region", "11", "110", "--prefix", "서울특별시 종로구",
            "--home", "37.5500,126.9500", "--dest-name", "가짜마을", "--dest-key", "town",
            "--scenario", "1", "--saved", "2", "--quota", "12=4,14=2,28=1,38=1,39=2",
            "--fixtures-dir", str(fixtures), "--out", "town.json", *extra]
    assert brf.main(argv) == 0
    return fixtures / "town.json"


def test_fake_region_is_built_with_the_same_rules(tmp_path, monkeypatch):
    out = run_build(tmp_path, fake_national())
    data = json.loads(out.read_text(encoding="utf-8"))
    ids = [p["place_id"] for p in data["places"]]
    assert "tour-1" in ids                          # 시나리오 장소는 quota와 상관없이 들어간다
    assert "tour-11" not in ids and "tour-12" not in ids and "tour-13" not in ids   # 숙박·여행코스·축제 제외
    assert "tour-14" not in ids                     # 좌표 없음
    assert "tour-15" not in ids                     # 다른 지역 코드·주소
    cats = {p["place_id"]: p["category"] for p in data["places"]}
    assert cats["tour-2"] == "해변" and cats["tour-3"] == "산책" and cats["tour-4"] == "공원"
    assert cats["tour-5"] == "전시" and cats["tour-6"] == "문화시설"
    assert cats["tour-7"] == "카페" and cats["tour-8"] == "빵집" and cats["tour-9"] == "시장"
    assert cats["tour-10"] == "레포츠"               # 받는 업종이 없어 코스에 들지 않는다
    assert data["legs_source"] == "estimate"
    assert data["saved"] == ["tour-2"]
    assert data["destinations"] == {"가짜마을": "town"}
    monkeypatch.setattr(fixture, "FIXTURE_DIR", out.parent)
    check_fixture_named("town.json")


def check_fixture_named(name):
    FixtureProviders(name)  # 로더가 읽고 검증한다(실패하면 FixtureError)


def test_missing_scenario_place_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="시나리오 장소 99 를 찾을 수 없습니다"):
        run_build(tmp_path, fake_national(), extra=("--scenario", "99"))


def test_repository_input_is_refused(tmp_path):
    inside = brf.REPO_ROOT / "docs" / "nope-input.json"   # 파일이 없어도 위치 검사가 먼저 걸린다
    with pytest.raises(SystemExit, match="저장소 안의 파일"):
        brf.main(["--input", str(inside), "--region", "11", "110", "--dest-name", "x", "--dest-key", "x",
                  "--home", "1,1", "--out", "x.json", "--fixtures-dir", str(tmp_path)])


@pytest.mark.parametrize("name", ["../x.json", "sub/x.json", ".x.json", "x.txt"])
def test_output_name_is_a_plain_json_name(tmp_path, name):
    src = tmp_path / "input.json"
    src.write_text(json.dumps(fake_national(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit, match="파일 이름만"):
        brf.main(["--input", str(src), "--region", "11", "110", "--dest-name", "x", "--dest-key", "x",
                  "--home", "1,1", "--scenario", "1", "--out", name, "--fixtures-dir", str(tmp_path)])


def test_the_converter_reads_utf8_and_writes_only_the_given_folder(tmp_path):
    out = run_build(tmp_path, fake_national())
    assert out.parent == tmp_path / "fixtures"
    assert "가짜 첨성" in out.read_text(encoding="utf-8")


def test_a_different_region_code_gives_a_different_file(tmp_path):
    """지역 코드만 바꾸면 같은 방식으로 파일이 나온다: 경상북도 경주시(47·130) 자료로 같은 규칙을 돌린다."""
    data = fake_national()
    data["items"] = [i for i in data["items"] if i["lDongRegnCd"] == "47"] + [
        item(21, "가짜 경주 바다", 12, regn="47", signgu="130", addr="경상북도 경주시", lat="35.8", lng="129.3",
             cls="NA020900"),
        item(22, "가짜 경주 카페", 39, regn="47", signgu="130", addr="경상북도 경주시", lat="35.81", lng="129.31",
             cls="FD050100")]
    src = tmp_path / "input.json"
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    fixtures = tmp_path / "fixtures"
    assert brf.main(["--input", str(src), "--region", "47", "130", "--prefix", "경상북도 경주시",
                     "--home", "35.5,129.3", "--dest-name", "경주", "--dest-key", "gyeongju",
                     "--scenario", "21", "--quota", "12=1,39=1", "--fixtures-dir", str(fixtures),
                     "--out", "gyeongju-test.json"]) == 0
    made = json.loads((fixtures / "gyeongju-test.json").read_text(encoding="utf-8"))
    assert {p["place_id"] for p in made["places"]} == {"tour-21", "tour-22"}
    assert made["destinations"] == {"경주": "gyeongju"}


# ---- 커밋된 경주 파일 ------------------------------------------------------------------

def test_the_committed_gyeongju_file_passes_the_loader(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", GYEONGJU)
    check_fixture()
    fx = FixtureProviders(GYEONGJU)
    assert fx.destinations == {"경주": "gyeongju"}
    assert len(fx.places) == 80


def test_scenario_places_are_in_the_committed_file():
    ids = {p["place_id"]: p["name"] for p in committed()["places"]}
    for place_id, name in SCENARIO.items():
        assert place_id in ids, place_id
        assert name in ids[place_id] or ids[place_id] in name


def test_committed_file_keeps_the_agreed_mix():
    data = committed()
    by_type = Counter(p["provenance"]["contenttypeid"] for p in data["places"])
    assert dict(by_type) == {"12": 30, "14": 10, "28": 8, "38": 8, "39": 24}
    assert not {p["provenance"]["contenttypeid"] for p in data["places"]} & {"32", "25", "15"}


def test_no_hours_parking_crowd_or_indoor_are_invented():
    for p in committed()["places"]:
        assert not {"hours", "indoor", "parking", "crowd"} & set(p), p["place_id"]
        assert p["source_kind"] == "search"
        assert p["provenance"]["provider"] == "한국관광공사 TourAPI"


def test_every_category_in_the_file_has_a_dwell_default():
    """주인 결정(2026-12-16)으로 관광지·문화시설·레포츠·쇼핑에도 체류 기본값이 생겼다. 파일의 모든 업종이 코스에 들 수 있다."""
    data = committed()
    from travel.engine.policy import DEFAULT_POLICY
    assert {p["category"] for p in data["places"]} <= brf.DWELL_CATEGORIES
    for p in data["places"]:
        assert DEFAULT_POLICY.dwell_for(p["category"]) is not None, p["category"]
    for name, lo, hi in (("관광지", 60, 90), ("문화시설", 40, 60), ("레포츠", 60, 120), ("쇼핑", 30, 60)):
        got = DEFAULT_POLICY.dwell_for(name)
        assert (got.min, got.max) == (lo, hi), name


def test_legs_are_marked_as_estimates_and_cover_every_pair():
    data = committed()
    assert data["legs_source"] == "estimate"
    nodes = ["home", "gyeongju"] + [p["place_id"] for p in data["places"]]
    assert len(data["legs"]) == len(nodes) * (len(nodes) - 1)
    for key, leg in data["legs"].items():
        assert leg["s"] >= 0 and leg["m"] >= 0, key


def test_points_are_real_coordinates_not_made_up():
    data = committed()
    ids = {p["place_id"]: p["location"] for p in data["places"]}
    assert data["points"]["gyeongju"]["lat"] == pytest.approx(
        sum(ids[k]["lat"] for k in SCENARIO) / len(SCENARIO))


# ---- 서버 코어: 경주 파일로 추천 1회, 코스 초안 1회 ---------------------------------------

def test_gyeongju_recommends_and_drafts_a_course(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", GYEONGJU)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("gj"), "base_version": demo.ledger()["version"], "query": "경주",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"

        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"])
        candidates = listed["candidates"]
        assert candidates, "추천 후보가 하나도 없다"
        category = {p["place_id"]: p["category"] for p in committed()["places"]}
        picks = [c["id"] for c in candidates if category[c["place_id"]] in brf.DWELL_CATEGORIES][:2]
        proposal = demo.draft(picks, listed["list_version"])
        assert proposal["status"] == "open"
        assert len(proposal["proposed"]["stops"]) == 2


@pytest.mark.parametrize("category", ["관광지", "문화시설", "레포츠", "쇼핑"])
def test_each_new_dwell_category_drafts_a_course_without_dwell_missing(monkeypatch, tmp_path, category):
    """경주 파일에서 이 업종 장소만 남긴 파일로 추천 → 코스 초안. 이 업종 장소가 후보로 나오므로 DWELL_MISSING(422)이 나면 안 된다."""
    data = committed()
    mine = [p for p in data["places"] if p["category"] == category]
    assert len(mine) >= 2, category
    ids = {p["place_id"] for p in mine}
    data["places"] = mine
    data["saved"] = [i for i in data.get("saved", []) if i in ids]
    (tmp_path / "only.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(fixture, "FIXTURE_DIR", tmp_path)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", "only.json")
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("gj"), "base_version": demo.ledger()["version"], "query": "경주",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"])
        picks = [c["id"] for c in listed["candidates"] if c["place_id"] in ids][:2]
        assert picks, "%s 후보가 없다" % category
        proposal = demo.draft(picks, listed["list_version"])   # DWELL_MISSING이면 422로 여기서 실패한다
        assert proposal["status"] == "open"
        assert len(proposal["proposed"]["stops"]) == len(picks)
