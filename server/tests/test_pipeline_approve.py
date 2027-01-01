"""대화 파이프라인 단위 2(승인 경로): 승인 규칙, 대상 정하기, 신뢰도 기준, 반영 오류를 말로, 직전 질문 유지."""

import asyncio
import itertools

import pytest

import nlu
import schemas as s
import stubs
from app.errors import ApiError
from app.main import fixed_summary
from app.pipeline import (
    ALREADY_DONE, ASK_WHICH, CANNOT_NOW, CLARIFY_DECISION, PRESS_CONFIRM, CLARIFY_NO_QUESTION, CLARIFY_REPEAT, CLARIFY_UNKNOWN, CONFIRM_COURSE,
    MIN_CONFIDENCE_APPROVE, MIN_CONFIDENCE_CHANGE, MIN_CONFIDENCE_READ, NOT_READY, STALE_CLOSED, TEMPLATE_IDS, Pipeline, Plan,
)
from gate_helpers import NOW, condition, fresh_core, plan

I = s.IntentType
_ids = itertools.count(1)


# --- 도구 ----------------------------------------------------------------------


def world(n_open=1):
    """여행(세션 s) + 후보 목록 v1 + 열린 코스 초안 n_open개."""
    core, trip = fresh_core()
    proposals = [plan(core, trip, "plan-%d" % i) for i in range(n_open)]
    return core, trip, proposals


def ask(core, proposal_id):
    """시스템이 변경안 승인을 물은 턴을 반영한다(변경안을 여는 턴은 다음 단위라 여기서 주입한다)."""
    turn_id = "ask-%d" % next(_ids)
    question = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id=proposal_id)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.approve_proposal", text="이대로 확정할까요?",
                                                pending_question=question), seen=core.turn_context(turn_id).seen_question)
    return question


class FixedM2:
    """정한 의도를 돌려주고, 문장은 stub M2로 만든다. render 때 hook을 부른다(반영 직전에 끼어들기)."""

    def __init__(self, intent, hook=None):
        self.intent, self.hook = intent, hook

    async def understand(self, text, ctx):
        return self.intent

    async def render(self, template_id, values):
        if self.hook:
            self.hook(template_id)
        return stubs.load("m2").render(template_id, values)


def intent(type_=I.APPROVE, confidence=1.0, source="rule", **extra):
    return s.Intent(type=type_, confidence=confidence, source=source, **extra)


def say(core, m2=None, text="응", observed=None, barge_in=False, route=None):
    """턴 하나를 파이프라인으로 끝까지 돌리고 마지막 turn.state 이벤트를 돌려준다."""
    turn_id = "t-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=barge_in, observed=observed or s.Observed()))
    kwargs = {"route": route} if route else {}
    asyncio.run(Pipeline(core, m2=(lambda: m2) if m2 else (lambda: nlu), **kwargs).run(turn_id))
    last = [e for e in core.bus.history("s") if e.type == "turn.state" and e.data.turn_id == turn_id][-1]
    return last.data


def interrupt(core, text="응", observed=None, m2=None):
    """BRIDGE.md 예제 화면의 끼어들기 순서: 읽던 턴(가장 최근에 말한 턴)을 먼저 취소(reason=barge_in)하고
    새 턴을 barge_in=true로 보낸다."""
    speaking = [e.data.turn_id for e in core.bus.history("s") if e.type == "turn.state" and e.data.state == "speaking"]
    core.cancel_turn(speaking[-1], s.TurnCancel(reason="barge_in"))
    return say(core, m2, text=text, observed=observed, barge_in=True)


def status(core, proposal):
    return core.store.get_proposal(proposal.id).status


def itinerary_version(core, trip):
    return core.store.get_trip(trip.id).trip.itinerary_version


def seen(proposal):
    return s.Observed(proposal_id=proposal.id)


def metric(core):
    return [e for e in core.metrics.all() if e.type == "turn_completed"][-1]


# --- 승인 규칙 4줄 ----------------------------------------------------------------


