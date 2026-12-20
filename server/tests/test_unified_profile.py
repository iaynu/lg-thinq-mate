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
        # WebSocket도 앞부분을 떼고 붙는다(시험 클라이언트의 websocket_connect는 base_url을 쓰지 않아 경로를 다 적는다)
        with plain.websocket_connect("/spec/v1/ws?session_id=" + new_id("uws") + "&replay=live"):
            pass
        assert demo_env.current() is None  # 요청의 덧씌우기는 요청이 끝나면 사라진다


def test_without_the_unified_profile_the_prefix_is_not_a_path(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app, base_url="http://testserver/spec") as spec:
        assert spec.get("/v1/places/search", params={"q": "월정교"}).status_code == 404


# --- 쪽 가르기: 다른 쪽이 만든 세션·여행은 없는 것(두 서버와 같은 404) -------------------------------------------


def _unified(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "unified")
    return TestClient(main.app), TestClient(main.app, base_url="http://testserver/spec")


def _trip(client):
    session = new_id("side")
    made = client.post("/v1/trips", json={"session_id": session, "request_id": new_id("side")})
    assert made.status_code == 200, made.text
    return session, made.json()["id"]


@pytest.mark.parametrize("maker", ["spec", "plain"])
def test_the_other_side_gets_404_like_a_second_server(monkeypatch, maker):
    plain, spec = _unified(monkeypatch)
    with plain, spec:  # 두 클라이언트 모두 문맥 안에서(밖이면 요청마다 새 고리라 배경 턴이 끊긴다)
        own, other = (spec, plain) if maker == "spec" else (plain, spec)
        ws_own, ws_other = ("/spec", "") if maker == "spec" else ("", "/spec")  # websocket_connect는 base_url을 안 쓴다
        session, trip = _trip(own)
        assert own.get("/v1/trips/%s/conditions" % trip).status_code == 200
        unknown = other.get("/v1/trips/%s/conditions" % "trip-none").json()
        for path in ("/v1/trips/%s/conditions" % trip, "/v1/sessions/%s" % session):
            got = other.get(path)
            assert got.status_code == 404 and got.json()["code"] == unknown["code"] == "NOT_FOUND", path
        recommend = other.post("/v1/trips/%s/recommend" % trip, json={"request_id": new_id("side"), "base_version": 1})
        assert recommend.status_code == 404
        again = other.post("/v1/trips", json={"session_id": session, "request_id": new_id("side")})
        assert again.status_code == 404  # 같은 세션 ID로 다른 쪽에 여행을 열 수도 없다
        with pytest.raises(Exception):  # WebSocket: 다른 쪽 세션의 이벤트는 내주지 않는다(1008로 닫음)
            with plain.websocket_connect(ws_other + "/v1/ws?session_id=%s&replay=live" % session) as socket:
                socket.receive_json()
        with plain.websocket_connect(ws_own + "/v1/ws?session_id=%s&replay=live" % session):
            pass
        assert own.get("/v1/sessions/%s" % session).status_code == 200


@pytest.mark.pipeline
def test_the_inject_script_without_the_spec_prefix_is_refused(monkeypatch):
    """발표 운영 주입(scripts/demo_inject.py)을 통합 서버에 --api .../spec 없이 보내면 세션을 못 찾아 보내지 않는다.
    /spec을 붙이면 원래 시험(test_demo_inject)처럼 16:00·17:20이 된다."""
    from test_demo_inject import AppClient, run
    from test_spec_flow import confirmed_with_rain_reconfirm, record
    from test_spec_profile import hm

    plain, spec = _unified(monkeypatch)
    with plain, spec:  # 두 클라이언트 모두 문맥 안에서(밖이면 요청마다 새 고리라 배경 턴이 끊긴다)
        demo, watch = confirmed_with_rain_reconfirm(spec)
        for _ in range(3):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        version = record(demo).trip.itinerary_version
        argv = ["clock", "--session", demo.session]
        code, lines = run(argv, AppClient(plain))
        assert code == 1 and "404" in " ".join(lines)
        code, lines = run(argv + ["--force"], AppClient(plain))
        assert record(demo).trip.itinerary_version == version  # 억지로 보내도 기본 쪽에는 spec 여행이 없다
        assert hm(record(demo).itineraries[version].return_eta) != "17:20"
        code, lines = run(argv, AppClient(spec))
        assert code == 0, lines
        assert hm(record(demo).itineraries[record(demo).trip.itinerary_version].return_eta) == "17:20"
        watch.same()


# --- 요청 밖 배경 작업은 시나리오 값을 읽지 않는다 --------------------------------------------------------------


@pytest.mark.pipeline
def test_nothing_reads_scenario_values_outside_a_request(monkeypatch):
    """통합 서버를 켜고 두 쪽 장면을 돌린 뒤에도 요청 밖(서버 시작 때 만든 배경 작업 등)에서 시나리오 값을 읽은 일이 없다.
    읽으면 기본(216곳) 값을 보게 되어 spec 장면이 틀어질 수 있다. 기록이 실제로 잡히는지도 같이 본다."""
    import time

    from test_places216_scene import CABLE, Screen, hit

    plain, spec = _unified(monkeypatch)
    with plain, spec:  # 두 클라이언트 모두 문맥 안에서(밖이면 요청마다 새 고리라 배경 턴이 끊긴다)
        assert demo_env.outside_reads == []
        screen = Screen(plain)
        screen.add_from_search(hit(screen, "제천", CABLE))
        approved = screen.decide(screen.make_course([CABLE]), "approve")
        screen.depart(approved["itinerary"]["version"])
        session, trip = _trip(spec)
        spec.post("/v1/trips/%s/recommend" % trip, json={
            "request_id": new_id("bg"), "base_version": spec.get("/v1/trips/%s/conditions" % trip).json()["version"]})
        time.sleep(0.5)  # 배경 작업(예열 등)이 돌 틈
        assert demo_env.outside_reads == []
        fixture_name()  # 시험 몸체 = 요청 밖: 기록된다(기록 장치가 살아 있다)
        assert demo_env.outside_reads == ["TRAVEL_FIXTURE"]
        demo_env.outside_reads.clear()
