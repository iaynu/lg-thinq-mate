"""승인 게이트 말 이해: "확정할까요?" 뒤 "좋아, 이대로 출발하자"(주인 결정 2026-12-21, docs/iaynu/uiux-voice-changelog.md 5-1).

범위(좁게):
- 승인되는 것: 걸린 승인 질문(approve_proposal)이 확정본 없는 첫 코스 초안을 묻고, 열린 변경안이 그 하나뿐일 때의 닫힌 문구
  (nlu/rules.py APPROVE_AS_IS). 규칙 신뢰도는 1.0이고 승인 기준(0.9)과 게이트(app/approval.py)는 그대로다.
- 승인되지 않는 것: 확정본이 있는 여행의 승인 질문(비 변경안 등), 다른 변경안이 같이 열려 있을 때(되묻기, 질문은 남는다),
  승인 질문이 안 걸린 때, 물음·부정, 목록 밖의 말. 늦게 온 옛 초안의 말과 같은 말 두 번도 한 번만 확정한다.
실제 LLM·외부 호출은 없다(LLM이 꺼져 있다).
"""

import asyncio
from types import SimpleNamespace

import pytest

import schemas as s
from app.pipeline import go_phrase_needs_asking
from nlu import rules, understand
from nlu.normalize import normalize
from nlu.understand import understand_rules
from test_mvp_flow import itinerary_version, open_proposals
from test_script_align import (  # noqa: F401  (fixtures)
    APPROVE_Q, COURSE_GO, MODE_Q, context, demo_http, rain_asked, script_server, to_course_preview)

AS_IS = ["좋아, 이대로 출발하자", "이대로 출발하자", "이대로 출발해", "이대로 출발해줘", "이대로 출발할게", "이대로 가자",
         "이대로 가줘", "이대로 갈게", "좋아 이대로 출발해", "좋아 이대로 출발해줘", "좋아, 이대로 가자", "응, 이대로 출발하자",
         "응 이대로 가자", "네, 이대로 출발해 주세요", "네 이대로 가 주세요"]
NOT_AS_IS = ["이대로 출발할까?", "이대로 가자?", "좋아, 이대로 출발하자?", "이대로 출발하지 마", "이대로 가지 말자",
             "이대로는 안 가", "이대로 출발하면 늦어?", "좋아 이대로 출발하고 카페도 들르자", "이대로 집으로 가자"]


def test_the_closed_list_is_exactly_the_documented_phrases():
    assert {normalize(p) for p in AS_IS} == rules.APPROVE_AS_IS
    assert not rules.APPROVE_AS_IS & rules.YES  # 다른 질문(mode_switch의 "유지" 등)의 긍정이 되지 않는다


# --- 말 이해(M2): 걸린 승인 질문의 승인 답 ------------------------------------------------------------


@pytest.mark.parametrize("text", AS_IS)
def test_as_is_answers_the_asked_approval_question(text):
    for intent in (understand_rules(text, context(APPROVE_Q)), asyncio.run(understand(text, context(APPROVE_Q)))):
        assert (intent.type, intent.slots, intent.confidence, intent.source) == (
            s.IntentType.APPROVE, {"proposal_id": "pr-1"}, 1.0, "rule"), text


@pytest.mark.parametrize("pending", [None, MODE_Q])
@pytest.mark.parametrize("text", AS_IS)
def test_as_is_is_not_an_approval_without_the_approval_question(text, pending):
    rule = understand_rules(text, context(pending))
    assert rule is None or rule.type not in (s.IntentType.APPROVE, s.IntentType.ANSWER), text
    full = asyncio.run(understand(text, context(pending)))
    assert full.type != s.IntentType.APPROVE, text


@pytest.mark.parametrize("text", NOT_AS_IS)
def test_question_negation_or_more_words_is_never_an_approval(text):
    intent = understand_rules(text, context(APPROVE_Q))
    assert intent is None or intent.type != s.IntentType.APPROVE, text
    assert asyncio.run(understand(text, context(APPROVE_Q))).type != s.IntentType.APPROVE, text


def test_as_is_with_open_proposals_but_no_question_is_not_a_rule_approval():
    ctx = s.UnderstandContext(session_id="s1", open_proposals=[s.ProposalSummary(id="pr-1", trigger="user", reason="r")])
    intent = asyncio.run(understand("이대로 출발하자", ctx))
    assert intent.type != s.IntentType.APPROVE


# --- 파이프라인의 되묻기 판단(go_phrase_needs_asking) -------------------------------------------------


def proposal(pid, trigger="user", base_version=0):
    return SimpleNamespace(id=pid, trigger=trigger, base_version=base_version)


def test_first_draft_alone_is_approved():
    draft = proposal("d1")
    assert not go_phrase_needs_asking("좋아, 이대로 출발하자", draft, [draft], APPROVE_Q)