def test_rule1_yes_without_approval_question_is_not_approval():
    """직전 질문이 승인 요청이 아니면 "응"은 승인이 아니다. 화면이 열린 1개를 보여 주고 있으면 확정할지 묻는다."""
    core, trip, [p] = world()
    reply = say(core, observed=seen(p)).reply  # 실제 M2 규칙: 질문 없는 "응" → 대상 없는 approve
    assert reply.template_id == CONFIRM_COURSE and reply.pending_question.proposal_id == p.id
    assert status(core, p) == "open" and itinerary_version(core, trip) == 0
    assert say(core, observed=seen(p)).reply.template_id == "ack.approved"  # 물은 뒤의 "응"은 승인
    assert status(core, p) == "approved"


@pytest.mark.parametrize("text", ["응", "확정해", "승인"])
def test_rule1_yes_without_question_and_without_seen_proposal_asks_what(text):
    core, trip, [p] = world()
    assert say(core, text=text).reply.template_id == CLARIFY_NO_QUESTION  # observed 비어 있음
    assert say(core, FixedM2(intent()), observed=s.Observed(proposal_id="other")).reply.template_id         == CLARIFY_NO_QUESTION
    assert status(core, p) == "open"


def test_rule1_yes_without_question_with_two_open_asks_what():
    core, trip, [a, b] = world(n_open=2)
    assert say(core, observed=seen(a)).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core, a) == status(core, b) == "open"


def test_nlu_gives_untargeted_decision_without_question_only_when_proposals_open():
    ctx = s.UnderstandContext(session_id="s")
    assert asyncio.run(nlu.understand("응", ctx)).clarify_question_id == "clarify.no_question"
    summary = s.ProposalSummary(id="p1", trigger="user", reason="코스 초안")
    with_open = ctx.model_copy(update={"open_proposals": [summary]})
    for text, type_ in (("응", I.APPROVE), ("확정해", I.APPROVE), ("승인", I.APPROVE), ("아니", I.REJECT),
                        ("보류", I.HOLD)):
        got = asyncio.run(nlu.understand(text, with_open))
        assert (got.type, got.slots, got.source) == (type_, {}, "rule")


# --- observed 확인: 대상이 어떻게 정해졌든 같아야 승인 -------------------------------------


def test_named_target_equal_to_observed_is_approved():
    core, trip, [a, b] = world(n_open=2)
    ask(core, b.id)
    assert say(core, observed=seen(b)).reply.template_id == "ack.approved"
    assert status(core, b) == "approved"


def test_empty_observed_is_reconfirmed_then_approved_when_screen_updates():
    core, trip, [p] = world()
    ask(core, p.id)
    reply = say(core).reply  # observed 비어 있음
    assert reply.template_id == CONFIRM_COURSE and reply.pending_question.proposal_id == p.id
    again = say(core).reply  # 화면이 observed를 갱신하지 않으면 같은 대상 재확인: 문장만 바꾼다
    assert again.template_id == PRESS_CONFIRM and again.pending_question == reply.pending_question
    assert status(core, p) == "open"
    assert say(core, observed=seen(p)).reply.template_id == "ack.approved"  # 갱신하면 통과
    assert status(core, p) == "approved"


def test_reject_and_hold_need_no_observed():
    core, trip, [a, b] = world(n_open=2)
    ask(core, a.id)
    assert say(core, text="보류").reply.template_id == "ack.held"
    ask(core, a.id)
    assert say(core, text="아니", observed=seen(b)).reply.template_id == "ack.rejected"
    assert status(core, a) == "rejected" and status(core, b) == "open"


def test_untargeted_approval_question_is_dropped_so_no_is_not_reject():
    """대상 없는 승인 질문은 버린다(3-A). 그 뒤의 "아니"는 거절이 아니라 되묻기다(열린 1개를 보고 있어도)."""
    core, trip, [p] = world()
    ask(core, None)
    assert say(core, text="아니", observed=seen(p)).reply.template_id == CLARIFY_NO_QUESTION
    assert status(core, p) == "open"


def test_question_a_screen_b_two_open_yes_reconfirms_a():
    core, trip, [a, b] = world(n_open=2)
    ask(core, a.id)
    reply = say(core, observed=seen(b)).reply
    assert reply.template_id == CONFIRM_COURSE and reply.pending_question.proposal_id == a.id
    assert status(core, a) == status(core, b) == "open"


