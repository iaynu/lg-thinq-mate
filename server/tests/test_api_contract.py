"""4-4 API 계약 테스트: 모든 엔드포인트의 응답 스키마, contract_version 헤더, 오류 형식, WS, MetricEvent."""

import json

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import TypeAdapter
from starlette.websockets import WebSocketDisconnect

import schemas as s
from app import ws
from app.errors import HTTP_STATUS, ApiError
from app.events import bus
from app.main import app, state
from app.metrics import store

client = TestClient(app)

REQ = {"request_id": "req-1"}
VERSIONED = {"request_id": "req-1", "base_version": 3}
# 상태가 있는 API는 world()가 만든 여행에 맞춘 값이 필요하다. 확정 일정 2개 + 열린 변경안 1개.
W_CONDITION = {"request_id": "req-1", "base_version": 1}
W_ITINERARY = {"request_id": "req-1", "base_version": 2}
TURN = {
    "id": "turn-1", "session_id": "s1", "request_id": "req-1", "input_mode": "voice",
    "text": "카페 말고 전시로", "barge_in": False,
}
LOGS = {"batch_id": "b1", "session_id": "s1", "events": [{"name": "mate:wake", "t_device": 1}]}

# (메서드, 라우트 경로, 요청 인자, 상태 코드, 응답 모델)
CASES = [
    ("POST", "/v1/contents", {"files": {"file": ("a.mp4", b"x")}, "data": REQ}, 200, s.SavedContent),
    ("GET", "/v1/contents/{content_id}", {}, 200, s.SavedContent),
    ("GET", "/v1/places", {}, 200, s.PlaceList),
    ("GET", "/v1/places/search", {"params": {"q": "경주"}}, 200, s.PlaceSearchResult),
    ("POST", "/v1/places/{place_id}/confirm", {"json": {**REQ, "decision": "confirm"}}, 200, s.ExtractedPlace),
    ("DELETE", "/v1/places/{place_id}", {}, 204, None),
    ("POST", "/v1/trips", {"json": {**REQ, "session_id": "s-new"}}, 200, s.Trip),
    ("GET", "/v1/trips/{trip_id}/conditions", {}, 200, s.ConditionLedger),
    ("PATCH", "/v1/trips/{trip_id}/conditions", {"json": W_CONDITION}, 200, s.ConditionLedger),
    ("POST", "/v1/trips/{trip_id}/recommend", {"json": W_CONDITION}, 200, s.RecommendResponse),
    # 계약 1.4: 아직 고정 응답(동작 연결은 후속 PR)
    ("GET", "/v1/sessions/{session_id}", {}, 200, s.SessionState),
    ("GET", "/v1/sessions/{session_id}/snapshot", {}, 200, s.SessionSnapshot),
    ("PUT", "/v1/sessions/{session_id}/mode", {"json": {**REQ, "mode": "daily"}}, 200, s.ModeChangeResult),
    ("POST", "/v1/trips/{trip_id}/destination", {"json": {**W_CONDITION, "query": "양평"}}, 200, s.DestinationResult),
    # 계약 1.5(고정 응답)
    ("POST", "/v1/trips/{trip_id}/ask", {"json": {**REQ, "key": "companions"}}, 200, s.AskResult),
    ("POST", "/v1/proposals/{proposal_id}/revise", {"json": {**W_ITINERARY, "op": "reorder"}}, 200, s.ProposalResult),
    ("POST", "/v1/trips/{trip_id}/depart", {"json": REQ}, 200, s.Trip),
    ("POST", "/v1/itineraries",
     {"json": {**REQ, "trip_id": "{trip_id}", "candidate_ids": ["candidate-stub-1"], "list_version": 1}},
     200, s.ProposalResult),
    ("POST", "/v1/itineraries/{itinerary_id}/approve",
     {"json": {**W_ITINERARY, "proposal_id": "{proposal_id}", "input_mode": "touch"}}, 200, s.DecisionResult),
    ("POST", "/v1/proposals/{proposal_id}/decision",
     {"json": {**W_ITINERARY, "decision": "hold", "input_mode": "voice"}}, 200, s.DecisionResult),
    ("POST", "/v1/trips/{trip_id}/revert", {"json": W_ITINERARY}, 200, s.ProposalResult),
    ("POST", "/v1/trips/{trip_id}/end", {"json": REQ}, 200, s.TripSummary),
    ("POST", "/v1/turns", {"json": TURN}, 202, s.Turn),
    ("POST", "/v1/turns/{turn_id}/cancel", {"json": {"reason": "barge_in"}}, 200, s.Turn),
    ("POST", "/v1/eval/text-turn",
     {"json": {**REQ, "session_id": "s1", "text": "추천해 줘"}}, 200, s.TurnResult),
    ("POST", "/v1/demo/inject", {"json": {**REQ, "kind": "rain"}}, 200, s.DemoInjectResult),
    ("GET", "/v1/demo/clock", {"params": {"session_id": "s-1"}}, 200, s.DemoClock),
    ("POST", "/v1/memory", {"json": {**REQ, "kind": "explicit", "content": "조용한 곳"}}, 200, s.MemoryItem),
    ("GET", "/v1/memory", {}, 200, s.MemoryList),
    ("PATCH", "/v1/memory/{memory_id}", {"json": {**REQ, "content": "수정"}}, 200, s.MemoryItem),
    ("DELETE", "/v1/memory/{memory_id}", {}, 200, s.MemoryItem),
    ("GET", "/v1/metrics/events", {}, 200, s.MetricEventList),
    ("GET", "/v1/metrics/summary", {}, 200, s.MetricsSummary),
    ("POST", "/v1/metrics/device-logs", {"json": LOGS}, 200, s.DeviceLogAck),
    # 계약 1.5.2: 서버 STT 주소(구현 전에는 늘 failed + STT_FAILED)
    ("POST", "/v1/sessions/{session_id}/stt",
     {"content": b"RIFF....WAVE", "headers": {"Content-Type": "audio/wav"}}, 200, s.SttResult),
]
# 선언만 하고 아직 늘 404인 주소(1.5.2). tests/test_contract_152.py가 본다.
NOT_YET = [("GET", "/v1/speech/{speech_id}"),
           # 주행 시연 전용(계약 밖, openapi에도 싣지 않는다)
           ("POST", "/v1/trips/{trip_id}/preview"), ("PUT", "/v1/demo/origin")]


