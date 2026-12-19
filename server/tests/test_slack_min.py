"""귀가 여유 숫자 ConditionCheck.slack_min(계약 1.6.2): 코스 귀가 판정(return_by)에만 싣는 "귀가 조건 시각 − 예상 귀가(분 아래
버림)". 양수는 여유, 음수는 늦음. 확정 일정·승인 게이트·시간 계산은 바꾸지 않고 숫자만 싣는다.

시연 숫자(docs/iaynu/demo-ops.md, 귀가 18:00): S7 14:52 → 188, 월정교부터 14:54 → 186, S10 16:00 바로 귀가 17:20 → 40,
카페 17:55 → 5("5분 여유"), 대기 25분 18:15 → -15("15분 늦어요"). 실제 API 호출·키 없음.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from planner.order import return_slack
from test_mvp_demo import Demo, new_id
from test_mvp_flow import events, inject, recommended
from test_spec_profile import DAEREUNG, WOLJEONG, YEOMION, clean, hm  # noqa: F401 (clean: 프로필 변수 정리, autouse)
from travel import engine as e
from travel.bridge import to_check, to_itinerary
from travel.context import KST

T = lambda h, m, sec=0: datetime(2026, 12, 19, h, m, sec, tzinfo=KST)  # noqa: E731


def slack_of(itinerary):
    """코스(계약 Itinerary 또는 그 JSON)의 return_by 판정 하나의 slack_min. 다른 판정(있으면)의 slack_min은 모두 null이어야 한다."""
    checks = itinerary.checks if isinstance(itinerary, s.Itinerary) else [
        s.ConditionCheck.model_validate(c) for c in itinerary["checks"]]
    others = [c for c in checks if c.key != "return_by"]
    assert all(c.slack_min is None for c in others), [(c.key, c.slack_min) for c in others]
    [check] = [c for c in checks if c.key == "return_by"]
    return check.slack_min


# --- 계산: 화면 시각(분 아래 버림) 기준 -------------------------------------------------------------------

@pytest.mark.parametrize("engine_slack, eta, shown", [
    (5, T(17, 55), 5),          # 초가 없으면 엔진 값 그대로
    (4, T(17, 55, 30), 5),      # 18:00 − 17:55:30: 엔진 내림 4, 화면 17:55 → 5
    (0, T(18, 0), 0),           # 18:00 정각(state met, 0은 여유 0분)
    (-1, T(18, 0, 1), 0),       # 18:00:01은 화면 18:00 → 0(1분 미만 늦음: state는 엔진 판정 그대로 violated인데 0)
    (-15, T(18, 15), -15),
    (-16, T(18, 15, 20), -15),  # 화면 18:15 → 15분 늦음
    (188, T(14, 52), 188),
])
def test_return_slack_counts_minutes_the_screen_shows(engine_slack, eta, shown):
    assert return_slack(engine_slack, eta) == shown


def test_return_slack_is_none_without_an_engine_slack_or_eta():
    assert return_slack(None, T(17, 55)) is None
    assert return_slack(5, None) is None


def engine_check(key, slack=None, state="met"):
    return e.ConditionCheck(key=key, state=state, reason_code="x", data_source="engine", basis_time=T(10, 0),
                            basis_clock="sim", slack_min=slack)


def test_bridge_puts_slack_only_on_the_course_return_by_check():
    """엔진은 arrive_by에도 slack을 내지만 계약에는 return_by만 싣는다. 후보 판정(to_check 직접)은 null."""
    course = e.Itinerary(id="it", version=1, stops=[], return_eta=T(17, 55, 30), checks=[
        engine_check("return_by", 4), engine_check("arrive_by", 30), engine_check("hours")])
    ledger = s.ConditionLedger(trip_id="t", version=3, conditions=[])
    out = to_itinerary(course, ledger, {})
    assert {c.key: c.slack_min for c in out.checks} == {"return_by": 5, "arrive_by": None, "hours": None}
    assert to_check(engine_check("return_by", 4)).slack_min is None


def test_unknown_return_by_has_no_slack():
    """조건 값을 몰라 unknown(엔진 slack 없음)이면 예상 귀가가 있어도 null이다."""
    course = e.Itinerary(id="it", version=1, stops=[], return_eta=T(17, 55),
                         checks=[engine_check("return_by", None, state="unknown")])
    [check] = to_itinerary(course, s.ConditionLedger(trip_id="t", version=1, conditions=[]), {}).checks
    assert check.state == "unknown" and check.slack_min is None


def test_slack_is_an_optional_contract_field():
    """선택 칸: 없는 옛 판정도 그대로 읽히고(null), JSON에는 null로 나간다."""
    old = s.ConditionCheck(key="return_by", state="met", reason_code="return_ok", data_source="engine",
                           fetched_at=T(10, 0), basis_time=T(10, 0), basis_clock="sim")
    assert old.slack_min is None and old.model_dump(mode="json")["slack_min"] is None
    assert s.ConditionCheck.model_validate({**old.model_dump(mode="json"), "slack_min": -15}).slack_min == -15


# --- 시연 숫자: 명세 프로필 API 흐름 -------------------------------------------------------------------------

def set_return_by(demo, http, value="18:00"):
    http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("slack-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": value, "scope": "trip", "source": "touch"}]}).raise_for_status()


@pytest.mark.pipeline
def test_spec_demo_numbers_s7_s10_s11(monkeypatch):
    """S7 초안 14:52 → 188, 월정교부터 14:54 → 186, 빠른 순서 → 188, 확정본 188. 시계 16:00 확정본 17:20 → 40,
    카페 제안 17:55 → 5, 대기 25분 새 안 18:15 → -15(판정은 엔진 그대로 violated). 귀가 시각·순서·버전은 기존 시험과 같다."""
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo = Demo(http)
        set_return_by(demo, http)
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        for candidate in listed["candidates"]:  # 후보 판정에는 싣지 않는다
            assert all(c.get("slack_min") is None for c in candidate["checks"])
        draft = demo.draft([ids[WOLJEONG], ids[DAEREUNG], ids[YEOMION]], listed["list_version"])
        assert hm(draft["proposed"]["return_eta"]) == "14:52" and slack_of(draft["proposed"]) == 188

        def revise(proposal, **body):
            response = http.post("/v1/proposals/%s/revise" % proposal["id"], json={
                "request_id": new_id("slack-rev"), "base_version": proposal["base_version"], **body})
            assert response.status_code == 200, response.text
            return response.json()["proposal"]

        moved = revise(draft, op="move", place_id=WOLJEONG, to_rank=1)
        assert hm(moved["proposed"]["return_eta"]) == "14:54" and slack_of(moved["proposed"]) == 186
        assert moved["diff"]["return_delta_min"] == 2  # 여유 차이(188 − 186)와 귀가 차이가 같은 숫자다
        fast = revise(moved, op="fastest")
        assert slack_of(fast["proposed"]) == 188
        confirmed = demo.approve(fast)
        assert hm(confirmed["return_eta"]) == "14:52" and slack_of(confirmed) == 188
        for _ in range(3):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        assert inject(demo, kind="clock", params={"at": "16:00"}).status_code == 200
        with main.core.store.transaction():
            record = main.core.store.get_trip(demo.trip_id)
        stored = record.itineraries[record.trip.itinerary_version]
        assert record.trip.itinerary_version == 1 and hm(stored.return_eta) == "17:20" and slack_of(stored) == 40
        [updated] = [x for x in events(demo, "itinerary.updated") if x.data.itinerary.return_eta == stored.return_eta]
        assert slack_of(updated.data.itinerary) == 40  # 화면이 받는 이벤트에도 같은 숫자

        offer = demo.say("커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
        assert offer.template_id == "rest.offer" and "오후 5시 55분" in offer.text
        cafe_id = offer.pending_question.proposal_id
        with main.core.store.transaction():
            cafe = main.core.store.get_proposal(cafe_id)
        assert hm(cafe.proposed.return_eta) == "17:55" and slack_of(cafe.proposed) == 5
        assert demo.say("그럼 카페에 들르자.", proposal_id=cafe_id).template_id == "clarify.visit_rest"
        assert inject(demo, kind="rest", params={"wait_min": 25}).status_code == 200
        [opened] = [x for x in events(demo, "proposal.open") if x.data.proposal.trigger == "rest"
                    and x.data.proposal.id != cafe_id]
        late = opened.data.proposal.proposed
        [check] = [c for c in late.checks if c.key == "return_by"]
        assert hm(late.return_eta) == "18:15" and check.state == "violated" and slack_of(late) == -15
        with main.core.store.transaction():  # 확정 일정은 그대로(숫자만 실었다)
            assert main.core.store.get_trip(demo.trip_id).trip.itinerary_version == 1


@pytest.mark.pipeline
def test_no_return_by_condition_means_no_slack(monkeypatch):
    """귀가 조건이 없으면 return_by 판정이 없고, 다른 판정의 slack_min은 모두 null이다."""
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo = Demo(http)
        assert not [c for c in demo.ledger()["conditions"] if c["key"] == "return_by"]
        listed = recommended(demo)
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        draft = demo.draft([ids[YEOMION], ids[DAEREUNG]], listed["list_version"])
        checks = draft["proposed"]["checks"]
        assert checks and not [c for c in checks if c["key"] == "return_by"]
        assert all(c.get("slack_min") is None for c in checks)