def test_route_level_refusal_records_spoken_error():
    core, trip, [p] = world()
    ask(core, p.id)
    reply = say(core, FixedM2(intent(slots={"proposal_id": "gone"})), observed=s.Observed(proposal_id="gone")).reply
    assert reply.template_id == ALREADY_DONE
    assert metric(core).payload["outcome"] == "refused" and metric(core).result == "ok"
    assert metric(core).payload["spoken_error"] == "PROPOSAL_NOT_OPEN"


def test_rule1_approval_needs_observed_to_match_open_proposal():
    """승인은 observed.proposal_id가 대상과 같을 때만 게이트로 넘긴다."""
    core, trip, [p] = world()
    ask(core, p.id)
    reply = say(core, FixedM2(intent()), observed=s.Observed(proposal_id="other")).reply
    assert reply.template_id == CONFIRM_COURSE  # 본 것과 다르다: 대상으로 다시 묻는다
    assert reply.pending_question.kind == "approve_proposal" and reply.pending_question.proposal_id == p.id
    assert status(core, p) == "open"


def test_rule2_voice_approval_with_one_open_proposal_goes_through_gate():
    """열린 변경안 1개, 의도 승인, 확신도 기준 이상이면 같은 게이트로 확정한다."""
    core, trip, [p] = world()
    ask(core, p.id)
    data = say(core, observed=seen(p))  # 실제 M2: "응" + 직전 질문 → approve(proposal_id)
    assert data.state == "speaking" and data.reply.template_id == "ack.approved"
    assert data.reply.pending_question is None  # 답했으니 질문은 지운다
    assert status(core, p) == "approved" and itinerary_version(core, trip) == 1
    resolved = [e for e in core.bus.history("s") if e.type == "proposal.resolved"][-1]
    assert resolved.data.input_mode == "voice" and resolved.request_id == metric(core).request_id


def test_rule2_two_open_proposals_untargeted_yes_asks_which():
    """열린 변경안이 여러 개면 대상 없는 "응"은 승인하지 않고 되묻는다. 대상 없는 승인 질문은 버리므로
    (3-A) 질문 없는 "응"이 되고, 대상을 정할 수 없어 "어떤 말씀에 대한 답인지" 되묻는다."""
    core, trip, [a, b] = world(n_open=2)
    ask(core, None)
    reply = say(core, observed=seen(a)).reply
    assert reply.template_id == CLARIFY_NO_QUESTION and reply.pending_question is None
    assert status(core, a) == status(core, b) == "open" and itinerary_version(core, trip) == 0
    # 질문이 없으니 확신도가 낮아도 승인 경로로 가지 않는다.
    low = say(core, FixedM2(intent(confidence=0.5, slots={})), observed=seen(a)).reply
    assert low.template_id == CLARIFY_NO_QUESTION


def test_rule3_approval_during_barge_in_is_reconfirmed():
    """TTS 재생 중의 승인 발화는 멈춘 뒤 다시 확인한다. 다시 확인한 뒤의 "응"은 승인된다."""
    core, trip, [p] = world()
    ask(core, p.id)
    reply = say(core, observed=seen(p), barge_in=True).reply
    assert reply.template_id == CONFIRM_COURSE and reply.pending_question.proposal_id == p.id
    assert status(core, p) == "open"
    assert say(core, observed=seen(p)).reply.template_id == "ack.approved"
    assert status(core, p) == "approved"


def test_rule3_reject_during_barge_in_is_not_reconfirmed():
    """실제 화면 순서(질문 턴 취소 → barge_in 새 턴)에서도 질문 중 "아니"는 바로 거절이다."""
    core, trip, [p] = world()
    ask(core, p.id)
    assert interrupt(core, text="아니", observed=seen(p)).reply.template_id == "ack.rejected"
    assert status(core, p) == "rejected"


