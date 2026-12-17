"""준비 질문 순서(계약 1.5.3, app/prep.py ORDER): 동행 → 분위기 → 귀가 시각, 세 답이 모이면 바로 추천.
음성 답(nlu/prep_answers.py, 시각 규칙)과 보기 버튼(터치 턴 choice)·PATCH 조건이 같은 원장 값이어야 하고, 질문이 걸려
있을 때만 규칙이 동작한다. 목적지 우선 흐름(목적지 → 도착 시각 → 동행 → 분위기)은 test_destination_voice.py."""

import pytest

from app import main
from test_ask_questions import ask, press
from test_demo_scenario import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_destination_voice import Voice, stored, waiting
from test_mvp_demo import new_id

pytestmark = pytest.mark.pipeline


def at_companions(http):
    """말로 여행 시작(동행 질문이 걸린 상태)."""
    voice = Voice(http)
    reply = voice.start()
    assert (reply.template_id, reply.pending_question.condition_key) == ("ack.start_travel", "companions")
    assert waiting(voice).question_id == "prep:%s:companions" % voice.trip_id
    return voice


def at_mood(http):
    """말로 여행 시작 → 혼자 → (분위기 질문이 걸린 상태)."""
    voice = at_companions(http)
    reply = voice.say("혼자")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_mood", "mood")
    assert waiting(voice).question_id == "prep:%s:mood" % voice.trip_id
    return voice


def at_return(http):
    """… → 혼자 → 여유롭게 → (귀가 시각 질문이 걸린 상태)."""
    voice = at_mood(http)
    reply = voice.say("여유롭게")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_return_by", "return_by")
    return voice


def patch(demo, key, value):
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("pv-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": key, "value": value, "scope": "trip", "source": "touch"}]}).raise_for_status()


def kept(voice, key):
    return {c["key"]: (c["value"], c["scope"]) for c in voice.ledger()["conditions"]}.get(key)


def listed(demo):
    """지금 후보 목록 버전(없으면 None)."""
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id).trip.list_version


# --- 순서: 동행 → 분위기 → 귀가 시각 → 추천 ---------------------------------------------------------------


def test_three_answers_in_order_then_a_recommendation(http):
    voice = at_companions(http)
    reply = voice.say("가족이랑")
    assert (reply.template_id, reply.text) == ("prep.set.ask_mood", "오늘은 어떤 여행이 끌리세요?")
    reply = voice.say("여유롭게")
    assert (reply.template_id, reply.pending_question.question_id) == (
        "prep.set.ask_return_by", "prep:%s:return_by" % voice.trip_id)
    assert listed(voice) is None  # 추천은 마지막 답 뒤로 미룬다
    reply = voice.say("여섯 시까지 돌아와야 해")
    assert (reply.template_id, reply.text) == ("rec.theme", "쉼이 필요한 오늘, 대숲 산책은 어때요?")  # 맨 앞 주제 제목만
    assert reply.pending_question is None and waiting(voice) is None
    assert listed(voice) is not None
    assert (kept(voice, "companions"), kept(voice, "mood"), kept(voice, "return_by")) == (
        ("family", "trip"), ("relaxed", "trip"), ("18:00", "trip"))
    assert "arrive_by" not in stored(voice)[1]  # 이 흐름은 도착 시각을 묻지 않는다


def test_past_return_time_reads_back_instead_of_the_theme_title(http):
    """오늘 이미 지난 귀가 시각(시연 시계 10:00에 오전 9시)이면 주제 제목(rec.theme) 대신 기존 되읽기 문장을 쓴다."""
    voice = at_return(http)
    reply = voice.say("오전 아홉 시까지 돌아와야 해")
    assert reply.template_id.startswith("rec.") and reply.template_id.endswith(".time.past"), reply.template_id
    assert "오전 9시" in reply.text and "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요." in reply.text
    assert reply.pending_question is None and waiting(voice) is None and listed(voice) is not None
    assert kept(voice, "return_by") == ("09:00", "trip")


def test_unlimited_return_answer_also_recommends(http):
    voice = at_return(http)
    reply = voice.say("상관없어")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None and listed(voice) is not None


def test_time_said_without_the_prep_question_does_not_chain(http):
    voice = at_return(http)
    voice.say("여섯 시까지 돌아와야 해")
    reply = voice.say("오후 세 시까지 도착")  # 이미 끝난 준비 질문: 다시 묻지 않는다
    assert reply.pending_question is None and waiting(voice) is None


def test_ambiguous_return_time_keeps_the_flow_through_the_meridiem_question(http):
    """귀가 시각 답이 애매하면(12시: 낮·밤) 되묻고, 그 답 뒤에도 흐름이 이어져 바로 추천한다."""
    voice = at_return(http)
    reply = voice.say("12시까지")
    assert reply.template_id == "ask.time_choice" and reply.pending_question.condition_key == "return_by"
    assert reply.pending_question.question_id == "prep:%s:return_by:meridiem" % voice.trip_id
    reply = voice.say("밤")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None
    assert kept(voice, "return_by") == ("00:00", "trip")


