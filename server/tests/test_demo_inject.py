"""scripts/demo_inject.py(발표 운영용 주입). 실제 서버는 부르지 않는다: 가짜 클라이언트와, 같은 프로세스 안의 앱(TestClient)만."""

import io
import json

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from scripts import demo_inject
from test_spec_flow import confirmed_with_rain_reconfirm, events, proposal, record, say
from test_spec_profile import clean, hm  # noqa: F401 (clean: autouse)

SESSION = "s-ops"


class FakeClient:
    """정해진 응답을 돌려주고 부른 것을 적는다."""

    def __init__(self, mode="travel", trip=True, version=1, visited=3, replayed=False, inject_status=200):
        self.calls = []
        self.mode, self.trip, self.version, self.visited = mode, trip, version, visited
        self.replayed, self.inject_status, self.clock = replayed, inject_status, "2026-12-19T10:30:00+09:00"

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.startswith("/v1/sessions/"):
            return 200, {"session_id": SESSION, "mode": self.mode, "mode_version": 2,
                         "active_trip_id": "trip-1" if self.trip else None}
        if method == "PUT":
            return 200, {"session": {}, "trip": {"id": "trip-1", "itinerary_version": self.version,
                                                 "progress": {"stop_index": self.visited, "at_stop": False}}}
        if method == "GET" and path.startswith("/v1/demo/clock"):
            return 200, {"now": self.clock, "basis_clock": "sim", "frozen": True}
        if method == "POST" and path == "/v1/demo/inject":
            if self.inject_status != 200:
                return self.inject_status, {"detail": {"code": "INVALID_STATE"}}
            if body["kind"] == "clock":
                self.clock = "2026-12-19T%s:00+09:00" % body["params"]["at"]
            return 200, {"request_id": body["request_id"], "kind": body["kind"], "simulated": True,
                         "replayed": self.replayed}
        raise AssertionError((method, path))

    def posted(self):
        return [body for method, path, body in self.calls if method == "POST"]


def run(argv, client):
    out = io.StringIO()
    code = demo_inject.run(argv, client_for=lambda api: client, out=out)
    return code, out.getvalue().splitlines()


def no_client(api):
    raise AssertionError("dry-run은 서버를 부르지 않는다")


def test_dry_run_prints_the_body_with_a_new_request_id_each_time():
    bodies = []
    for kind in ("clock", "clock", "wait"):
        out = io.StringIO()
        assert demo_inject.run([kind, "--session", SESSION, "--dry-run"], client_for=no_client, out=out) == 0
        first = out.getvalue().splitlines()[0]
        assert first.startswith("[dry-run] POST http://127.0.0.1:8000/v1/demo/inject ")
        bodies.append(json.loads(first.split(" ", 3)[3]))
    assert [b["kind"] for b in bodies] == ["clock", "clock", "rest"]
    assert bodies[0]["params"] == {"at": "16:00"} and bodies[2]["params"] == {"wait_min": 25}
    assert all(b["simulated"] is True for b in bodies)
    assert len({b["request_id"] for b in bodies}) == 3


def test_clock_sends_once_with_a_fresh_id_and_prints_before_and_after():
    client = FakeClient()
    code, lines = run(["clock", "--session", SESSION], client)
    assert code == 0 and len(lines) == 2
    assert lines[0] == "[전] clock 모드 travel, 여행 trip-1, 확정 코스 v1, 들른 곳 3/3, 시계 10:30 sim 멈춤"
    [body] = client.posted()
    assert body["kind"] == "clock" and body["params"] == {"at": "16:00"}
    assert lines[1] == "[후] clock request_id=%s replayed false, 시계 16:00 sim 멈춤" % body["request_id"]
    code, _ = run(["clock", "--session", SESSION], client)
    assert code == 0 and len({b["request_id"] for b in client.posted()}) == 2  # 매번 새 request_id


