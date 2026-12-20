"""말 범위 측정(2026-12-21)에서 나온 "다르게 읽음" 고치기. 실제 LLM은 부르지 않는다(규칙 함수만).

- 승인 질문에서 "천천히 (다시) 말해 줘"는 느리게 다시 말해 달라는 말이다. 보류(hold)로 읽지 않는다.
  "천천히 생각해 볼게"·"이따 다시 말해 줘"처럼 결정을 미루는 말은 그대로 보류다.
- 목적지 질문에서 맡기는 말("그냥 알아서 해줘")은 보기 "정해진 곳 없어요"와 같은 답이다. 묻는 말("조용한 데 없을까")은
  장소 이름으로 조회하지 않는다. 조사 없이 동사가 붙은 말("월정교 가고 싶어요")은 이름만 뗀다.
"""

import asyncio

import pytest

import schemas as s
from nlu import llm as L
from nlu.destinations import destination_answer
from nlu.understand import understand

APPROVE = s.PendingQuestion(question_id="approve:p1", kind="approve_proposal", proposal_id="p1")
DEST = s.PendingQuestion(question_id="prep:t:destination", kind="destination")


@pytest.fixture(autouse=True)
def llm_off():
    L.install()
    yield
    L.install()


def read(text, pending=APPROVE):
    ctx = s.UnderstandContext(
        session_id="s", trip_id="t", mode="travel", pending_question=pending, candidate_ids=["c1", "c2", "c3"],
        open_proposals=[s.ProposalSummary(id="p1", trigger="user", reason="r")] if pending is APPROVE else [])
    return asyncio.run(understand(text, ctx))


@pytest.mark.parametrize("text", ["천천히 다시 말해 줘", "천천히 말해 줘", "천천히 말해줘요", "좀 천천히 다시 말해 줄래"])
def test_asking_to_speak_slowly_is_not_hold(text):
    intent = read(text)
    assert intent.type not in (s.IntentType.HOLD, s.IntentType.APPROVE, s.IntentType.REJECT)


@pytest.mark.parametrize("text", ["천천히 생각해 볼게", "천천히 할게", "천천히 결정할게", "이따 다시 말해 줘", "나중에 얘기하자",
                                  "이따가 다시 얘기해 줘"])
def test_putting_off_the_decision_is_still_hold(text):
    assert read(text).type == s.IntentType.HOLD


@pytest.mark.parametrize("text", ["그냥 알아서 해줘", "알아서 해", "알아서 골라줘", "네가 정해줘"])
def test_leaving_the_destination_to_the_mate_is_no_destination(text):
    assert destination_answer(text, DEST) == (s.IntentType.ANSWER, {"value": "none"})


@pytest.mark.parametrize("text", ["조용한 데 없을까", "경주에서 뭐 하면 좋을까요", "서울숲 갈까", "근처에 바다 있나"])
def test_questions_are_not_place_names(text):
    answered = destination_answer(text, DEST)
    assert answered is None or answered[0] != s.IntentType.SET_DESTINATION


@pytest.mark.parametrize("text, place", [
    ("월정교 가고 싶어요", "월정교"), ("월정교 가자", "월정교"), ("마산 갈래요", "마산"), ("한강 가요", "한강"),
    ("두물머리로 가자", "두물머리"), ("양평 두물머리요", "양평 두물머리"), ("부산까지 가줘", "부산"),
])
def test_place_names_lose_the_verb_with_or_without_a_particle(text, place):
    assert destination_answer(text, DEST) == (s.IntentType.SET_DESTINATION, {"place": place})


@pytest.mark.parametrize("text", ["양평 가지 마", "양평 빼고", "아니 양평 말고"])
def test_refusals_are_still_not_destinations(text):
    answered = destination_answer(text, DEST)
    assert answered is None or answered[0] != s.IntentType.SET_DESTINATION