def world():
    """여행 1개: 조건 원장 v1, 후보 목록 v1, 확정 일정 v2, 열린 변경안 1개, 진행 중 턴 1개."""
    post = client.post
    trip = post("/v1/trips", json={"request_id": "w-trip", "session_id": "s1"}).json()
    trip_id = trip["id"]
    post("/v1/trips/" + trip_id + "/recommend", json={"request_id": "w-rec", "base_version": 1})
    proposal_id = None
    for n in range(3):
        proposal_id = post("/v1/itineraries", json={
            "request_id": "w-plan-%d" % n, "trip_id": trip_id,
            "candidate_ids": ["candidate-stub-1"], "list_version": 1,
        }).json()["proposal"]["id"]
        if n < 2:
            post("/v1/proposals/" + proposal_id + "/decision", json={
                "request_id": "w-ok-%d" % n, "base_version": n, "decision": "approve", "input_mode": "touch",
            }).raise_for_status()
    post("/v1/turns", json={**TURN, "id": "w-turn", "request_id": "w-turn"}).raise_for_status()
    store.clear()
    return {
        "trip_id": trip_id, "itinerary_id": trip["itinerary_id"],
        "proposal_id": proposal_id, "turn_id": "w-turn",
    }


def fill(value, ids):
    if isinstance(value, str):
        for key, real in ids.items():
            value = value.replace("{" + key + "}", real)
        return value
    if isinstance(value, dict):
        return {k: fill(v, ids) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, ids) for v in value]
    return value