# --- 아는 답은 건너뛴다 / 처음부터 다시는 다시 묻는다 -------------------------------------------------------


def test_known_answers_are_skipped(http):
    voice = at_companions(http)
    patch(voice, "mood", "food")  # 화면에서 분위기를 먼저 골랐다
    reply = voice.say("혼자")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_return_by", "return_by")


def test_all_known_after_the_first_answer_recommends_at_once(http):
    voice = at_companions(http)
    patch(voice, "mood", "food")
    patch(voice, "return_by", "21:00")
    reply = voice.say("혼자")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None and listed(voice) is not None


def test_start_over_asks_known_answers_again(http):
    """POST /ask(key 없음) = 처음부터 다시: 아는 답도 다시 묻고(같은 답이면 그대로) 마지막 답 뒤에 추천한다."""
    voice = at_return(http)
    voice.say("여섯 시까지 돌아와야 해")
    first_list = listed(voice)
    asked = ask(voice).json()["reply"]["pending_question"]
    assert asked["question_id"] == "prep:%s:companions:again" % voice.trip_id
    reply = voice.say("혼자")  # 같은 값: 원장은 그대로, 그래도 다음 질문(분위기)을 묻는다
    assert (reply.template_id, reply.pending_question.question_id) == (
        "prep.set.ask_mood", "prep:%s:mood:again" % voice.trip_id)
    reply = voice.say("맛집")
    assert reply.pending_question.question_id == "prep:%s:return_by:again" % voice.trip_id
    reply = voice.say("아홉 시까지 돌아올게")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None
    assert kept(voice, "mood") == ("food", "trip") and kept(voice, "return_by") == ("21:00", "trip")
    assert listed(voice) != first_list


def test_asking_one_key_continues_with_the_unknown_ones_only(http):
    voice = at_return(http)
    voice.say("여섯 시까지 돌아와야 해")
    asked = ask(voice, "companions").json()["reply"]["pending_question"]
    assert asked["question_id"] == "prep:%s:companions" % voice.trip_id
    reply = voice.say("친구랑")  # 분위기·귀가 시각은 이미 안다: 바로 추천
    assert reply.template_id.startswith("rec.") and kept(voice, "companions") == ("friends", "trip")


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
    voice, screen = at_companions(http), at_companions(http)
    patch(screen, "companions", value)
    reply = voice.say(said)
    assert reply.template_id == "prep.set.ask_mood"
    assert kept(voice, "companions") == kept(screen, "companions") == (value, "trip")


def test_touch_buttons_use_the_same_path_as_voice(http):
    voice, screen = at_mood(http), at_mood(http)
    voice.say("맛집")
    press(screen, "food", waiting(screen).question_id)
    assert kept(screen, "mood") == kept(voice, "mood") == ("food", "trip")
    assert waiting(screen).question_id == waiting(voice).question_id.replace(voice.trip_id, screen.trip_id)


# --- 건너뛰기 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["건너뛰어", "패스", "건너뛰기"])
def test_skip_stores_nothing_and_asks_the_next_question(http, said):
    voice = at_companions(http)
    before = stored(voice)
    reply = voice.say(said)
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.skip.ask_mood", "mood")
    reply = voice.say(said)
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.skip.ask_return_by", "return_by")
    assert stored(voice) == before and kept(voice, "mood") is None and kept(voice, "companions") is None


def test_skip_as_the_last_answer_recommends(http):
    voice = at_companions(http)
    patch(voice, "return_by", "21:00")
    voice.say("혼자")  # 분위기 질문
    reply = voice.say("건너뛰어")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None and kept(voice, "mood") is None


# --- 질문이 걸려 있을 때만 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["혼자 가요", "맛집", "건너뛰어", "친구랑"])
def test_without_a_question_the_phrases_change_nothing(http, said):
    voice = at_return(http)
    voice.say("여섯 시까지 돌아와야 해")
    assert waiting(voice) is None
    before = stored(voice)
    voice.say(said)
    assert stored(voice) == before


def test_companion_phrase_while_mood_is_asked_is_not_taken(http):
    voice = at_mood(http)
    before = stored(voice)
    reply = voice.say("가족이랑")
    assert not reply.template_id.startswith("prep.") and stored(voice) == before
    assert waiting(voice).condition_key == "mood"  # 질문은 그대로


def test_resending_the_same_answer_changes_nothing_twice(http):
    voice = at_mood(http)
    voice.say("맛집")
    version = voice.ledger()["version"]
    voice.say("맛집")  # 귀가 시각 질문이 걸려 있다: 분위기 말은 받지 않는다
    assert voice.ledger()["version"] == version
