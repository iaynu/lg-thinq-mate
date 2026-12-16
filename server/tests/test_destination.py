"""목적지 저장(여행 문맥 안에서만 찾기): REST와 말이 같은 core 연산으로 원장에 한 번에 반영한다.

STUB_MODE=m3,m7(실제 엔진, fixture 데이터). 목적지를 말하는 문장은 규칙에 없어 LLM 결과만 대신 넣는다."""

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
from app import main
from test_mvp_demo import MORNING, Demo, new_id


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def put(demo, base_version=None, request_id=None, **body):
    body.setdefault("query", "양평")
    if body["query"] is None:
        del body["query"]
    return demo.http.post("/v1/trips/%s/destination" % demo.trip_id, json={
        "request_id": request_id or new_id("dest"),
        "base_version": demo.ledger()["version"] if base_version is None else base_version, **body})


def recommend(demo):
    return demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])


def stored(demo):
    """원장에서 비교할 값(출처와 기록 시각은 화면과 말이 다르다)."""
    ledger = demo.ledger()
    return ledger["version"], {c["key"]: (c["value"], c["scope"]) for c in ledger["conditions"]}


def heard_as(monkeypatch, **slots):
    async def understand(text, ctx):
        return s.Intent(type=s.IntentType.SET_DESTINATION, slots=slots, confidence=0.95, source="llm")

    monkeypatch.setattr(stubs.load("m2"), "understand", understand)


ARRIVE = {"key": "arrive_by", "value": "15:00", "scope": "trip", "source": "touch"}


@pytest.mark.pipeline
def test_screen_and_voice_store_the_same_ledger(http, monkeypatch):
    screen, voice = Demo(http), Demo(http)
    result = s.DestinationResult.model_validate(put(screen, set=[ARRIVE]).json())
    assert (result.status, result.destination.name, result.destination.area) == ("set", "양평", "both")
    assert result.ledger.version == 2  # 목적지와 함께 보낸 조건은 버전을 한 번만 올린다

    heard_as(monkeypatch, place="양평", conditions=[{"key": "arrive_by", "value": "3:00", "meridiem": "none"}])
    reply = voice.say("양평에 세 시까지 갈래")
    assert (reply.template_id, reply.text) == (
        "dest.set.time", "도착은 오후 3시까지로 할게요. 양평, 목적지로 저장했어요.")
    assert stored(screen) == stored(voice) and stored(voice)[0] == 2
    assert voice.say("양평에 세 시까지 갈래").template_id == "ack.already_set"
    assert stored(voice)[0] == 2


def test_recommendation_switches_from_themes_to_a_plain_list_after_the_destination(http):
    """목적지가 없으면 둘러보기 묶음 목록(themes), 목적지를 정하면 묶음 없는 목록(최대 5곳)이다."""
    demo = Demo(http)
    roaming = recommend(demo)
    assert roaming["themes"] and all(c["theme"] in roaming["themes"] for c in roaming["candidates"])
    assert put(demo).json()["status"] == "set"
    listed = recommend(demo)
    assert listed["themes"] is None and all(c["theme"] is None for c in listed["candidates"])
    assert 2 < len(listed["candidates"]) <= 5


@pytest.mark.parametrize("query", ["부산", "", "  ", "가", "양", "가상"])
def test_unknown_short_or_vague_query_stores_nothing(http, query):
    demo = Demo(http)
    response = put(demo, query=query, set=[ARRIVE])
    assert (response.json()["status"], response.json()["destination"]) == ("not_found", None)
    assert stored(demo) == (1, {})


@pytest.mark.parametrize("body, name", [
    ({"query": "가상 전시관"}, "가상 전시관"), ({"query": "가상전시관"}, "가상 전시관"), ({"query": "양평 근처"}, "양평"),
    ({"query": None, "place_id": "fx-cafe"}, "가상 강변 카페"), ({"query": None, "place_id": "fx-caf"}, None),
])
def test_how_a_place_is_matched(http, body, name):
    destination = put(Demo(http), **body).json()["destination"]
    assert (destination and destination["name"]) == name


@pytest.mark.pipeline
def test_voice_not_found_says_so_and_stores_nothing(http, monkeypatch):
    demo = Demo(http)
    heard_as(monkeypatch, place="부산", conditions=[{"key": "arrive_by", "value": "3:00", "meridiem": "none"}])
    reply = demo.say("부산에 세 시까지 갈래")
    assert reply.template_id == "dest.not_found" and "저장하지 않았어요" in reply.text
    assert stored(demo) == (1, {})


@pytest.mark.pipeline
@pytest.mark.parametrize("conditions, template_id", [
    ([{"key": "arrive_by", "value": "10:20", "meridiem": "none"}], "clarify.time_choice"),       # 20분 뒤인지 밤인지
    ([{"key": "arrive_by", "value": "12:00", "meridiem": "none"}], "clarify.time_choice.noon"),
    ([{"key": "arrive_by", "value": "5:00", "meridiem": "pm"}, {"key": "return_by", "value": "4:00", "meridiem": "pm"}],
     "cond.time_order"),
    ([{"key": "arrive_by", "value": "15:00"}], "clarify.unknown"),                               # meridiem이 없다
])
def test_a_time_said_with_the_place_follows_the_time_rules(http, monkeypatch, conditions, template_id):
    """함께 말한 시각을 정할 수 없으면 목적지까지 아무것도 저장하지 않는다."""
    demo = Demo(http)
    heard_as(monkeypatch, place="양평", conditions=conditions)
    assert demo.say("양평에 갈래").template_id == template_id
    assert stored(demo) == (1, {})


def test_same_request_is_replayed_and_an_old_version_is_refused(http):
    demo = Demo(http)
    first = put(demo, request_id="dest-same", base_version=1)
    again = put(demo, request_id="dest-same", base_version=1)
    assert (first.json()["replayed"], again.json()["replayed"]) == (False, True)
    assert stored(demo)[0] == 2
    old = put(demo, base_version=1, query="가상 전시관")
    assert (old.status_code, old.json()["code"], old.json()["current_version"]) == (409, "STALE_VERSION", 2)
    assert stored(demo)[1]["destination"][0]["name"] == "양평"


@pytest.mark.parametrize("by_voice", [False, pytest.param(True, marks=pytest.mark.pipeline)])
def test_open_proposal_and_old_list_are_closed(http, monkeypatch, by_voice):
    demo = Demo(http)
    listed = recommend(demo)
    draft = demo.draft([listed["candidates"][0]["id"]], listed["list_version"])
    if by_voice:
        heard_as(monkeypatch, place="양평", area="on_route")
        assert demo.say("양평 가는 길로").template_id == "dest.set.closed"
        assert stored(demo)[1]["destination"][0]["area"] == "on_route"
    else:
        assert put(demo).json()["status"] == "set"
    assert demo.proposal_status(draft["id"]) == "stale"
    response = demo.http.post("/v1/itineraries", json={
        "request_id": new_id("dest"), "trip_id": demo.trip_id, "candidate_ids": [listed["candidates"][0]["id"]],
        "list_version": listed["list_version"]})
    assert response.json()["code"] == "STALE_VERSION"  # 저장 뒤 자동 추천은 하지 않는다