def test_rule4_question_for_proposal_closed_on_screen_is_dropped():
    """음성과 터치는 같은 게이트. 화면에서 먼저 처리된 변경안의 질문은 버리므로 "응"이 승인으로 가지 않는다."""
    core, trip, [p] = world()
    ask(core, p.id)
    core.decide(p.id, "touch-1", 0, "reject", "touch", "fp-touch")
    reply = say(core, observed=seen(p)).reply
    assert reply.template_id == ALREADY_DONE  # "모르겠어요"가 아니라 이미 처리됐다고 말한다
    assert status(core, p) == "rejected" and itinerary_version(core, trip) == 0


def test_rule4_condition_change_stales_proposal_and_its_question():
    core, trip, [p] = world()
    ask(core, p.id)
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="touch-c", base_version=1, set=[condition("x")]))
    assert core.turn_context(say_turn(core)).pending_question is None
    assert status(core, p) == "stale"


def say_turn(core):
    turn_id = "ctx-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    return turn_id


# --- 신뢰도 기준 ------------------------------------------------------------------


def test_thresholds_are_constants():
    assert (MIN_CONFIDENCE_APPROVE, MIN_CONFIDENCE_CHANGE, MIN_CONFIDENCE_READ) == (0.9, 0.7, 0.5)


@pytest.mark.parametrize("confidence,approved", [(0.89, False), (0.9, True)])
def test_approval_confidence_boundary(confidence, approved):
    # 게이트의 경계(0.9)를 본다. LLM 경로(source="llm")는 서버가 0.8 이하로 묶으므로(LLM PR 2) 규칙 의도로 넣는다.
    core, trip, [p] = world()
    ask(core, p.id)
    reply = say(core, FixedM2(intent(confidence=confidence, source="rule", slots={"proposal_id": p.id})),
                observed=seen(p)).reply
    if approved:
        assert reply.template_id == "ack.approved" and status(core, p) == "approved"
    else:
        assert reply.template_id == CONFIRM_COURSE and reply.pending_question.proposal_id == p.id
        assert status(core, p) == "open" and itinerary_version(core, trip) == 0


@pytest.mark.parametrize("confidence,rejected", [(0.8, False), (0.89, False), (0.9, True)])
def test_state_change_confidence_boundary_for_reject(confidence, rejected):
    # 거절 기준은 0.9다(말 이해 ③, 주인 결정 2026-12-20): LLM clear(0.8)의 거절은 확인 없이 닫지 않는다.
    core, trip, [p] = world()
    question = ask(core, p.id)
    reply = say(core, FixedM2(intent(I.REJECT, confidence, "rule", clarify_question_id="clarify.unknown")),
                observed=seen(p)).reply
    if rejected:
        assert reply.template_id == "ack.rejected" and status(core, p) == "rejected"
    else:
        assert reply.template_id == CLARIFY_DECISION and reply.pending_question == question
        assert status(core, p) == "open"


@pytest.mark.parametrize("confidence,expected", [(0.69, "clarify.which_condition"), (0.7, "ack.already_set")])
def test_state_change_confidence_uses_m2_clarify_question(confidence, expected):
    core, trip, _ = world(n_open=0)
    # 규칙이 고른 되묻기 문장을 그대로 쓰는지 본다. LLM·폴백 출처는 정해진 clarify.* 목록만 받으므로(LLM PR 2)
    # 목록에 없는 이 ID는 규칙 의도로 넣는다.
    m2 = FixedM2(intent(I.SET_CONDITION, confidence, "rule", clarify_question_id="clarify.which_condition"))
    assert say(core, m2).reply.template_id == expected  # 기준 이상이면 조건 경로(빈 변경: 이미 그렇게 되어 있음)
    assert core.get_ledger(trip.id).version == 1


@pytest.mark.parametrize("confidence,expected", [(0.49, CLARIFY_REPEAT), (0.5, "rec.many.noq")])
def test_read_confidence_boundary(confidence, expected):
    core, trip, _ = world(n_open=0)
    reply = say(core, FixedM2(intent(I.RECOMMEND, confidence, "llm"))).reply
    assert reply.template_id == expected
    if expected == CLARIFY_REPEAT:
        assert reply.text == "다시 말씀해 주세요."


