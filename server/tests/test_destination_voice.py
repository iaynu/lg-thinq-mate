"""목적지 우선 흐름의 음성 쪽(app/prep.py): 목적지 질문 "어디로 가세요?"(POST /ask key=destination)에 장소 이름으로
답하면 버튼 흐름(POST /v1/trips/{id}/destination → POST /ask arrive_by → 시각)과 같은 원장·같은 질문을 만든다.
1.5.3부터 말로 여행을 시작하면 목적지가 아니라 동행 질문을 건다(test_prep_voice.py). 이 파일은 목적지 질문을 걸고 시작한다.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다.
fixture의 목적지는 "양평"이고 장소표에 "가상 강변 산책로"·"가상 강변 카페" 등이 있다."""

import time

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main
from nlu.destinations import destination_answer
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


class Voice(Demo):
    """여행을 버튼으로 만들지 않고 말로 시작하는 화면."""

    def __init__(self, http):
        self.http, self.session, self.trip_id = http, new_id("dv-session"), None

    def turn(self, text, turn_id=None, request_id=None, **observed):
        turn_id = turn_id or new_id("dv-turn")
        body = {"id": turn_id, "session_id": self.session, "request_id": request_id or new_id("dv-req"),
                "input_mode": "voice", "text": text, "barge_in": False, "observed": observed}
        response = self.http.post("/v1/turns", json=body)
        assert response.status_code in (200, 202), response.text
        until = time.monotonic() + 5
        while main.core.turn(turn_id).state == "processing" and time.monotonic() < until:
            time.sleep(0.01)
        replies = [e.data.reply for e in main.core.bus.history(self.session)
                   if e.type == "turn.state" and e.data.turn_id == turn_id and e.data.state == "speaking"]
        return replies[-1], body

    def say(self, text, **observed):
        reply, _ = self.turn(text, **observed)
        return reply

    def start(self):
        reply = self.say("여행 모드")
        self.trip_id = main.core.get_session(self.session).active_trip_id
        return reply

    def start_with_destination(self):
        """말로 시작한 뒤 화면이 목적지 질문을 건다(POST /ask key=destination, 목적지 우선 흐름)."""
        self.start()
        return self.post("/v1/trips/%s/ask" % self.trip_id, key="destination")["reply"]


def ask(demo, key):
    return demo.post("/v1/trips/%s/ask" % demo.trip_id, key=key)["reply"]["pending_question"]


def stored(demo):
    """원장에서 비교할 값(출처와 기록 시각은 화면과 말이 다르다)."""
    ledger = demo.ledger()
    return ledger["version"], {c["key"]: (c["value"], c["scope"]) for c in ledger["conditions"]}


def waiting(demo):
    return main.core.get_session(demo.session).pending_question


def question(reply):
    return reply.pending_question.model_dump(mode="json") if reply.pending_question else None


# --- 시작 → 목적지 → 도착 시각 -------------------------------------------------------------------


def test_starting_by_voice_asks_companions_first_like_the_button(http):
    """1.5.3: 말로 시작하면 목적지 없이 첫 준비 질문(동행)을 건다. 버튼 POST /ask key=companions와 같은 질문이다."""
    voice = Voice(http)
    reply = voice.start()
    assert (reply.template_id, reply.text) == ("ack.start_travel", "누구와 함께 가세요?")  # 확정 시연 대본 01
    assert question(reply) == ask(voice, "companions")  # 같은 question_id(prep:<여행ID>:companions)·보기
    assert waiting(voice).question_id == "prep:%s:companions" % voice.trip_id


def test_destination_question_is_still_asked_by_the_button(http):
    voice = Voice(http)
    reply = voice.start_with_destination()
    assert (reply["template_id"], reply["text"]) == ("ask.prep.destination", "어디로 가세요?")
    assert waiting(voice).question_id == "prep:%s:destination" % voice.trip_id


