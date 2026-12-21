"""지연 주입(kind=delay) 직후 확정본 시각을 다시 매기는지 본다.

지연을 넣으면 변경안만 새로 계산하고 확정본의 귀가 예정은 다음 시계 동기화까지 옛 값이었다.
지금은 지연을 반영한 직후 확정본 시각만 다시 매긴다(시계는 옮기지 않고, 버전·순서·장소는 그대로).
이 복사본의 시연용 서버는 주입 본문에 trip_id를 요구한다(DemoInject.trip_id).
"""

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import MORNING, new_id
from test_mvp_flow import confirmed_outdoor_course
from test_demo_clock import sim_now, stored


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    monkeypatch.delenv("TRAVEL_DEMO_SCENARIO", raising=False)
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def delay(demo, minutes):
    return demo.http.post("/v1/demo/inject", json={
        "request_id": new_id("delay-retime"), "trip_id": demo.trip_id, "kind": "delay",
        "params": {"minutes": minutes}, "simulated": True})


def test_delay_retimes_the_confirmed_course_right_away(http):
    demo = confirmed_outdoor_course(http)
    before = stored(demo)
    clock_before = sim_now(demo)["now"]

    response = delay(demo, 20)
    assert response.status_code == 200, response.text

    after = stored(demo)
    assert after.version == before.version                       # 계획 변경이 아니라 ETA 갱신
    assert [x.place_id for x in after.stops] == [x.place_id for x in before.stops]
    assert after.return_eta is not None and before.return_eta is not None
    assert (after.return_eta - before.return_eta).total_seconds() == pytest.approx(20 * 60, abs=60)
    assert sim_now(demo)["now"] == clock_before                  # 시계는 옮기지 않는다


def test_a_second_delay_overwrites_instead_of_adding_up(http):
    demo = confirmed_outdoor_course(http)
    first = stored(demo)

    assert delay(demo, 20).status_code == 200
    assert delay(demo, 5).status_code == 200                     # 덮어쓴다: 지금 5분 늦다

    after = stored(demo)
    assert (after.return_eta - first.return_eta).total_seconds() == pytest.approx(5 * 60, abs=60)


# --- 방문지 대기 증가(params.place_id) ---------------------------------------------------------------


def wait(demo, place_id, minutes):
    return demo.http.post("/v1/demo/inject", json={
        "request_id": new_id("wait-retime"), "trip_id": demo.trip_id, "kind": "delay",
        "params": {"minutes": minutes, "place_id": place_id}, "simulated": True})


def test_wait_lengthens_that_stop_and_pushes_the_return(http):
    demo = confirmed_outdoor_course(http)
    before = stored(demo)
    first = before.stops[0]

    response = wait(demo, first.place_id, 25)
    assert response.status_code == 200, response.text

    after = stored(demo)
    assert after.version == before.version
    assert [x.place_id for x in after.stops] == [x.place_id for x in before.stops]
    grown = after.stops[0]
    assert grown.dwell.min == first.dwell.min + 25 and grown.dwell.max == first.dwell.max + 25
    assert (after.return_eta - before.return_eta).total_seconds() == pytest.approx(25 * 60, abs=60)


def test_wait_does_not_fade_when_the_clock_moves_on(http):
    """도로 지연과 달리 대기는 그 방문지의 머무는 시간이라, 시계를 옮겨도 귀가 예정에서 사라지지 않는다."""
    demo = confirmed_outdoor_course(http)
    first = stored(demo).stops[0]
    place_id = first.place_id
    assert wait(demo, place_id, 25).status_code == 200
    waited = stored(demo).return_eta

    moved = demo.http.post("/v1/demo/inject", json={
        "request_id": new_id("wait-clock"), "trip_id": demo.trip_id, "kind": "clock",
        "params": {"at": "10:30"}, "simulated": True})
    assert moved.status_code == 200, moved.text
    assert stored(demo).return_eta >= waited
    assert stored(demo).stops[0].dwell.min == first.dwell.min + 25   # 늘어난 머무름이 저장되어 있다


def test_wait_on_a_stop_outside_the_course_is_rejected(http):
    demo = confirmed_outdoor_course(http)
    before = stored(demo)
    response = wait(demo, "no-such-place", 10)
    assert response.status_code == 422
    assert stored(demo).return_eta == before.return_eta


def test_wait_minutes_out_of_range_are_rejected(http):
    demo = confirmed_outdoor_course(http)
    place_id = stored(demo).stops[0].place_id
    for bad in (0, 241, -5):
        assert wait(demo, place_id, bad).status_code == 422


# --- 변경안 diff의 남은 운전 시간(화면 비교 카드) --------------------------------------------------------


def test_proposal_diff_carries_drive_minutes_before_and_after(http):
    from test_mvp_flow import open_proposals

    demo = confirmed_outdoor_course(http)
    rain = demo.http.post("/v1/demo/inject", json={
        "request_id": new_id("diff-rain"), "trip_id": demo.trip_id, "kind": "rain",
        "params": {"start": "10:30", "end": "23:59", "prob": 90}, "simulated": True})
    assert rain.status_code == 200, rain.text         # 비 → 변경안
    [proposal] = open_proposals(demo)
    diff = proposal.diff if hasattr(proposal, "diff") else proposal["diff"]
    before, after = diff["drive_before_min"], diff["drive_after_min"]
    assert isinstance(before, int) and isinstance(after, int)
    assert before > 0 and after > 0