# --- 반영 중 오류를 말로 ------------------------------------------------------------


def raising_route(code):
    """반영 중에 조건을 바꾼 뒤 오류를 낸다. 쓴 것은 모두 버려져야 한다."""

    def apply(ops, _):
        ops.patch_conditions(ops.basis.project([condition("written")], (), now=NOW))
        raise ApiError(code, "boom")

    return lambda intent, ctx: Plan("ack.approved", apply=apply)


@pytest.mark.parametrize("code,template_id,keep", [
    (s.ErrorCode.AMBIGUOUS_TARGET, ASK_WHICH, True),
    (s.ErrorCode.PROPOSAL_NOT_OPEN, ALREADY_DONE, False),
    (s.ErrorCode.INVALID_STATE, CANNOT_NOW, False),
])
def test_commit_error_is_spoken_once_and_applies_nothing(code, template_id, keep):
    core, trip, [p] = world()
    question = ask(core, p.id)
    data = say(core, FixedM2(intent()), observed=seen(p), route=raising_route(code))
    assert data.state == "speaking" and data.reply.template_id == template_id
    assert data.reply.pending_question == (question if keep else None)
    assert core.get_ledger(trip.id).version == 1 and status(core, p) == "open"
    speaking = [e for e in core.bus.history("s") if e.type == "turn.state" and e.data.state == "speaking"]
    assert len(speaking) == 2  # ask 턴 + 이 턴 한 번
    assert metric(core).payload["outcome"] == "refused" and metric(core).payload["spoken_error"] == code.value


def test_other_commit_error_still_fails():
    core, trip, [p] = world()
    data = say(core, FixedM2(intent()), route=raising_route(s.ErrorCode.NOT_FOUND))
    assert data.state == "failed" and data.error.code == s.ErrorCode.NOT_FOUND
    assert core.get_ledger(trip.id).version == 1


def test_proposal_closed_on_screen_just_before_commit_is_spoken():
    """대상을 정한 뒤 반영 직전에 화면에서 거절됐다: 게이트가 PROPOSAL_NOT_OPEN, 말로 바꾼다."""
    core, trip, [p] = world()
    ask(core, p.id)

    def touch_reject(template_id):
        if template_id == "ack.approved":
            core.decide(p.id, "touch-r", 0, "reject", "touch", "fp-r")

    data = say(core, FixedM2(intent(slots={"proposal_id": p.id}), hook=touch_reject), observed=seen(p))
    assert data.reply.template_id == ALREADY_DONE and data.reply.pending_question is None
    assert status(core, p) == "rejected" and itinerary_version(core, trip) == 0


def test_conditions_changed_just_before_commit_retries_once_and_says_why():
    """"응"을 처리하는 도중 REST로 조건이 바뀌어 게이트가 PROPOSAL_NOT_OPEN을 낸다: 새 문맥으로 1번 다시 하고,
    조건 변경 때문이라는 문장으로 답한다. 승인은 되지 않는다."""
    core, trip, [p] = world()
    ask(core, p.id)
    changed = []

    def rest_changes_conditions(template_id):
        if template_id == "ack.approved" and not changed:
            changed.append(core.patch_conditions(trip.id, s.ConditionPatch(
                request_id="rest-1", base_version=1, set=[condition("place_type")])))

    data = say(core, FixedM2(intent(slots={"proposal_id": p.id}), hook=rest_changes_conditions), observed=seen(p))
    assert changed and data.reply.template_id == STALE_CLOSED and data.reply.pending_question is None
    assert data.reply.text == "조건이 바뀌어 그 안은 닫았어요."
    assert status(core, p) == "stale" and itinerary_version(core, trip) == 0
    assert metric(core).payload["retried"] is True and metric(core).payload["outcome"] == "refused"
    assert metric(core).payload["spoken_error"] == "PROPOSAL_NOT_OPEN"


# --- 직전 질문 유지 -----------------------------------------------------------------


