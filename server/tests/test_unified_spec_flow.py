"""통합 시연(TRAVEL_DEMO_SCENARIO=unified, 서버 하나): 명세 흐름 시험(tests/test_spec_flow.py) 전부를 고치지 않고 /spec 아래로 다시 돈다.

test_spec_flow의 시험 함수를 그대로 가져오고 http 고정물만 바꾼다: 서버는 통합 프로필로 켜고(기본 = 216곳), 시험
클라이언트의 주소 앞에 /spec을 붙인다(모든 요청·WebSocket이 명세 시연 값으로 돈다). 숫자(14:52·17:20·17:55·18:15)와
승인 게이트 감시는 test_spec_flow의 단언 그대로다.
시험 몸체가 core를 직접 부르는 시험 하나(회고 답 처리기)만 몸체에도 명세 값을 덧씌운다. 나머지는 몸체 덧씌우기 없이
/spec 앞부분만으로 명세 값을 얻는다(test_unified_prefix_is_what_makes_it_spec가 앞부분을 떼면 실패함을 확인한다).
"""

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from travel import demo_env
from test_spec_flow import *  # noqa: F401,F403  (시험 함수와 고정물을 그대로 쓴다)

pytestmark = pytest.mark.pipeline


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv(scenario.ENV, scenario.UNIFIED)
    with TestClient(main.app, base_url="http://testserver" + scenario.UNIFIED_SPEC_PREFIX) as client:
        yield client


# 시험 몸체가 core를 직접 부르는 시험(요청 밖이라 서버 기본 216곳 값을 본다): 이것들만 몸체에도 명세 값을 덧씌운다.
# 이 시험들의 요청도 그 값을 물려받으므로 /spec 경로 확인은 나머지 시험과 test_unified_prefix_is_what_makes_it_spec가 맡는다.
DIRECT_CORE = {
    "test_direct_and_cancel_change_nothing_and_rating_waits_for_the_end",   # core._answer_rating
    "test_wait_injection_and_approval_racing_settle_on_one_order",          # core.decide·inject_situation 경합
    "test_clock_injection_and_cafe_approval_racing_settle_on_one_order",
    "test_spoken_yes_and_wait_injection_racing_settle_on_one_order",
    "test_every_rating_question_ends_with_skip_and_no_visits_means_no_question",  # core.rating_question
    "test_later_button_between_the_spoken_later_reading_and_applying_rejects_and_saves_once",
}


@pytest.fixture(autouse=True)
def spec_body(request):
    if request.node.originalname not in DIRECT_CORE:
        yield
        return
    with demo_env.overlay(scenario.OVERLAYS[scenario.UNIFIED][scenario.UNIFIED_SPEC_PREFIX]):
        yield

def test_unified_requests_without_the_prefix_stay_216(monkeypatch):
    """같은 통합 서버에서 /spec 없는 요청은 216곳(검색 "제천" 6곳), /spec 요청은 명세(검색 "제천"은 #157 보조 카탈로그로
    6곳이지만 목적지 제천은 정해지지 않음)다. 시험 몸체에는 덧씌우기가 없다."""
    monkeypatch.setenv(scenario.ENV, scenario.UNIFIED)
    assert demo_env.current() is None
    with TestClient(main.app) as plain, TestClient(main.app, base_url="http://testserver/spec") as spec:
        def destination(client, start=None):
            body = {"session_id": new_id("u"), "request_id": new_id("u")}
            trip = client.post("/v1/trips", json=body).json()
            return client.post("/v1/trips/%s/destination" % trip["id"], json={
                "request_id": new_id("u"), "base_version": trip["condition_version"], "query": "제천"}).json()["status"]

        assert destination(plain) == "set" and destination(spec) != "set"
        assert len(plain.get("/v1/places/search", params={"q": "월정교"}).json()["hits"]) == 1
        assert demo_env.current() is None


@pytest.mark.skip(reason="환경 변수로 명세 흐름 스위치를 끄는 시험이다. 통합 서버의 /spec 아래는 덧씌우기로 스위치가 늘 켜져 "
                         "있어 해당 없음(스위치를 끈 동작은 test_spec_flow에서 그대로 본다)")
def test_without_the_flow_switch_the_reject_button_is_a_plain_reject():
    pass


def test_unified_prefix_is_what_makes_it_spec(monkeypatch):
    """같은 시험(세 곳 + 첨성대 → 17:20·17:55·18:15)을 /spec 없이 통합 서버에 보내면 216곳 값이라 실패한다."""
    import test_spec_profile
    import types

    monkeypatch.setenv(scenario.ENV, scenario.UNIFIED)
    monkeypatch.setattr(test_spec_profile, "scenario", types.SimpleNamespace(ENV="TRAVEL_DEMO_SCENARIO_UNIFIED_RERUN"))
    with pytest.raises(Exception):
        test_spec_profile.test_spec_course_flow_through_the_api(monkeypatch)
