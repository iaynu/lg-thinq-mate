"""준비 질문 답의 말 모양 넓히기(규칙 놓침 2단계, 말 범위 측정 2026-12-21). 실제 LLM은 부르지 않는다.

- 동행·분위기: 표의 답 앞뒤에 붙는 닫힌 앞말("나", "그냥")·끝말("갈래", "같이 가요", "으로 할래", "위주로")을 하나씩
  떼고 표에서 찾는다. 부정·거절이 섞이면 떼지 않는다. 건너뛰기("다음", "패스")는 말 전체가 같을 때만이다.
- 귀가·도착 시각: 시각 뒤의 닫힌 끝말("도착이요", "넘으면 안 돼", "까지 와 줘")과 "아니 아침 말고" 앞말을 떼고 읽는다.
- 모두 그 질문이 걸려 있을 때만이다(질문 없이 "나 혼자 갈래"는 답이 아니다).
"""

import asyncio

import pytest

import schemas as s
from app import prep
from nlu import llm as L
from nlu.timeparse import parse_time, parse_time_answer
from nlu.understand import understand


@pytest.fixture(autouse=True)
def llm_off():
    L.install()
    yield
    L.install()


def read(text, key=None):
    pending = prep.question("t", key) if key in ("companions", "mood") else (
        s.PendingQuestion(question_id="prep:t:%s" % key, kind="condition_value", condition_key=key) if key else None)
    ctx = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=pending)
    return asyncio.run(understand(text, ctx))


@pytest.mark.parametrize("text, value", [
    ("나 혼자 갈래", "solo"), ("혼자 다녀올게요", "solo"), ("나 혼자 다닐래", "solo"), ("그냥 나 혼자 가는 걸로 해 줘", "solo"),
    ("연인과 가요", "friends"), ("친구랑 같이 가 줘", "friends"), ("가족이랑 같이 가요", "family"), ("가족끼리 갈래", "family"),
    ("애들이랑 가요", "family"), ("엄마 아빠랑 같이 갈래요", "family"), ("남편이랑 같이 가", "family"),
    ("부모님이랑 같이 가요", "family"), ("가족들이랑 가요", "family"),
])
def test_companion_answer_shapes(text, value):
    intent = read(text, "companions")
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.ANSWER, {"value": value}, "rule")


@pytest.mark.parametrize("text, value", [
    ("여유롭게 가고 싶어", "relaxed"), ("여유로운 여행으로 해 줘", "relaxed"), ("맛집 투어로 할래", "food"),
    ("맛집 위주로 갈래요", "food"), ("먹는 여행으로", "food"), ("풍경 좋은 곳 위주로", "view"), ("자연 쪽이 좋아", "view"),
    ("경치 좋은 데 가고 싶어요", "view"), ("뷰 좋은 곳이면 돼", "view"), ("바다랑 자연", "view"), ("즉흥으로 할게", "skip"),
])
def test_mood_answer_shapes(text, value):
    intent = read(text, "mood")
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.ANSWER, {"value": value}, "rule")


@pytest.mark.parametrize("key, text", [
    ("companions", "혼자 안 갈래"), ("companions", "가족 말고 갈래"), ("companions", "친구랑 가기 싫어"),
    ("companions", "가족 빼고 갈래"), ("companions", "둘이서 가고 싶어"), ("companions", "다음 갈래"),
    ("mood", "맛집 말고 갈래"), ("mood", "자연 쪽은 별로야"), ("mood", "맛집은 안 갈래"), ("mood", "패스로 할래"),
])
def test_refusals_and_unknown_shapes_are_not_answers(key, text):
    intent = read(text, key)
    assert not (intent.source == "rule" and intent.type == s.IntentType.ANSWER)


@pytest.mark.parametrize("text", ["나 혼자 갈래", "맛집 투어로 할래", "열한 시 도착이요"])
def test_shapes_need_the_question(text):
    intent = read(text)
    assert intent.type not in (s.IntentType.ANSWER, s.IntentType.SET_CONDITION)


@pytest.mark.parametrize("key, text, value, meridiem", [
    ("return_by", "오후 다섯 시 반까지 와 줘", "5:30", "pm"), ("return_by", "밤 열 시 전에만 들어가면 돼", "10:00", "pm"),
    ("return_by", "여섯 시 넘으면 안 돼", "6:00", "none"), ("return_by", "오후 세 시에 집 가야 돼", "3:00", "pm"),
    ("return_by", "열두 시 전이요", "12:00", "none"), ("return_by", "오후 다섯 시 말하는 거야", "5:00", "pm"),
    ("return_by", "아니 아침 말고 저녁 여섯 시", "6:00", "pm"), ("return_by", "여덟 시로 해 줘", "8:00", "none"),
    ("arrive_by", "열한 시 도착이요", "11:00", "none"), ("arrive_by", "열 시 반 도착이요", "10:30", "none"),
    ("arrive_by", "오후 두 시 도착", "2:00", "pm"), ("arrive_by", "자정이요", "0:00", "am"),
    ("arrive_by", "정오 말이야", "12:00", "pm"), ("arrive_by", "아홉 시 넘으면 안 되는데", "9:00", "none"),
])
def test_time_answer_shapes(key, text, value, meridiem):
    intent = read(text, key)
    assert intent.type == s.IntentType.SET_CONDITION and intent.source == "rule"
    assert intent.slots["conditions"] == [{"key": key, "value": value, "meridiem": meridiem}]


@pytest.mark.parametrize("key, text", [
    ("return_by", "그냥 아무 때나 와도 돼"), ("arrive_by", "그냥 상관없고 아무 때나"), ("arrive_by", "시간은 따로 없어요"),
    ("arrive_by", "도착 시간은 안 정했어요"),
])
def test_no_time_shapes(key, text):
    intent = read(text, key)
    assert intent.type == s.IntentType.SET_CONDITION
    assert intent.slots["conditions"] == [{"key": key, "unlimited": True}]


@pytest.mark.parametrize("text", ["여섯 시 넘어도 돼", "여덟 시까지 도착 가능해요?", "여섯 시 넘으면 어때", "아홉 시 말고"])
def test_time_answer_tails_are_closed(text):
    assert parse_time_answer(text) is None


def test_parse_time_itself_is_unchanged_for_answer_tails():
    """끝말 떼기는 시각 질문의 답에서만 한다(parse_time은 그대로 시각 전체만 읽는다)."""
    assert parse_time("열한 시 도착이요") is None and parse_time("여섯 시 넘으면 안 돼") is None
    assert parse_time_answer("열한 시 도착이요").value == "11:00"