def test_clarify_keeps_question_so_next_yes_binds_to_it():
    """되묻기 응답이 질문을 지우면 다음 "응"이 갈 곳을 잃는다. 질문을 그대로 실어 다시 묶는다."""
    core, trip, [p] = world()
    question = ask(core, p.id)
    unclear = say(core, text="음 그러니까 그게", observed=seen(p)).reply  # 실제 M2: 규칙 아님 → unknown
    assert unclear.template_id == CLARIFY_UNKNOWN and unclear.pending_question == question
    assert say(core, text="응", observed=seen(p)).reply.template_id == "ack.approved"
    assert status(core, p) == "approved"


def test_apology_and_not_ready_keep_question_other_replies_clear_it():
    core, trip, [p] = world()
    question = ask(core, p.id)
    assert say(core, FixedM2(intent(I.STOP_SUGGESTIONS))).reply.pending_question == question  # 처리 불가
    assert say(core, FixedM2(intent(I.HOLD, slots={"proposal_id": p.id})), observed=seen(p)).reply \
        .pending_question is None  # 보류에 답했다: 지운다
    # 질문은 지워졌다: 열린 1개를 보는 "응"은 승인이 아니라 확정할지 다시 묻는다.
    assert say(core, observed=seen(p)).reply.template_id == CONFIRM_COURSE and status(core, p) == "open"


def test_apology_after_two_stale_commits_keeps_question():
    core, trip, [p] = world()
    question = ask(core, p.id)
    bumps = []

    def route_(intent_, ctx):
        def compute(_):
            bumps.append(1)
            version = core.get_ledger(trip.id).version
            core.patch_conditions(trip.id, s.ConditionPatch(request_id="b-%d" % len(bumps), base_version=version,
                                                            set=[condition("k%d" % len(bumps))]))
        return Plan("ack.approved", compute=compute, apply=lambda ops, _: ops.patch_conditions(ops.basis.project([condition("v")], (), now=NOW)))

    # 조건 변경은 변경안을 stale로 만들어 질문도 무효가 되므로, 질문이 변경안에 묶이지 않은 경우로 본다.
    asker = say_turn(core)
    core.commit_turn(asker, None, s.TurnReply(template_id="ask", text="?",
                                              pending_question=question.model_copy(update={"kind": "other", "proposal_id": None})),
                     seen=core.turn_context(asker).seen_question)
    reply = say(core, FixedM2(intent()), route=route_).reply
    assert reply.template_id == "sorry.retry" and reply.pending_question.kind == "other"


# --- M2 선택과 템플릿 ---------------------------------------------------------------


@pytest.mark.parametrize("module", ["stub", "nlu"])
def test_every_pipeline_template_renders_in_both_m2(module):
    m2 = stubs.load("m2") if module == "stub" else nlu
    for template_id in TEMPLATE_IDS:
        rendered = m2.render(template_id, {"first": "A", "second": "B", "name": "C",
                                           "readback": "도착은 오후 3시까지", "theme": "D",
                                           "place": "G", "eta": "오후 5시", "direct": "오후 5시", "drive": "10",
                                           "stay": "20", "wait": "5", "limit": "오후 4시", "arrive": "오후 3시", "home": "오후 6시"})
        text = rendered.text if isinstance(rendered, s.TurnReply) else rendered
        assert text, template_id
    if module == "stub":
        unknown = m2.render("no.such.template", {})
        assert all(m2.render(t, {}) != unknown for t in TEMPLATE_IDS)


def test_stub_mode_selects_nlu_for_m2(monkeypatch):
    """STUB_MODE에서 m2를 빼면 진짜 규칙 계층(nlu)으로 "응"을 이해한다. 기본(stub)은 그대로 stub M2."""
    assert stubs.load("m2").__name__ == "stubs.m2"
    core, trip, [p] = world()
    ask(core, p.id)
    monkeypatch.setenv("STUB_MODE", "m3,m4,m5,m7")
    assert stubs.load("m2").__name__ == "nlu"
    turn_id = "mode-1"
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-mode", input_mode="voice",
                                  text="응", barge_in=False, observed=seen(p)))
    asyncio.run(Pipeline(core).run(turn_id))  # 기본 m2 선택(stubs.load("m2"))
    assert status(core, p) == "approved"
