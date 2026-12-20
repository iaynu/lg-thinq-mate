"""통합 시연(서버 하나): 명세 숫자 시험(test_spec_profile의 API 흐름 3개)과 발표 운영 주입 시험(test_demo_inject)을 고치지 않고
/spec 아래로 다시 돈다. 숫자 14:52·17:20·17:55·18:15는 원래 시험의 단언 그대로다.

원래 시험은 몸체에서 monkeypatch.setenv(scenario.ENV, "spec")와 TestClient(main.app)를 부른다. 여기서는 그 모듈의
전역 두 개만 바꿔 끼운다: scenario.ENV는 쓰이지 않는 이름으로(서버는 아래 고정물이 unified로 켠다), TestClient는 주소 앞에
/spec을 붙인 것으로. 시험 몸체에는 덧씌우기를 하지 않는다: 시험 클라이언트는 부르는 쪽의 contextvars를 서버로 넘기므로,
몸체에 덧씌우면 앞부분 없이도 통과해 /spec 경로를 확인하지 못한다(test_unified_prefix_is_what_makes_it_spec가 확인).
"""

import types

import pytest
from fastapi.testclient import TestClient

import test_demo_inject
import test_spec_profile
from app import scenario
from test_demo_inject import test_script_runs_the_spec_scenes_against_the_app  # noqa: F401
from test_spec_profile import clean  # noqa: F401  (autouse)
from test_spec_profile import (test_spec_course_flow_through_the_api,  # noqa: F401
                               test_three_places_and_a_fourth_give_17_20_17_55_18_15_through_the_api,
                               test_three_places_in_any_confirmed_order_give_17_20_17_55_18_15_through_the_api)
from travel import demo_env

pytestmark = pytest.mark.pipeline
UNUSED = "TRAVEL_DEMO_SCENARIO_UNIFIED_RERUN"


def _spec_client(app, *args, **kwargs):
    return TestClient(app, *args, base_url="http://testserver" + scenario.UNIFIED_SPEC_PREFIX, **kwargs)


@pytest.fixture(autouse=True)
def unified(monkeypatch):
    monkeypatch.setenv(scenario.ENV, scenario.UNIFIED)
    proxy = types.SimpleNamespace(ENV=UNUSED)
    for module in (test_spec_profile, test_demo_inject):
        monkeypatch.setattr(module, "scenario", proxy)
        monkeypatch.setattr(module, "TestClient", _spec_client)
    assert demo_env.current() is None
    yield