def test_place_answer_stores_the_same_destination_and_asks_arrival_like_the_button(http):
    screen, voice = Demo(http), Voice(http)
    screen_result = screen.http.post("/v1/trips/%s/destination" % screen.trip_id, json={
        "request_id": new_id("dv-dest"), "base_version": screen.ledger()["version"], "query": "양평"})
    assert screen_result.json()["status"] == "set"
    voice.start_with_destination()

    reply = voice.say("양평")
    assert (reply.template_id, reply.text) == ("dest.set.ask_arrive", "양평, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?")
    assert stored(voice) == stored(screen)
    assert question(reply) == ask(voice, "arrive_by")
    assert waiting(voice).condition_key == "arrive_by"


@pytest.mark.parametrize("said", ["양평으로 가자", "양평 가 줘", "양평이요", "양평요."])
def test_place_answer_shapes(http, said):
    voice = Voice(http)
    voice.start_with_destination()
    assert voice.say(said).template_id == "dest.set.ask_arrive"
    assert stored(voice)[1]["destination"][0]["name"] == "양평"


@pytest.mark.parametrize("said, value", [("3시까지", "15:00"), ("오후 두 시", "14:00"), ("오후 2시까지 도착", "14:00")])
def test_arrival_time_answer_is_stored_like_the_button(http, said, value):
    screen, voice = Demo(http), Voice(http)
    voice.start_with_destination()
    voice.say("양평")
    reply = voice.say(said)
    assert reply.pending_question.condition_key == "companions" and "도착" in reply.text  # 도착 시각 뒤 동행 질문이 이어진다
    screen.post("/v1/trips/%s/destination" % screen.trip_id, base_version=screen.ledger()["version"], query="양평")
    screen.http.patch("/v1/trips/%s/conditions" % screen.trip_id, json={
        "request_id": new_id("dv-cond"), "base_version": screen.ledger()["version"],
        "set": [{"key": "arrive_by", "value": value, "scope": "trip", "source": "touch"}]}).raise_for_status()
    assert stored(voice) == stored(screen)
    assert waiting(voice).condition_key == "companions"


def test_a_time_already_passed_today_is_the_next_one(http):
    """날짜 없는 시각은 지금(10:00) 이후 처음 오는 그 시각이다: "9시"는 오늘 밤 9시."""
    voice = Voice(http)
    voice.start_with_destination()
    voice.say("양평")
    voice.say("9시까지")
    assert stored(voice)[1]["arrive_by"][0] == "21:00"


def test_no_destination_goes_to_the_companions_question_and_stores_nothing(http):
    voice = Voice(http)
    voice.start_with_destination()
    before = stored(voice)
    reply = voice.say("정해진 곳 없어")
    assert (reply.template_id, reply.text) == ("prep.no_destination.ask_companions",
                                               "알겠어요. 목적지 없이 둘러볼게요. 누구와 함께 가세요?")
    assert question(reply) == ask(voice, "companions")
    assert stored(voice) == before
    # 보기 버튼 "정해진 곳 없어요"(choice none)도 같은 결과다
    other = Voice(http)
    other.start_with_destination()
    asked = waiting(other)
    turn_id = new_id("dv-turn")
    other.http.post("/v1/turns", json={"id": turn_id, "session_id": other.session, "request_id": new_id("dv-req"),
                                       "input_mode": "touch", "barge_in": False, "choice": "none",
                                       "observed": {"question_id": asked.question_id}}).raise_for_status()
    until = time.monotonic() + 5
    while main.core.turn(turn_id).state == "processing" and time.monotonic() < until:
        time.sleep(0.01)
    assert waiting(other).question_id == "prep:%s:companions" % other.trip_id
    assert stored(other) == stored(voice)


def test_just_recommend_follows_the_existing_no_destination_recommend(http):
    voice = Voice(http)
    voice.start_with_destination()
    reply = voice.say("그냥 추천해줘")
    assert reply.template_id.startswith("rec.") and "destination" not in stored(voice)[1]


