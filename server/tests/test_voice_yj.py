"""YJ 시험에서 안 통한 말 4건(docs/iaynu/uiux-voice-changelog.md 5-1). 규칙만 본다. 실제 LLM·외부 호출은 없다.

1. 분위기 질문에 "바다 보고 싶어요"·"바다와 자연": 질문이 걸려 있으면 view로 저장된다. 질문 없이 말하면 조건이 아니다
   (화면이 질문을 서버에 열어 주는 일은 #201).
2. "C 코스로 할게요": A·B·C 묶음은 화면(web/demo/ride.js compare)만 안다. 규칙이 아니다(보류, 지금 동작을 고정한다).
3. "9시 전에 돌아오게 바꿔줘": 귀가 시각 변경으로 읽는다.
4. "좋아, 이대로 출발하자": 주인 결정(2026-12-21)으로 걸린 승인 질문의 승인 답이다. 확정본 없는 첫 초안이고 열린 변경안이
   그 하나뿐일 때만 승인으로 남는다(파이프라인 되묻기, 범위 안·밖 시험은 tests/test_approve_as_is.py).
"""

import asyncio

import pytest

import schemas as s
from nlu import openai_client, understand
from test_demo_scenario import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_prep_voice import at_mood, at_return, kept
from test_destination_voice import waiting


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv(openai_client.KEY_ENV, raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def run(text, pending=None, proposals=()):
    ctx = s.UnderstandContext(session_id="s", trip_id="t", pending_question=pending, open_proposals=list(proposals))
    return asyncio.run(understand(text, ctx))


# --- 1. 분위기 질문의 "바다" ---------------------------------------------------------------


@pytest.mark.pipeline
@pytest.mark.parametrize("said", ["바다 보고 싶어요", "바다와 자연", "바다 보고 싶어", "바다와 자연으로"])
def test_sea_answer_to_the_mood_question_is_stored_as_view(http, said):
    voice = at_mood(http)
    reply = voice.say(said)
    assert reply.template_id == "prep.set.ask_return_by"
    assert kept(voice, "mood") == ("view", "trip")


@pytest.mark.parametrize("said", ["바다 보고 싶어요", "바다와 자연"])
def test_sea_without_the_mood_question_is_not_a_condition(said):
    intent = run(said)
    assert intent.type == s.IntentType.UNKNOWN and intent.source != "rule"


# --- 2. 코스 글자(보류) ----------------------------------------------------------------------


@pytest.mark.parametrize("said", ["C 코스로 할게요", "A 코스로 할게요", "B 코스로 갈래"])
def test_course_letters_are_not_a_server_rule(said):
    """A·B·C는 화면이 묶은 이름이고 서버 문맥(UnderstandContext)에는 없다. 아무 곳이나 고르지 않는다."""
    intent = run(said)
    assert intent.type == s.IntentType.UNKNOWN and intent.slots == {}


# --- 3. 귀가 시각 바꾸기 ---------------------------------------------------------------------


@pytest.mark.parametrize("said,value,meridiem", [
    ("9시 전에 돌아오게 바꿔줘", "9:00", "none"), ("밤 9시 전에 돌아오게 바꿔줘", "9:00", "pm"),
    ("9시까지 돌아오게 바꿔 주세요", "9:00", "none"), ("귀가 시간 9시로 바꿔", "9:00", "none"),
    ("9시 전에 돌아오게 변경해줘", "9:00", "none"), ("아홉 시까지 집에 오게 바꾸자", "9:00", "none"),
])
def test_return_time_change_is_read_as_return_by(said, value, meridiem):
    intent = run(said)
    assert (intent.type, intent.source, intent.confidence) == (s.IntentType.SET_CONDITION, "rule", 1.0)
    assert intent.slots["conditions"] == [{"key": "return_by", "value": value, "meridiem": meridiem}]


@pytest.mark.parametrize("said", [
    "9시 전에 돌아오게 바꿔줄 수 있어?", "9시 말고 10시로 바꿔줘", "9시 전에 돌아오게 바꿔줘 그리고 카페도 넣어줘",
])
def test_more_than_a_time_change_is_still_not_a_rule(said):
    intent = run(said)
    assert not (intent.type == s.IntentType.SET_CONDITION and intent.source == "rule")


@pytest.mark.pipeline
def test_spoken_return_change_updates_the_stored_return_time(http):
    voice = at_return(http)
    voice.say("여섯 시까지 돌아와야 해")
    assert kept(voice, "return_by") == ("18:00", "trip") and waiting(voice) is None
    voice.say("9시 전에 돌아오게 바꿔줘")
    assert kept(voice, "return_by") == ("21:00", "trip")


# --- 4. 확정 질문 뒤 "이대로 출발하자"(주인 결정, tests/test_approve_as_is.py) ------------------------


APPROVE_Q = s.PendingQuestion(question_id="approve:p1", kind="approve_proposal", proposal_id="p1")
OPEN = [s.ProposalSummary(id="p1", trigger="user", reason="r")]


@pytest.mark.parametrize("said", ["좋아, 이대로 출발하자", "좋아 이대로 가자", "이대로 출발하자"])
def test_this_way_go_answers_the_approval_question(said):
    """걸린 승인 질문의 승인 답이다. 첫 초안인지·다른 변경안이 열려 있는지는 파이프라인이 보고 되묻는다."""
    intent = run(said, APPROVE_Q, OPEN)
    assert (intent.type, intent.slots, intent.confidence, intent.source) == (
        s.IntentType.APPROVE, {"proposal_id": "p1"}, 1.0, "rule")


@pytest.mark.parametrize("said", ["좋아, 이대로 출발하자", "이대로 출발하자"])
def test_this_way_go_without_the_question_is_not_approval(said):
    assert run(said, None, OPEN).type != s.IntentType.APPROVE


@pytest.mark.parametrize("said", ["좋아", "네 확정해주세요", "이 코스로 출발하자"])
def test_plain_approval_words_still_approve(said):
    intent = run(said, APPROVE_Q, OPEN)
    assert (intent.type, intent.confidence, intent.source) == (s.IntentType.APPROVE, 1.0, "rule")
