"""긴급: 경유지 후보의 음수 detour가 POST /v1/itineraries를 500으로 끝내던 문제(planner/revise.py via_options).

원인: 지역 파일(demo16-spec.json)의 손으로 넣은 구간 시간이 삼각 부등식을 어긴다(예: 집>보문호반길 70분인데 집>불국사 54분 +
불국사>보문호반길 10분). travel/engine/service.py inputs()의 detour_s = 가는 시간 + 다음 방문지까지 - 바로 가는 시간이 음수가 되고,
corridor_for가 "우회 한도 이하"로만 걸러 음수를 그대로 낸다. 계약 ViaOption.extra_drive_min은 0 이상이라 ValidationError.
방어: via_options가 0분으로 올린다(엔진은 고치지 않는다). 음수가 없는 정상 경로는 결과가 그대로여야 한다.

STUB_MODE=m3,m7(실제 엔진, 지역 파일 데이터), 시연 시계 10:30 멈춤. 실제 API 호출·키 없음.
"""

import pytest
from fastapi.testclient import TestClient

import schemas as s
import travel.engine as te
from app import main, scenario
from planner import revise
from test_mvp_demo import Demo
from travel.providers.fixture import FixtureProviders

pytestmark = pytest.mark.pipeline

WOLJEONG, BOMUN, TAEHWA = "tour-2603509", "spec-bomun-lakeside", "tour-128202"
FROZEN = "2026-12-19T10:30+09:00"


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    for key in ("TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE", "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW",
                scenario.ENV):
        monkeypatch.delenv(key, raising=False)
    main.state.clear()
    yield
    main.state.clear()


def started(monkeypatch, region):
    """region: "spec"(시연 프로필, demo16-spec.json) 또는 "demo16"(기본 demo16.json). 서버를 띄우고 두 곳짜리 초안을 만든다."""
    if region == "spec":
        monkeypatch.setenv(scenario.ENV, "spec")
    else:
        monkeypatch.setenv("TRAVEL_FIXTURE", "demo16.json")
        monkeypatch.setenv("TRAVEL_SIM_START", FROZEN)
        monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    client = TestClient(main.app).__enter__()
    demo = Demo(client)
    demo.say("저녁 여섯 시까지 돌아와야 해.")
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = {c["place"]["name"]: c["id"] for c in listed["candidates"] if c.get("place")}
    reply = client.post("/v1/itineraries", json={
        "request_id": "via-base", "trip_id": demo.trip_id, "candidate_ids": [ids["월정교"], ids["태화강 국가정원"]],
        "list_version": listed["list_version"]})
    assert reply.status_code == 200
    base = s.Itinerary.model_validate(reply.json()["proposal"]["proposed"])
    return client, demo, base, reply.json()["proposal"]["via_options"]


def course(base, order):
    stops = [base.stops[0].model_copy(update={"place_id": pid, "place": None}) for pid in order]
    return base.model_copy(update={"stops": stops})


@pytest.fixture
def close(request):
    clients = []
    yield clients
    for client in clients:
        client.__exit__(None, None, None)


# --- 1) 원인 재현: 지역 파일 구간 시간이 삼각 부등식을 어긴다 --------------------------------------------------


def detours(name, origin, first, via):
    """집(또는 방문지)에서 first까지 가는 길에 via를 들를 때 늘어나는 초. 엔진 inputs()와 같은 식."""
    fp = FixtureProviders(name)
    by = {p.place_id: p for p in fp.places}
    point = lambda key: fp.points[key[1:]] if key.startswith("@") else by[key].location  # noqa: E731
    cells = fp.route_matrix([point(origin), point(via), point(first)]).cells
    return cells[0][1].seconds + cells[1][2].seconds - cells[0][2].seconds


@pytest.mark.parametrize("via,minutes", [("tour-2904241", -14.1), ("tour-1492402", -13.1), ("tour-126166", -5.5)])
def test_spec_file_has_negative_detours_when_bomun_lakeside_is_the_next_stop(via, minutes):
    seconds = detours("demo16-spec.json", "@home", BOMUN, via)
    assert seconds < 0 and round(seconds / 60, 1) == minutes


def test_the_negatives_appear_only_toward_bomun_lakeside_in_the_spec_course():
    assert all(detours("demo16-spec.json", "@home", WOLJEONG, v) >= 0
               for v in ("tour-2904241", "tour-1492402", "tour-126166", "tour-3043602"))


