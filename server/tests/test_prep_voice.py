"""준비 질문 분위기(mood)·동행(companions)의 음성 답과 도착 시각 뒤 연결(app/prep.py, nlu/prep_answers.py).
버튼(보기 터치·PATCH 조건)과 같은 원장 값이어야 하고, 질문이 걸려 있을 때만 규칙이 동작한다."""

import pytest

from test_ask_questions import press
from test_demo_scenario import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_destination_voice import Voice, stored, waiting
from test_mvp_demo import new_id

pytestmark = pytest.mark.pipeline


def at_mood(http):
    """말로 여행 시작 → 양평 → 열한 시까지 → (분위기 질문이 걸린 상태)."""
    voice = Voice(http)
    voice.start()
    voice.say("양평")
    reply = voice.say("열한 시까지")
    assert (reply.template_id, reply.pending_question.condition_key) == ("cond.applied.time.ask_mood", "mood")
    assert waiting(voice).question_id == "prep:%s:mood" % voice.trip_id
    return voice


def patch(demo, key, value):
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("pv-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": key, "value": value, "scope": "trip", "source": "touch"}]}).raise_for_status()


def kept(voice, key):
    return {c["key"]: (c["value"], c["scope"]) for c in voice.ledger()["conditions"]}.get(key)


# --- 연결: 도착 시각 → 분위기 → 동행 -------------------------------------------------------------------


def test_arrival_answer_is_followed_by_mood_then_companions(http):
    voice = at_mood(http)
    reply = voice.say("여유롭게")
    assert (reply.template_id, reply.pending_question.question_id) == (
        "prep.mood.set.ask_companions", "prep:%s:companions" % voice.trip_id)
    reply = voice.say("가족이랑")
    assert (reply.template_id, reply.pending_question) == ("prep.set", None) and waiting(voice) is None
    assert (kept(voice, "mood"), kept(voice, "companions")) == (("relaxed", "trip"), ("family", "trip"))


def test_no_destination_return_time_is_followed_by_mood_too(http):
    voice = Voice(http)
    voice.start()
    voice.say("정해진 곳 없어")
    reply = voice.say("여섯 시까지 돌아와야 해")
    assert (reply.template_id, reply.pending_question.condition_key) == ("cond.applied.time.ask_mood", "mood")


def test_time_said_without_the_prep_question_does_not_ask_mood(http):
    voice = Voice(http)
    voice.start()
    voice.say("양평")
    voice.say("열한 시까지")
    voice.say("여유롭게")
    voice.say("혼자")
    reply = voice.say("오후 세 시까지 도착")  # 이미 끝난 준비 질문: 다시 묻지 않는다
    assert reply.pending_question is None


# --- 분위기·동행 답 = 버튼과 같은 원장 -------------------------------------------------------------------


@pytest.mark.parametrize("said, value", [("여유롭게", "relaxed"), ("푸근한 곳", "relaxed"), ("맛집", "food"),
                                         ("문화 전시", "culture"), ("풍경", "view"), ("뷰 좋은 곳", "view")])
def test_mood_voice_answer_stores_what_the_button_stores(http, said, value):
    voice, screen = at_mood(http), at_mood(http)
    patch(screen, "mood", value)
    voice.say(said)
    assert kept(voice, "mood") == kept(screen, "mood") == (value, "trip")


@pytest.mark.parametrize("said, value", [("혼자 가요", "solo"), ("친구랑", "friends"), ("가족이랑 같이", "family")])
def test_companions_voice_answer_stores_what_the_button_stores(http, said, value):
    voice, screen = at_mood(http), at_mood(http)
    voice.say("건너뛰어")
    patch(screen, "companions", value)
    reply = voice.say(said)
    assert reply.template_id == "prep.set" and kept(voice, "companions") == kept(screen, "companions") == (value, "trip")


def test_touch_buttons_use_the_same_path_as_voice(http):
    voice, screen = at_mood(http), at_mood(http)
    voice.say("맛집")
    press(screen, "food", waiting(screen).question_id)
    assert kept(screen, "mood") == kept(voice, "mood") == ("food", "trip")
    assert waiting(screen).question_id == waiting(voice).question_id.replace(voice.trip_id, screen.trip_id)


# --- 건너뛰기 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["건너뛰어", "상관없어", "패스", "건너뛰기"])
def test_skip_stores_nothing_and_asks_the_next_question(http, said):
    voice = at_mood(http)
    before = stored(voice)
    reply = voice.say(said)
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.mood.skip.ask_companions", "companions")
    assert stored(voice) == before and kept(voice, "mood") is None
    reply = voice.say(said)
    assert (reply.template_id, reply.pending_question) == ("prep.skip", None)
    assert stored(voice) == before and waiting(voice) is None


# --- 질문이 걸려 있을 때만 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["혼자 가요", "맛집", "건너뛰어", "친구랑"])
def test_without_a_question_the_phrases_change_nothing(http, said):
    voice = Voice(http)
    voice.start()
    voice.say("정해진 곳 없어")  # 준비 질문을 모두 건너뛰어 걸린 질문이 없는 상태로 만든다
    voice.say("여섯 시까지 돌아와야 해")
    voice.say("건너뛰어")
    voice.say("건너뛰어")
    assert waiting(voice) is None
    before = stored(voice)
    voice.say(said)
    assert stored(voice) == before


def test_companion_phrase_while_mood_is_asked_is_not_taken(http):
    voice = at_mood(http)
    before = stored(voice)
    reply = voice.say("혼자 가요")
    assert reply.template_id != "prep.set" and stored(voice) == before
    assert waiting(voice).condition_key == "mood"  # 질문은 그대로


def test_resending_the_same_answer_changes_nothing_twice(http):
    voice = at_mood(http)
    voice.say("맛집")
    version = voice.ledger()["version"]
    voice.say("맛집")  # 동행 질문이 걸려 있다: 분위기 말은 받지 않는다
    assert voice.ledger()["version"] == version