@pytest.mark.parametrize("target", [proposal("r1", "rain", 1), proposal("u2", "user", 1), None])
def test_not_a_first_draft_asks_again(target):
    assert go_phrase_needs_asking("이대로 출발하자", target, [target] if target else [], APPROVE_Q)


def test_another_open_proposal_asks_again():
    draft, other = proposal("d1"), proposal("n1", "nearby", 0)
    assert go_phrase_needs_asking("이대로 출발하자", draft, [draft, other], APPROVE_Q)
    assert go_phrase_needs_asking("이대로 출발하자", draft, [other, draft], APPROVE_Q)  # 순서가 바뀌어도 같다


def test_plain_yes_and_this_course_keep_their_old_rules():
    """기존 규칙은 그대로: "응"은 문구 검사가 없고, "이 코스로 출발해줘"는 첫 초안이면 다른 안이 열려 있어도 승인이다."""
    draft, other = proposal("d1"), proposal("n1", "nearby", 0)
    assert not go_phrase_needs_asking("응", proposal("r1", "rain", 1), [proposal("r1", "rain", 1)], APPROVE_Q)
    assert not go_phrase_needs_asking("이 코스로 출발해줘", draft, [draft, other], APPROVE_Q)
    assert go_phrase_needs_asking("이 코스로 출발해줘", proposal("r1", "rain", 1), [], APPROVE_Q)


# --- 파이프라인: 대본 서버(첫 초안)와 확정본이 있는 여행 -------------------------------------------------


def asked_first_draft(http):
    """대본 05~06: 화면 미리보기 뒤 "가는 길에 한 곳 들르자" → 새 첫 초안과 "…이 코스로 출발할까요?" 승인 질문."""
    voice, draft = to_course_preview(http, "오후 6시까지 돌아올래")
    reply = voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    [new] = open_proposals(voice)
    assert reply.pending_question.kind == "approve_proposal" and reply.pending_question.proposal_id == new.id
    assert new.trigger == "user" and new.base_version == 0 and itinerary_version(voice) == 0
    return voice, draft, new


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["좋아, 이대로 출발하자", "이대로 가자", "네 이대로 출발해 주세요"])
def test_as_is_confirms_the_asked_first_draft(script_server, text):
    voice, _, new = asked_first_draft(script_server)
    reply = voice.say(text, proposal_id=new.id)
    assert reply.template_id == "ack.approved.course"
    assert voice.proposal_status(new.id) == "approved" and itinerary_version(voice) == 1


@pytest.mark.pipeline
def test_as_is_without_the_approval_question_confirms_nothing(script_server):
    """화면 미리보기만 있고 승인 질문이 걸리지 않았으면 "이대로 출발하자"는 승인이 아니다(초안은 열린 채로 남는다)."""
    voice, draft = to_course_preview(script_server, "오후 6시까지 돌아올래")
    reply = voice.say("이대로 출발하자", proposal_id=draft["id"])
    assert reply.template_id not in ("ack.approved.course", "ack.approved")
    assert voice.proposal_status(draft["id"]) == "open" and itinerary_version(voice) == 0


@pytest.mark.pipeline
def test_as_is_said_twice_confirms_once(script_server):
    voice, _, new = asked_first_draft(script_server)
    assert voice.say("이대로 출발하자", proposal_id=new.id).template_id == "ack.approved.course"
    again = voice.say("이대로 출발하자", proposal_id=new.id)
    assert again.template_id != "ack.approved.course" and itinerary_version(voice) == 1


@pytest.mark.pipeline
def test_late_as_is_for_the_replaced_draft_approves_nothing(script_server):
    """06으로 바뀐 옛 초안을 가리키는 늦은 "이대로 출발하자"는 승인이 아니다. 새 초안은 그 뒤 같은 말로 확정된다."""
    voice, draft, new = asked_first_draft(script_server)
    late = voice.say("이대로 출발하자", proposal_id=draft["id"])
    assert late.template_id != "ack.approved.course"
    assert voice.proposal_status(draft["id"]) == "stale" and voice.proposal_status(new.id) == "open"
    assert itinerary_version(voice) == 0
    assert voice.say("이대로 출발하자", proposal_id=new.id).template_id == "ack.approved.course"
    assert itinerary_version(voice) == 1


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["좋아, 이대로 출발하자", "이대로 가자", "이대로 출발해"])
def test_as_is_does_not_approve_the_rain_proposal_on_a_confirmed_trip(demo_http, text):
    voice, rain = rain_asked(demo_http)
    reply = voice.say(text, proposal_id=rain.id)
    assert (reply.template_id, reply.pending_question.proposal_id) == ("clarify.decision", rain.id), text
    assert voice.proposal_status(rain.id) == "open" and itinerary_version(voice) == 1
    assert voice.say("응", proposal_id=rain.id).template_id == "ack.approved"  # 질문은 남아 분명한 "응"은 승인된다
    assert itinerary_version(voice) == 2