def test_default_demo16_file_has_no_negative_detour_on_the_demo_course():
    fp = FixtureProviders("demo16.json")
    ids = [p.place_id for p in fp.places if p.location]
    for via in ids:
        for first in (WOLJEONG, TAEHWA):
            if via != first:
                assert detours("demo16.json", "@home", first, via) >= -60  # 1분 안(올림하면 0)의 어긋남만


# --- 2) 방어: 500이 나지 않고, 음수는 0분으로 올린다 --------------------------------------------------------


def test_spec_course_with_bomun_lakeside_first_gives_options_without_error(monkeypatch, close):
    client, demo, base, _ = started(monkeypatch, "spec")
    close.append(client)
    options = revise.via_options(course(base, [BOMUN, WOLJEONG, TAEHWA]), main.core.get_ledger(demo.trip_id))
    assert options and all(o["extra_drive_min"] >= 0 for o in options)
    lifted = {o["place_id"]: o["extra_drive_min"] for o in options}
    assert lifted["tour-126166"] == 0  # 불국사: 원래 -5분이었다. 0분으로 올렸다(빼지 않는다)
    assert [o["name"] for o in options] == ["울산시립미술관", "불국사"]  # 순서는 엔진 순위 그대로


def test_the_itineraries_post_is_not_a_500_for_the_spec_demo_course(monkeypatch, close):
    client, demo, base, via = started(monkeypatch, "spec")
    close.append(client)
    assert all(o["extra_drive_min"] >= 0 for o in via)


def test_negative_engine_detour_is_raised_to_zero_and_none_is_still_skipped(monkeypatch, close):
    client, demo, base, _ = started(monkeypatch, "demo16")
    close.append(client)
    original = te.TravelEngine.corridor_for

    def odd(self, *args, **kwargs):
        found, warnings = original(self, *args, **kwargs)
        assert len(found) >= 2
        changed = [found[0].model_copy(update={"detour_s": -540}), found[1].model_copy(update={"detour_s": None}),
                   *found[2:]]
        return changed, warnings

    monkeypatch.setattr(te.TravelEngine, "corridor_for", odd)
    options = revise.via_options(course(base, [WOLJEONG, TAEHWA]), main.core.get_ledger(demo.trip_id))
    assert options[0]["extra_drive_min"] == 0 and all(o["extra_drive_min"] >= 0 for o in options)


# --- 3) 음수가 없는 정상 경로는 결과가 그대로다(수정 전에 잰 값) ------------------------------------------------


EXPECTED = {
    "spec": {
        (WOLJEONG, TAEHWA): [
            {"place_id": "tour-2904241", "name": "여미온 황리단길점", "extra_drive_min": 1,
             "return_eta": "2026-12-19T15:00:57+09:00"},
            {"place_id": "tour-1492402", "name": "대릉원", "extra_drive_min": 1,
             "return_eta": "2026-12-19T15:11:45+09:00"}],
        (WOLJEONG, BOMUN, TAEHWA): [
            {"place_id": "tour-2904241", "name": "여미온 황리단길점", "extra_drive_min": 1,
             "return_eta": "2026-12-19T15:50:28+09:00"},
            {"place_id": "tour-1492402", "name": "대릉원", "extra_drive_min": 1,
             "return_eta": "2026-12-19T16:01:16+09:00"}],
    },
    "demo16": {
        (WOLJEONG, TAEHWA): [
            {"place_id": "tour-3043602", "name": "울산시립미술관", "extra_drive_min": 2,
             "return_eta": "2026-12-19T16:42:03+09:00"},
            {"place_id": "tour-3032505", "name": "경북천년숲정원", "extra_drive_min": 1,
             "return_eta": "2026-12-19T16:21:27+09:00"}],
    },
}


@pytest.mark.parametrize("region,order", [(r, o) for r, d in EXPECTED.items() for o in d])
def test_courses_without_negatives_give_exactly_the_old_options(monkeypatch, close, region, order):
    client, demo, base, _ = started(monkeypatch, region)
    close.append(client)
    assert revise.via_options(course(base, list(order)), main.core.get_ledger(demo.trip_id)) == EXPECTED[region][order]