# --- 되묻기 ----------------------------------------------------------------------------------


def test_unknown_place_asks_again_and_keeps_the_question(http):
    voice = Voice(http)
    voice.start_with_destination()
    asked = waiting(voice)
    reply = voice.say("제주도")
    assert reply.template_id == "dest.not_found"
    assert waiting(voice) == asked and "destination" not in stored(voice)[1]
    assert voice.say("양평").template_id == "dest.set.ask_arrive"  # 다시 말하면 된다


def test_ambiguous_place_asks_which_one(http):
    voice = Voice(http)
    voice.start_with_destination()
    asked = waiting(voice)
    reply = voice.say("강변")
    assert reply.template_id == "dest.which"
    assert "가상 강변 산책로" in reply.text and "가상 강변 카페" in reply.text
    assert waiting(voice) == asked and "destination" not in stored(voice)[1]
    assert voice.say("가상 강변 카페").template_id == "dest.set.ask_arrive"
    assert stored(voice)[1]["destination"][0]["name"] == "가상 강변 카페"


# --- 재전송 ----------------------------------------------------------------------------------


def test_the_same_turn_sent_again_gives_the_same_result(http):
    voice = Voice(http)
    voice.start_with_destination()
    first, body = voice.turn("양평")
    after = stored(voice)
    again = voice.http.post("/v1/turns", json=body)
    assert again.status_code in (200, 202) and again.json()["id"] == body["id"]
    assert stored(voice) == after  # 원장 버전이 다시 오르지 않는다
    assert waiting(voice).condition_key == "arrive_by"
    replies = [e for e in main.core.bus.history(voice.session)
               if e.type == "turn.state" and e.data.turn_id == body["id"] and e.data.state == "speaking"]
    assert len(replies) == 1 and replies[0].data.reply == first


def test_voice_start_sent_again_starts_one_trip(http):
    voice = Voice(http)
    _, body = voice.turn("여행 모드")
    voice.http.post("/v1/turns", json=body).raise_for_status()
    trips = main.core.store.trips_for_session(voice.session)
    assert len(trips) == 1
    assert waiting(voice).question_id == "prep:%s:companions" % trips[0].trip.id


# --- 말 규칙 ---------------------------------------------------------------------------------

DEST_Q = s.PendingQuestion(question_id="prep:t:destination", kind="destination")


@pytest.mark.parametrize("text, expected", [
    ("양평", (s.IntentType.SET_DESTINATION, {"place": "양평"})),
    ("양평 두물머리로 가자", (s.IntentType.SET_DESTINATION, {"place": "양평 두물머리"})),
    ("아직 안 정했어", (s.IntentType.ANSWER, {"value": "none"})),
    ("그냥 추천해줘", (s.IntentType.RECOMMEND, {})),
    ("응", None), ("아니", None), ("양평 말고", None), ("거기", None), ("어디가 좋아?", None),
    ("양평 3시까지", None),  # 시각이 함께 있으면 규칙으로 나누지 않는다(LLM)
])
def test_destination_answer_rule(text, expected):
    assert destination_answer(text, DEST_Q) == expected


def test_the_rule_only_answers_the_destination_question():
    assert destination_answer("양평", None) is None
    assert destination_answer("양평", s.PendingQuestion(question_id="q", kind="more_candidates")) is None


def test_a_place_after_the_question_moved_on_is_not_a_destination_answer(http):
    """목적지 질문이 귀가 질문으로 넘어간 뒤의 늦은 장소 이름은 목적지로 저장하지 않는다(질문은 하나만 걸린다)."""
    voice = Voice(http)
    voice.start_with_destination()
    voice.say("정해진 곳 없어")
    reply = voice.say("양평")
    assert reply.template_id != "dest.set.ask_arrive" and "destination" not in stored(voice)[1]
