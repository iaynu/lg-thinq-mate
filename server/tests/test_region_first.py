"""places216 실사용 3단계: 지역 우선 추천, 먼 곳 안내(계약 1.6.6 Candidate.notice), 다음 날 귀가 문장(travel/region_first.py).

지역 파일 최상위 "region_first": true(places216.json에만)일 때만 새 동작이다. demo16·demo16-spec·places64는 예전과 같다.
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import new_id
from travel import region_first
from travel.providers import fixture

PLACES216 = "places216.json"
KST = timezone(timedelta(hours=9))
NOTICE = "이동이 길어 귀가가 늦어질 수 있어요."


def raw(name=PLACES216):
    return json.loads((fixture.FIXTURE_DIR / name).read_text(encoding="utf-8"))


REGION = {p["place_id"]: p["provenance"]["region"] for p in raw()["places"]}


def course(region):
    return next(c for c in raw()["courses"] if c["region"] == region)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)


# --- 켜는 곳 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["demo16.json", "demo16-spec.json", "places64.json", "yangpyeong.json", "gyeongju.json"])
def test_other_files_keep_everything_off(name, monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", name)
    assert "region_first" not in raw(name) and not region_first.enabled()
    point = SimpleNamespace(lat=35.8, lng=129.2)
    assert region_first.chosen(point, point) is None
    assert region_first.area_for("both", point) == "both"
    assert region_first.notice("P001", [SimpleNamespace(key="return_by", state="violated")], None) is None
    text = "예상 귀가 01:10, 귀가 조건 18:00, 여유 10분"
    assert region_first.dated(text, datetime(2026, 12, 19, 10, tzinfo=KST), datetime(2026, 12, 20, 1, 10, tzinfo=KST)) == text


def test_places216_turns_it_on(on):
    assert raw()["region_first"] is True and region_first.enabled()


def test_bad_flag_fails_to_load():
    with pytest.raises(fixture.FixtureError):
        region_first.parse("x.json", {"region_first": "yes"})


# --- 지역 고르기·정렬 ----------------------------------------------------------------------------


def test_chosen_region_is_destination_first_then_start(on):
    pts = raw()["points"]
    yy, cc = (SimpleNamespace(**pts[course(r)["course_id"]]) for r in ("양양", "춘천"))
    home = SimpleNamespace(**pts["home"])
    assert region_first.chosen(yy, cc) == course("양양")["course_id"]
    assert region_first.chosen(None, cc) == course("춘천")["course_id"]
    assert region_first.chosen(None, home) is None and region_first.chosen(home, home) is None
    assert region_first.area_for("both", yy) == "near_destination"
    assert region_first.area_for("on_route", yy) == "on_route" and region_first.area_for("both", home) == "both"


def test_saved_and_order_follow_the_region(on):
    yy = course("양양")["course_id"]
    saved = [SimpleNamespace(place_id=c["saved"]) for c in raw()["courses"]]
    assert [p.place_id for p in region_first.saved_in(saved, yy)] == [course("양양")["saved"]]
    assert region_first.saved_in(saved, None) == saved

    class C(SimpleNamespace):
        def model_copy(self, update):
            return C(**{**vars(self), **update})

    other, mine = course("경주")["saved"], course("양양")["saved"]
    ordered = region_first.region_first([C(place_id=other, rank=1), C(place_id=mine, rank=2)], yy)
    assert [(c.place_id, c.rank) for c in ordered] == [(mine, 1), (other, 2)]


def test_dated_marks_next_day_and_later(on):
    basis = datetime(2026, 12, 19, 10, tzinfo=KST)
    text = "예상 귀가 06:21, 귀가 조건 18:00, 여유 10분"
    assert region_first.dated(text, basis, datetime(2026, 12, 20, 6, 21, tzinfo=KST)) == \
        "예상 귀가 다음 날 06:21, 귀가 조건 18:00, 여유 10분"
    assert region_first.dated(text, basis, datetime(2026, 12, 21, 6, 21, tzinfo=KST)).startswith("예상 귀가 2일 뒤 06:21")
    assert region_first.dated(text, basis, datetime(2026, 12, 19, 17, 0, tzinfo=KST)) == text      # 같은 날은 그대로
    # 후보 판정: 귀가 조건 18:00 − 여유 −741분 = 다음 날 06:21
    assert region_first.dated(text, basis, slack_min=-741).startswith("예상 귀가 다음 날 06:21")
    assert region_first.dated(text, basis, slack_min=30) == text
    assert region_first.dated("판정 문장 없음", basis, slack_min=-900) == "판정 문장 없음"


# --- 서버 흐름 ---------------------------------------------------------------------------------


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def listing(http, destination=None, start=None, area=None):
    body = {"session_id": new_id("rf-s"), "request_id": new_id("rf-r")}
    if start:
        body["start"] = start
    trip_id = http.post("/v1/trips", json=body).json()["id"]
    url = "/v1/trips/%s/" % trip_id
    if destination:
        version = http.get(url + "conditions").json()["version"]
        said = http.post(url + "destination", json={
            "request_id": new_id("rf"), "base_version": version, "query": destination,
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
    version = http.get(url + "conditions").json()["version"]
    listed = http.post(url + "recommend", json={"request_id": new_id("rf"), "base_version": version}).json()
    return trip_id, listed


def return_text(candidate):
    return next(c["evidence"] for c in candidate["checks"] if c["key"] == "return_by")


def test_destination_region_fills_the_list_with_that_region(server):
    """양양을 목적지로 주면(출발은 태화강역) 후보 5곳이 모두 양양이다(예전에는 다른 지역 찜 5곳). 멀어서 안내가 붙고,
    귀가 조건(18:00)을 넘긴다. 속도 나눔(앞 30km 40km/h·그 뒤 80km/h, 12/21) 뒤로 한 곳짜리 귀가는 당일 밤(23시대)이라
    "다음 날" 문장은 두 곳 코스(test_long_course_violation_says_next_day)에서 본다."""
    _, listed = listing(server, destination="양양")
    cands = listed["candidates"]
    assert len(cands) == 5 and {REGION[c["place_id"]] for c in cands} == {"양양"}
    assert [c["rank"] for c in cands] == [1, 2, 3, 4, 5]
    assert all(c["notice"] == NOTICE for c in cands)
    assert all(return_text(c).startswith("예상 귀가 ") and "귀가 조건 18:00" in return_text(c) for c in cands)
    assert all(c["state"] == "violated" for cand in cands for c in cand["checks"] if c["key"] == "return_by")


def test_start_in_the_region_needs_no_notice(server):
    _, listed = listing(server, destination="양양", start="양양")
    cands = listed["candidates"]
    assert {REGION[c["place_id"]] for c in cands} == {"양양"}
    assert all(c.get("notice") is None for c in cands)
    assert not any("다음 날" in return_text(c) for c in cands)


def test_discover_from_a_start_region_keeps_only_its_saved(server):
    """목적지 없이 양양에서 둘러보면 찜은 양양 것만 들어간다. 묶음 순서는 옮기지 않고, 양양 밖 장소에는 안내가 붙는다."""
    _, listed = listing(server, start="양양")
    cands = listed["candidates"]
    assert cands and all(REGION[c["place_id"]] == "양양" for c in cands if c["origin"] == "saved_exact")
    for c in cands:
        assert (c.get("notice") == NOTICE) == (REGION[c["place_id"]] != "양양"), c["place_id"]


def test_far_destination_gets_notices_and_next_day_text(server):
    _, listed = listing(server, destination="대전")
    cands = listed["candidates"]
    assert {REGION[c["place_id"]] for c in cands} == {"대전"}
    # 속도 나눔(12/21) 뒤로 대전은 한 곳짜리 귀가가 18시 언저리다. 안내는 귀가 조건을 넘기는 곳에만 붙고, 다음 날 문장은 없다
    late = {cand["place_id"] for cand in cands for c in cand["checks"] if c["key"] == "return_by" and c["state"] == "violated"}
    assert late and all((c.get("notice") == NOTICE) == (c["place_id"] in late) for c in cands)
    assert not any("다음 날" in return_text(c) for c in cands)


def test_long_course_violation_says_next_day(server):
    """태화강역에서 출발해 양양 세 곳을 도는 코스의 귀가 위반 문장이 다음 날 시각을 날짜와 함께 쓴다(속도 나눔 뒤로 두 곳은
    23:33 당일이라 세 곳으로 늘렸다: 다음 날 00:53)."""
    trip_id, listed = listing(server, destination="양양")
    ids = [c["id"] for c in listed["candidates"][:3]]
    made = server.post("/v1/itineraries", json={"request_id": new_id("rf"), "trip_id": trip_id,
                                                "candidate_ids": ids, "list_version": listed["list_version"]})
    assert made.status_code == 200, made.text
    late = [v for v in made.json()["proposal"]["violations"] if v["key"] == "return_by"]
    assert late and late[0]["evidence"].startswith("예상 귀가 다음 날 ")
