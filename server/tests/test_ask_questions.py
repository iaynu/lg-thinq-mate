"""POST /v1/trips/{id}/ask가 준비 질문을 세션에 건다(서버 ③): 버튼으로 시작한 여행도 말로 시작한 여행과 같은 질문
흐름(1.5.3: 동행 → 분위기 → 귀가 시각, 목적지 질문은 목적지 → 도착 시각 → 동행 → 분위기)을 탄다.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다."""

import time

import pytest
from fastapi.testclient import TestClient

from app import main
from test_destination_voice import Voice, stored, waiting
from test_mvp_demo import MORNING, Demo, new_id

pytestmark = pytest.mark.pipeline


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def ask(demo, key=None, request_id=None):
    body = {"request_id": request_id or new_id("aq")}
    if key is not None:
        body["key"] = key
    return demo.http.post("/v1/trips/%s/ask" % demo.trip_id, json=body)


def press(demo, value, question_id):
    """보기 버튼(터치 턴의 choice)."""
    turn_id = new_id("aq-turn")
    demo.http.post("/v1/turns", json={"id": turn_id, "session_id": demo.session, "request_id": new_id("aq-req"),
                                      "input_mode": "touch", "barge_in": False, "choice": value,
                                      "observed": {"question_id": question_id}}).raise_for_status()
    until = time.monotonic() + 5
    while main.core.turn(turn_id).state == "processing" and time.monotonic() < until:
        time.sleep(0.01)
    [reply] = [e.data.reply for e in main.core.bus.history(demo.session)
               if e.type == "turn.state" and e.data.turn_id == turn_id and e.data.state == "speaking"]
    return reply


def session_question(demo):
    return demo.http.get("/v1/sessions/%s" % demo.session).json()["pending_question"]


def test_ask_sets_the_session_question_the_reply_shows(http):
    screen = Demo(http)
    response = ask(screen, "destination")
    assert response.status_code == 200, response.text
    asked = response.json()["reply"]["pending_question"]
    assert asked["question_id"] == "prep:%s:destination" % screen.trip_id
    assert session_question(screen) == asked


def test_button_started_trip_gets_the_same_flow_as_a_voice_start(http):
    screen, voice = Demo(http), Voice(http)
    asked = ask(screen).json()["reply"]["pending_question"]  # key 없음: 처음부터(동행, again 표시)
    voice_reply = voice.start()
    assert asked == voice_reply.pending_question.model_dump(mode="json") | {
        "question_id": "prep:%s:companions:again" % screen.trip_id}

    for demo in (screen, voice):
        assert demo.say("가족이랑").template_id == "prep.set.ask_mood"
        assert demo.say("여유롭게").template_id == "prep.set.ask_return_by"
        assert waiting(demo).condition_key == "return_by"
        assert demo.say("여섯 시까지 돌아와야 해").template_id.startswith("rec.")  # 세 답이 모이면 바로 추천
        assert waiting(demo) is None
    assert stored(screen) == stored(voice)


def test_no_destination_button_on_a_button_started_trip(http):
    screen = Demo(http)
    asked = ask(screen, "destination").json()["reply"]["pending_question"]
    reply = press(screen, "none", asked["question_id"])
    assert reply.template_id == "prep.no_destination.ask_companions"
    assert waiting(screen).question_id == "prep:%s:companions" % screen.trip_id


def test_unlimited_arrival_button_after_ask(http):
    screen = Demo(http)
    asked = ask(screen, "arrive_by").json()["reply"]["pending_question"]
    press(screen, "unlimited", asked["question_id"])
    assert waiting(screen).condition_key == "companions"  # 도착 시각 뒤 동행 질문이 이어진다(귀가 시각은 묻지 않는다)
    [arrive] = [c for c in screen.ledger()["conditions"] if c["key"] == "arrive_by"]
    assert arrive["stated_unlimited"] is True


def test_same_request_id_is_replayed_and_does_not_ask_again(http):
    screen = Demo(http)
    first = ask(screen, "destination", request_id="aq-same")
    ask(screen, "arrive_by")  # 다른 질문으로 바꾼 뒤
    again = ask(screen, "destination", request_id="aq-same")
    assert again.json()["replayed"] is True and again.json()["reply"] == first.json()["reply"]
    assert waiting(screen).condition_key == "arrive_by"  # 재전송은 질문을 다시 걸지 않는다
    with main.core.store.transaction():
        assert main.core.store.get_session(screen.session).question.asked_by != "aq-same"
    reused = ask(screen, "mood", request_id="aq-same")
    assert (reused.status_code, reused.json()["code"]) == (409, "REQUEST_ID_REUSED")


def test_old_question_button_after_a_new_ask_is_not_taken(http):
    """화면이 목적지 질문을 보던 중 다음 질문(arrive_by)이 걸렸다: 늦게 온 [정해진 곳 없어요]는 받지 않는다."""
    screen = Demo(http)
    old = ask(screen, "destination").json()["reply"]["pending_question"]
    ask(screen, "arrive_by")
    before = stored(screen)
    reply = press(screen, "none", old["question_id"])
    assert not reply.template_id.startswith("prep.no_destination")
    assert waiting(screen).condition_key == "arrive_by" and stored(screen) == before


def test_ask_needs_a_running_trip_in_travel_mode(http):
    screen = Demo(http)
    missing = http.post("/v1/trips/no-such-trip/ask", json={"request_id": new_id("aq"), "key": "destination"})
    assert missing.status_code == 404
    http.put("/v1/sessions/%s/mode" % screen.session,
             json={"request_id": new_id("aq-mode"), "mode": "daily"}).raise_for_status()
    outside = ask(screen, "destination")
    assert (outside.status_code, outside.json()["code"]) == (409, "INVALID_STATE")