def url(path, ids=None):
    return fill(path, ids or {}).replace("{", "").replace("}", "")


def check_headers(response):
    assert response.headers["contract_version"] == s.CONTRACT_VERSION


def check_error(response, code):
    check_headers(response)
    assert response.status_code == HTTP_STATUS[code]
    error = s.ErrorResponse.model_validate(response.json())
    assert error.code == code
    return error


@pytest.fixture(autouse=True)
def clean_metrics():
    state.clear()
    bus.clear()
    store.clear()


@pytest.mark.parametrize(
    "method,path,kwargs,status,model", CASES, ids=[c[0] + " " + c[1] for c in CASES]
)
def test_endpoint_matches_schema(method, path, kwargs, status, model):
    ids = world()
    if "json" in kwargs:
        kwargs = {**kwargs, "json": fill(kwargs["json"], ids)}
    response = client.request(method, url(path, ids), **kwargs)
    assert response.status_code == status, response.text
    check_headers(response)
    if model is None:
        assert response.content == b""
    else:
        model.model_validate(response.json())

    # world()의 처리 중 턴 때문에 POST /v1/turns는 turn_without_supersedes 지표도 남긴다.
    [event] = [e for e in store.all() if e.type == "api_call"]
    assert (event.type, event.result) == ("api_call", "ok")
    assert event.payload["method"] == method
    assert event.payload["path"] == path


def test_every_route_is_covered_and_declares_its_model():
    routes = {
        (method, route.path): route.response_model
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    assert routes == {**{(method, path): model for method, path, _, _, model in CASES},
                      **{(method, path): None for method, path in NOT_YET},
                      ("POST", "/v1/demo/adjusted-course"): s.ProposalResult}


def test_openapi_uses_error_response_for_errors():
    document = client.get("/openapi.json")
    check_headers(document)
    responses = document.json()["paths"]["/v1/turns"]["post"]["responses"]
    schema = responses["422"]["content"]["application/json"]["schema"]
    assert schema["$ref"].endswith("/ErrorResponse")
    assert "202" in responses


def test_request_values_are_echoed():
    turn = client.post("/v1/turns", json=TURN).json()
    assert (turn["id"], turn["session_id"], turn["state"]) == ("turn-1", "s1", "processing")

    ids = world()
    approved = client.post(
        "/v1/proposals/" + ids["proposal_id"] + "/decision",
        json={**W_ITINERARY, "request_id": "req-2", "decision": "approve", "input_mode": "touch"},
    ).json()
    assert approved["proposal"]["id"] == ids["proposal_id"]
    assert approved["proposal"]["status"] == "approved"
    assert approved["itinerary"]["status"] == "confirmed"
    assert approved["itinerary"]["version"] == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"json": {"session_id": "s1"}},
        {"content": b"{", "headers": {"content-type": "application/json"}},
    ],
    ids=["missing_field", "broken_json"],
)
def test_validation_error(kwargs):
    check_error(client.post("/v1/trips", **kwargs), s.ErrorCode.VALIDATION_ERROR)
    [event] = store.all()
    assert event.result == "fail"
    assert event.payload["error_code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    "kwargs,field",
    [
        ({"files": {"file": ("a.mp4", b"x")}, "data": {"title": "t"}}, "request_id"),
        ({"data": REQ}, "file"),
        ({"files": {"file": ("a.mp4", b"x")}, "data": {**REQ, "extra": "1"}}, "extra"),
        (
            {"files": {"file": ("a.mp4", b"x"), "other": ("b.mp4", b"y")}, "data": REQ},
            "other",
        ),
    ],
    ids=["missing_request_id", "missing_file", "unknown_field", "unknown_file_part"],
)
def test_content_upload_validation(kwargs, field):
    error = check_error(client.post("/v1/contents", **kwargs), s.ErrorCode.VALIDATION_ERROR)
    assert "body.{}:".format(field) in error.message