def test_wait_sends_rest_with_wait_min():
    client = FakeClient()
    code, lines = run(["wait", "--session", SESSION, "--wait-min", "25"], client)
    [body] = client.posted()
    assert code == 0 and (body["kind"], body["params"]) == ("rest", {"wait_min": 25})
    assert lines[1].startswith("[후] wait request_id=%s replayed false" % body["request_id"])


@pytest.mark.parametrize("fake,shown", [
    (dict(version=0), "확정 코스 없음, 들른 곳 3/3"),
    (dict(visited=2), "확정 코스 v1, 들른 곳 2/3"),
    (dict(trip=False), "진행 중 여행 없음"),
    (dict(mode="thinq"), "여행 모드가 아님(확인 못 함)"),
])
def test_it_does_not_send_before_the_course_is_confirmed_and_visited(fake, shown):
    client = FakeClient(**fake)
    code, lines = run(["clock", "--session", SESSION], client)
    assert code == 1 and shown in lines[0] and lines[1].startswith("[중지]")
    assert client.posted() == []
    if fake.get("mode") == "thinq":  # 모드가 travel이 아니면 모드 PUT을 부르지 않는다(모드를 바꾸지 않게)
        assert not [c for c in client.calls if c[0] == "PUT"]


def test_force_sends_anyway():
    client = FakeClient(visited=1)
    code, _ = run(["clock", "--session", SESSION, "--force"], client)
    assert code == 0 and len(client.posted()) == 1


def test_replayed_or_refused_is_reported_as_a_failure():
    code, lines = run(["clock", "--session", SESSION], FakeClient(replayed=True))
    assert code == 1 and "replayed true (경고: 처음 보낸 것이 아님)" in lines[1]
    code, lines = run(["clock", "--session", SESSION], FakeClient(inject_status=409))
    assert code == 1 and lines[1].startswith("[후] clock request_id=") and "실패 409" in lines[1]


# --- 같은 프로세스의 앱으로(네트워크 없음) -----------------------------------------------------------------


class AppClient:
    def __init__(self, http):
        self.http = http

    def call(self, method, path, body=None):
        response = self.http.request(method, path, json=body)
        return response.status_code, response.json()


@pytest.mark.pipeline
def test_script_runs_the_spec_scenes_against_the_app(monkeypatch):
    """명세 흐름: 확정 → 세 곳 출발 → 스크립트 clock(16:00, 귀가 17:20) → 카페 제안 → 스크립트 wait(18:15 새 안).
    여행 상태를 읽는 모드 PUT은 아무것도 바꾸지 않는다(모드 버전·mode.changed 그대로)."""
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        demo, watch = confirmed_with_rain_reconfirm(http)
        client = AppClient(http)
        argv = ["--session", demo.session]
        code, lines = run(["clock"] + argv, client)
        assert code == 1 and "들른 곳 0/3" in lines[0]  # 아직 출발 전
        for _ in range(3):
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        mode_version = http.get("/v1/sessions/%s" % demo.session).json()["mode_version"]
        changed = len(events(demo, "mode.changed"))
        code, lines = run(["clock"] + argv, client)
        assert code == 0, lines
        assert lines[0].endswith("확정 코스 v1, 들른 곳 3/3, 시계 10:30 sim 멈춤")
        assert "replayed false, 시계 16:00 sim 멈춤" in lines[1]
        assert http.get("/v1/sessions/%s" % demo.session).json()["mode_version"] == mode_version
        assert len(events(demo, "mode.changed")) == changed
        watch.same()
        version = record(demo).trip.itinerary_version
        assert hm(record(demo).itineraries[version].return_eta) == "17:20"

        offer = say(demo, "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
        first = offer.pending_question.proposal_id
        assert say(demo, "그럼 카페에 들르자.", proposal_id=first).template_id == "clarify.visit_rest"
        code, lines = run(["wait"] + argv, client)
        assert code == 0 and "replayed false" in lines[1]
        assert proposal(first).status == "stale"
        [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.id != first
                    and e.data.proposal.trigger == "rest"]
        assert hm(opened.data.proposal.proposed.return_eta) == "18:15"
        watch.same()

