"""비 피하기 조건 규칙(nlu/weather.py). 닫힌 목록만 받고 승인을 만들지 않는다."""

import asyncio

import pytest

import schemas as s
from nlu import understand
from nlu.weather import rain_condition

AVOID = {"key": "weather", "value": {"avoid": "rain"}}
REMOVE = {"key": "weather", "remove": True}


@pytest.mark.parametrize("text", [
    "비 오면 실내로", "비 오면 실내로 해 줘", "비가 오면 실내 위주로 골라 줘", "비 올 때는 실내로 가자", "비 피하고 싶어",
    "비 피하고 싶어요", "비는 피하자", "그럼 비 피해서 가자", "비 안 맞게 해 줘", "비 맞기 싫어", "비 안 맞는 곳으로",
    "비 오면 안 맞게 해 줘", "비 오니까 실내로", "비 피해 줄래?",
])
def test_avoid_rain(text):
    assert rain_condition(text) == AVOID


@pytest.mark.parametrize("text", ["비 와도 괜찮아", "비 와도 괜찮아요", "비가 와도 상관없어", "비 맞아도 괜찮아"])
def test_rain_is_fine_removes_the_condition(text):
    assert rain_condition(text) == REMOVE


@pytest.mark.parametrize("text", [
    "비싼 데는 피하고 싶어", "비슷한 곳 실내로", "비밀인데 실내로", "준비 다 됐어 실내로 가자", "비켜", "비싼 곳 말고",
    "준비 오면 실내로", "비 오면 어떡해", "비 오면 실내로?", "비 와도 괜찮아?", "비 피해가 크대", "비 피해", "실내로",
    "비 오면 실내로 하고 여섯 시까지 와야 해", "비 오면 실내는 싫어", "비 피하지 마", "비 안 피해도 돼", "응 비 피하고 싶어",
    "비 오면", "비", "좋은데 비 오면 어떡해?",
])
def test_everything_else_is_left_to_the_next_step(text):
    assert rain_condition(text) is None


def heard(text, pending=True):
    question = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
    return asyncio.run(understand(text, s.UnderstandContext(
        session_id="s", trip_id="t", pending_question=question if pending else None,
        open_proposals=[s.ProposalSummary(id="p1", trigger="user", reason="코스 초안")])))


@pytest.mark.parametrize("text", ["비 오면 실내로", "비 피하고 싶어", "비 와도 괜찮아", "비 안 맞게 해 줘"])
@pytest.mark.parametrize("pending", [True, False])
def test_a_rain_sentence_is_never_an_approval(text, pending):
    intent = heard(text, pending)
    assert (intent.type, intent.source) == (s.IntentType.SET_CONDITION, "rule")
    assert intent.slots == {"conditions": [REMOVE if "괜찮" in text else AVOID]}
