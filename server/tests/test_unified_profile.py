"""통합 시연 프로필(TRAVEL_DEMO_SCENARIO=unified, 시도): 서버 하나, 기본은 216곳, /spec 아래는 명세 시연 값(app/scenario.py,
travel/demo_env.py, app/main.py ScenarioPrefixMiddleware). 실제 기동·API 호출 없음."""

import os

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from test_mvp_demo import new_id
from test_spec_profile import clean  # noqa: F401  (autouse: 프로필 변수 되돌림)
from travel import demo_env
from travel.providers import fixture_name


def test_profile_fills_216_and_names_the_spec_overlay():
    env = {scenario.ENV: "unified"}
    line = scenario.apply(env)
    assert env == {scenario.ENV: "unified", "TRAVEL_FIXTURE": "places216.json",
                   "TRAVEL_SIM_START": "2026-12-19T10:30+09:00", "TRAVEL_SIM_FREEZE": "1"}
    assert line.startswith("시연 시나리오 unified: TRAVEL_FIXTURE=places216.json") and "/spec 아래: TRAVEL_FIXTURE=demo16-spec.json" in line
    assert scenario.OVERLAYS["unified"]["/spec"] == {**scenario.SPEC, "TRAVEL_LEGS_FALLBACK": ""}


def test_overlay_is_only_on_a_unified_server_start(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "unified")
    scenario.apply()
    assert scenario.overlay_for("/spec/v1/trips")[0] == "/spec" and scenario.overlay_for("/spec")[0] == "/spec"
    assert scenario.overlay_for("/special") is None and scenario.overlay_for("/v1/trips") is None
    for key in ("TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE"):
        monkeypatch.delenv(key)
    monkeypatch.setenv(scenario.ENV, "spec")
    scenario.apply()
    assert scenario.overlay_for("/spec/v1/trips") is None


def test_demo_env_reads_the_overlay_then_the_environment(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", "places216.json")
    assert demo_env.current() is None and fixture_name() == "places216.json"
    with demo_env.overlay({"TRAVEL_FIXTURE": "demo16-spec.json", "TRAVEL_DEMO_VIA": ""}):
        assert fixture_name() == "demo16-spec.json" and demo_env.get("TRAVEL_DEMO_VIA", "x") == ""
        assert demo_env.get("TRAVEL_SIM_START", "none") == os.environ.get("TRAVEL_SIM_START", "none")
    assert fixture_name() == "places216.json" and demo_env.current() is None


def test_same_server_gives_216_at_the_root_and_spec_under_the_prefix(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "unified")
    with TestClient(main.app) as plain:
        spec = TestClient(main.app, base_url="http://testserver/spec")
        def hits(client, q):
            return [h["place"]["name"] for h in client.get("/v1/places/search", params={"q": q, "limit": 50}).json()["hits"]]
        # 216곳 파일: "경주 대릉원 일원"(P409)이 그대로 나온다. 명세(#157 보조 카탈로그): spec 대릉원 한 장만
        assert len(hits(plain, "제천")) == 6 and hits(plain, "대릉원") == ["경주 대릉원 일원"]
        assert hits(spec, "대릉원") == ["대릉원"] and hits(spec, "월정교") == ["월정교"]
        with spec.websocket_connect("/v1/ws?session_id=" + new_id("uws") + "&replay=live"):
            pass  # WebSocket도 앞부분을 떼고 붙는다
        assert demo_env.current() is None  # 요청의 덧씌우기는 요청이 끝나면 사라진다


def test_without_the_unified_profile_the_prefix_is_not_a_path(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app, base_url="http://testserver/spec") as spec:
        assert spec.get("/v1/places/search", params={"q": "월정교"}).status_code == 404