def test_validation_error_keeps_request_id():
    error = check_error(client.post("/v1/trips", json=REQ), s.ErrorCode.VALIDATION_ERROR)
    assert error.request_id == "req-1"


@pytest.mark.parametrize("method,path", [("GET", "/v1/nope"), ("PUT", "/v1/trips")])
def test_unknown_route_or_method(method, path):
    check_error(client.request(method, path), s.ErrorCode.NOT_FOUND)


def test_every_error_code_has_a_status_except_shortage():
    assert set(s.ErrorCode) - set(HTTP_STATUS) == {s.ErrorCode.INSUFFICIENT_CANDIDATES}


@pytest.mark.parametrize(
    "error,code",
    [
        (ApiError(s.ErrorCode.STALE_VERSION, "old", current_version=7), s.ErrorCode.STALE_VERSION),
        (RuntimeError("secret detail"), s.ErrorCode.INTERNAL),
    ],
    ids=["api_error", "unhandled"],
)
def test_raised_errors(monkeypatch, error, code):
    def boom():
        raise error

    monkeypatch.setattr(store, "all", boom)
    response = client.get("/v1/metrics/events")
    body = check_error(response, code)
    assert "secret" not in response.text
    if code == s.ErrorCode.STALE_VERSION:
        assert body.current_version == 7


def test_metric_event_carries_request_fields():
    client.post("/v1/turns", json=TURN)
    client.get("/v1/memory")
    client.post("/v1/demo/inject", json={**REQ, "kind": "rain"})
    turn, memory, inject = store.all()
    assert (turn.session_id, turn.request_id, turn.input_mode) == ("s1", "req-1", "voice")
    assert memory.session_id == "unknown" and memory.payload["input_mode_assumed"] is True
    assert inject.simulated is True and turn.simulated is False


def receive_all(socket, count):
    events = TypeAdapter(s.WsEvent)
    return [events.validate_json(socket.receive_text()) for _ in range(count)]


def recording_lines(name):
    return (ws.FIXTURES_DIR / "ws" / (name + ".jsonl")).read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("name", ws.recordings())
def test_ws_replay(name):
    count = len(recording_lines(name))
    address = "/v1/ws?session_id=ws-" + name + "&replay=" + name
    with client.websocket_connect(address) as socket:
        assert (b"contract_version", s.CONTRACT_VERSION.encode()) in socket.extra_headers
        first = receive_all(socket, count)
    with client.websocket_connect(address) as socket:
        second = receive_all(socket, count)
    assert [e.seq for e in first + second] == list(range(1, count * 2 + 1))
    assert {e.session_id for e in first} == {"ws-" + name}
    assert [e.session_id for e in store.all()] == ["ws-" + name] * 2


def test_demo_recording_covers_every_event_type():
    types = {json.loads(line)["type"] for line in recording_lines("demo02")}
    union = s.WsEvent.__origin__.__args__
    assert types == {c.model_fields["type"].annotation.__args__[0] for c in union}


@pytest.mark.parametrize(
    "query", ["", "?session_id=s1&replay=../api", "?session_id=s1&interval_ms=x"]
)
def test_ws_rejects_bad_query(query):
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/v1/ws" + query):
            pass
    assert closed.value.code == 1008


def test_cancel_of_unknown_turn_is_accepted_without_body():
    response = client.post("/v1/turns/not-yet/cancel", json={"reason": "barge_in"})
    assert response.status_code == 202 and response.content == b""
    check_headers(response)
    responses = client.get("/openapi.json").json()["paths"]["/v1/turns/{turn_id}/cancel"]["post"]["responses"]
    assert "202" in responses and "content" not in responses["202"]
    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/Turn")
