"""질문 없는 "아니"(Fable 검토, 개발 C 병합): 보고 있는 상황 변경안(rain·delay·hours·rest·nearby)에 대한 규칙 말
(확신도 0.9 이상)만 거절이다. 사용자 초안·되돌리기·LLM이 읽은 거절·다른 질문이 걸린 뒤의 "아니"는 닫지 않는다.
판정은 app.approval.seen_situation_no 한 곳이고 resolve_decision_target과 pipeline.route가 같이 부른다.
"""

import itertools

import pytest

import schemas as s
from app.pipeline import CLARIFY_NO_QUESTION
from test_pipeline_approve import FixedM2, I, ask, intent, interrupt, say, seen, status, world


def as_trigger(core, proposal, trigger):
    """상황 주입으로 열린 변경안처럼 까닭만 바꾼다(변경안을 여는 경로는 test_demo_findings가 본다)."""
    with core.store.transaction():
        stored = core.store.get_proposal(proposal.id)
        core.store.put_proposal(stored.model_copy(update={"trigger": trigger}))
    return proposal


def ask_other(core, kind="condition_value"):
    """승인과 다른 질문(되묻기·준비 질문)이 걸린 상태를 만든다."""
    turn_id = "other-%d" % next(_ids)
    question = s.PendingQuestion(question_id="ask.prep.mood", kind=kind, condition_key="mood")
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.prep.mood", text="어떤 여행이 끌리세요?",
                                                pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return question


_ids = itertools.count(1)


@pytest.mark.parametrize("trigger", ["rain", "delay", "hours", "rest", "nearby"])
def test_rule_no_rejects_the_seen_situation_proposal(trigger):
    core, trip, [p] = world()
    as_trigger(core, p, trigger)
    assert say(core, text="아니", observed=seen(p)).reply.template_id == "ack.rejected"
    assert status(core, p) == "rejected"


@pytest.mark.parametrize("trigger", ["user", "revert"])
def test_no_without_question_does_not_close_user_draft_or_revert(trigger):
    core, trip, [p] = world()
    as_trigger(core, p, trigger)
    assert say(core, text="아니", observed=seen(p)).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core, p) == "open"


def test_llm_reject_does_not_close_without_question():
    """LLM이 읽은 거절(확신도 최대 0.8)은 질문 없이 상황 변경안도 닫지 못한다."""
    core, trip, [p] = world()
    as_trigger(core, p, "rain")
    m2 = FixedM2(intent(I.REJECT, confidence=0.8, source="llm"))
    assert say(core, m2, text="그건 됐고", observed=seen(p)).reply.template_id != "ack.rejected"
    assert status(core, p) == "open"


def test_no_after_another_question_answers_that_question():
    """다른 질문(준비 질문·되묻기)이 걸려 있으면 "아니"는 그 질문의 답이다: 상황 변경안을 닫지 않는다."""
    core, trip, [p] = world()
    as_trigger(core, p, "rain")
    ask_other(core)
    reply = say(core, text="아니", observed=seen(p)).reply
    assert reply.template_id != "ack.rejected"
    assert status(core, p) == "open"


def test_no_after_clarify_does_not_close_user_draft():
    core, trip, [p] = world()
    assert say(core, text="음 글쎄 뭐였더라 그거", observed=seen(p)).reply.template_id != "ack.rejected"
    assert say(core, text="아니", observed=seen(p)).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core, p) == "open"


def test_no_after_dropped_question_uses_same_rule():
    """대상 없는 승인 질문을 버린 뒤(pipeline.route의 닫힌 질문 갈래)에도 같은 판정이다."""
    core, trip, [p] = world()
    ask(core, None)
    assert say(core, text="아니", observed=seen(p)).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core, p) == "open"
    core2, trip2, [q] = world()
    as_trigger(core2, q, "rain")
    ask(core2, None)
    assert say(core2, text="아니", observed=seen(q)).reply.template_id == "ack.rejected"
    assert status(core2, q) == "rejected"


def test_barge_in_no_is_unchanged():
    """끼어들기 중 "아니"는 기존대로: 질문이 걸려 있으면 바로 거절, 질문 없는 사용자 초안은 되묻기."""
    core, trip, [p] = world()
    ask(core, p.id)
    assert interrupt(core, text="아니", observed=seen(p)).reply.template_id == "ack.rejected"
    assert status(core, p) == "rejected"
    core2, trip2, [q] = world()
    assert say(core2, text="아니", observed=seen(q), barge_in=True).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core2, q) == "open"
    core3, trip3, [r] = world()
    as_trigger(core3, r, "rain")
    assert say(core3, text="아니", observed=seen(r), barge_in=True).reply.template_id == "ack.rejected"
    assert status(core3, r) == "rejected"
