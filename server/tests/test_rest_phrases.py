"""끼어들기 쉬기·커피 말(규칙 놓침 4단계, 2026-12-21).

LLM이 꺼진 서버에서도 "좀 쉬고 싶어", "커피 마시고 싶어", "근처 카페 찾아 줘" 같은 닫힌 말을 request_rest로 읽는다.
request_rest는 확정 코스가 있고 열린 변경안이 없을 때만 카페 변경안을 계산해 승인 질문으로 묻는다(app/rest.py). 그 밖에는
"지금은 할 수 없어요"로 끝나고 걸린 질문은 그대로다. 바로 바뀌는 것은 없다(확정본은 승인 게이트로만 바뀐다).

받지 않는 말: 부정("안 쉬고 싶어", "카페 말고 그냥 가자"), 다른 말이 붙은 말, 식당(이 흐름은 카페만 찾는다. 화장실은 2026-12-22부터 휴게소 찾기로 받는다: tests/test_voice_audit2.py),
"카페에 들르자"(열린 카페 안의 재확인 몫, nlu/spec_phrases.py VISIT). 실제 API 호출·키·서버 기동 없음.
"""

import pytest

import schemas as s
from nlu.understand import understand_rules
from scripts.rules_coverage import run_full
from test_spec_flow import at_four, confirmed_with_rain_reconfirm, http, proposal, say, session_question  # noqa: F401
from test_spec_profile import CAFE, clean  # noqa: F401 (clean: autouse)

TRIP = s.UnderstandContext(session_id="s", trip_id="t", mode="travel")
APPROVE = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")

REST = ["좀 쉬고 싶어", "좀 쉬고 싶어요", "잠깐 쉬었다 가자", "쉬었다 가자", "잠깐 쉬어 갈래", "쉬자", "우리 좀 쉬자",
        "휴식 좀 할래요", "쉬는 시간 좀 줘", "다리 아파 좀 앉자", "하이 메이트, 좀 쉬자"]
CAFE_REST = ["커피 마시고 싶어", "커피 한 잔 하고 싶어", "커피 한잔 하자", "근처 카페 찾아 줘", "쉬면서 커피 마실 곳 하나",
             "커피 마실 데 찾아 줘"]
NOT_REST = ["안 쉬고 싶어", "쉬고 싶지 않아", "카페 말고 그냥 가자", "쉬자 말고 가자", "좀 쉬고 싶어 근데 여섯 시까지 갈 수 있나",
            "배고파 밥 먹고 가자", "카페에 들르자", "카페는 됐어 빼 줘", "커피", "쉬는 날 언제야"]


@pytest.mark.parametrize("text", REST)
def test_rest_phrases_are_request_rest(text):
    intent = understand_rules(text, TRIP)
    assert intent is not None and intent.type == s.IntentType.REQUEST_REST and intent.slots == {}
    assert intent.confidence == 1.0


@pytest.mark.parametrize("text", CAFE_REST)
def test_coffee_phrases_are_request_rest_for_a_cafe(text):
    intent = understand_rules(text, TRIP)
    assert intent is not None and intent.type == s.IntentType.REQUEST_REST and intent.slots == {"place": "카페"}


@pytest.mark.parametrize("text", NOT_REST)
def test_negations_mixed_and_other_stops_are_not_rest(text):
    assert run_full(text, TRIP) != "request_rest"


@pytest.mark.parametrize("text", ["좀 쉬고 싶어", "커피 마시고 싶어"])
def test_rest_never_reads_as_approve_or_reject_under_an_approval_question(text):
    ctx = TRIP.model_copy(update={"pending_question": APPROVE,
                                  "open_proposals": [s.ProposalSummary(id="p1", trigger="user", reason="r")]})
    assert run_full(text, ctx) == "request_rest"  # 열린 안이 있으면 서버가 "지금은 할 수 없어요"로 끝낸다(아래 말 턴 시험)


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["좀 쉬고 싶어", "근처 카페 찾아 줘"])
def test_saying_rest_opens_the_cafe_proposal_that_still_needs_approval(http, text):  # noqa: F811
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    offer = say(demo, text)
    assert offer.template_id == "rest.offer"
    p1 = proposal(offer.pending_question.proposal_id)
    assert (p1.trigger, p1.status, p1.detour.place_id) == ("rest", "open", CAFE)
    assert offer.pending_question.kind == "approve_proposal"
    watch.same()  # 확정본은 그대로

    again = say(demo, "잠깐 쉬었다 가자", proposal_id=p1.id)  # 열린 카페 안이 있으면 새로 열지 않는다
    assert again.template_id == "error.invalid_state"
    asked = session_question(demo)
    assert (asked.kind, asked.proposal_id) == ("approve_proposal", p1.id)
    assert proposal(p1.id).status == "open"
    watch.same()

    assert say(demo, "응", proposal_id=p1.id).template_id == "ack.approved"
    watch.approved()


@pytest.mark.parametrize("text", ["쉬고 싶어", "좀 쉬고 싶어", "쉬자"])
def test_the_mood_question_answer_comes_before_rest(text):
    """준비 질문 "어떤 분위기?"에서 "쉬고 싶어"는 쉬자는 요청이 아니라 분위기 답이다(nlu/prep_answers.py)."""
    from test_prep_answer_phrases import heard
    assert heard("mood", text) == "relaxed"
