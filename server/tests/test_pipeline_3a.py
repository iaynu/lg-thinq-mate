"""대화 파이프라인 단위 3-A: 직전 질문 유효 조건, 재확인 반복 문장, 번호 선택 본 것 확인, 기본 M2, 질문 결정 규칙."""

import asyncio
import dataclasses
import itertools

import pytest

import schemas as s
import stubs
from app import clock
from app.core import PENDING_QUESTION_TTL_S
from app.main import fixed_recommend, fixed_summary
from app.pipeline import (
    AFTER_QUESTION, ALREADY_DONE, ASK_WHICH, CLARIFY_DECISION, CLARIFY_NO_QUESTION, CONFIRM_COURSE, KEEP,
    NOT_READY, PRESS_CONFIRM, REREAD_LIST, Pipeline, question_for, route,
)
from test_pipeline_approve import FixedM2, I, intent, say, seen, status, world

_ids = itertools.count(1)


def asked(core, kind="approve_proposal", proposal_id=None):
    """질문을 실은 턴을 반영하고 (턴 ID, 질문)을 돌려준다."""
    turn_id = "q-%d" % next(_ids)
    question = s.PendingQuestion(question_id="ask." + kind, kind=kind, proposal_id=proposal_id)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask", text="?", pending_question=question))
    return turn_id, question


def context(core):
    turn_id = "c-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    return core.turn_context(turn_id)


def recommend_again(core, trip):
    version = core.get_ledger(trip.id).version
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % next(_ids), base_version=version),
                               fixed_recommend))


# --- ① 직전 질문 유효 조건 ----------------------------------------------------------


def test_question_kept_while_all_conditions_hold():
    core, trip, [p] = world()
    _, question = asked(core, proposal_id=p.id)
    ctx = context(core)
    assert ctx.pending_question == question and ctx.dropped_question is None


def test_question_of_cancelled_turn_is_dropped():
    """물은 턴이 취소됐으면 버린다(speaking 중 취소 포함)."""
    core, trip, [p] = world()
    turn_id, _ = asked(core, proposal_id=p.id)
    core.cancel_turn(turn_id, s.TurnCancel(reason="barge_in"))  # 말하는 중 끼어들기
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "turn_cancelled"


def test_question_expires_after_ttl(monkeypatch):
    core, trip, [p] = world()
    base = clock.monotonic()
    monkeypatch.setattr(clock, "monotonic", lambda: base)
    _, question = asked(core, proposal_id=p.id)
    monkeypatch.setattr(clock, "monotonic", lambda: base + PENDING_QUESTION_TTL_S - 0.5)
    assert context(core).pending_question == question
    monkeypatch.setattr(clock, "monotonic", lambda: base + PENDING_QUESTION_TTL_S + 0.5)
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "expired"
    assert PENDING_QUESTION_TTL_S == 60.0


def test_approval_question_without_target_is_dropped():
    core, trip, [p] = world()
    asked(core, proposal_id=None)
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "no_target"


def test_question_from_previous_trip_is_dropped():
    """이전 여행의 "더 볼까요?"가 새 여행에 묶이지 않는다."""
    core, trip, _ = world(n_open=0)
    asked(core, kind="more_candidates")
    core.end_trip(trip.id, s.TripEnd(request_id="end"), fixed_summary)
    new_trip = core.create_trip(s.TripCreate(request_id="trip-2", session_id="s"))
    asyncio.run(core.recommend(new_trip.id, s.RecommendRequest(request_id="rec-new", base_version=1), fixed_recommend))
    ctx = context(core)
    assert ctx.trip.id == new_trip.id and ctx.basis.list_version == 1  # 후보 버전은 우연히 같다
    assert ctx.pending_question is None and ctx.dropped_question == "other_trip"


def test_question_after_list_version_change_is_dropped():
    core, trip, _ = world(n_open=0)
    _, question = asked(core, kind="more_candidates")
    assert context(core).pending_question == question
    recommend_again(core, trip)
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "list_changed"


def test_question_rules_table_per_kind():
    """종류별 조건: 목적지 선택은 여행만 보고, 후보 목록이 바뀌어도 유효하다."""
    core, trip, _ = world(n_open=0)
    _, question = asked(core, kind="destination_choice")
    recommend_again(core, trip)
    assert context(core).pending_question == question


def test_dropped_question_makes_yes_not_bind():
    core, trip, [p] = world()
    turn_id, _ = asked(core, proposal_id=p.id)
    core.cancel_turn(turn_id, s.TurnCancel(reason="barge_in"))
    reply = say(core, observed=seen(p)).reply  # 질문이 없어진 "응": 열린 1개를 보고 있으니 확정할지 묻는다
    assert reply.template_id == CONFIRM_COURSE and status(core, p) == "open"


# --- ② 재확인 반복 상한 ------------------------------------------------------------


def test_repeated_reconfirm_with_mismatched_observed_says_press_confirm_then_yes_approves():
    core, trip, [p] = world()
    asked(core, proposal_id=p.id)
    first = say(core, observed=s.Observed()).reply
    assert first.template_id == CONFIRM_COURSE and first.pending_question.proposal_id == p.id
    second = say(core, observed=s.Observed(proposal_id="other")).reply
    assert second.template_id == PRESS_CONFIRM and second.text == "화면에서 확정을 눌러 주세요."
    assert second.pending_question == first.pending_question  # 질문 유지
    third = say(core, observed=s.Observed()).reply  # 횟수는 세지 않는다: 직전 질문만 본다
    assert third.template_id == PRESS_CONFIRM
    assert say(core, observed=seen(p)).reply.template_id == "ack.approved"
    assert status(core, p) == "approved"


def test_repeated_reconfirm_during_barge_in_says_after_question_then_yes_approves():
    core, trip, [p] = world()
    asked(core, proposal_id=p.id)
    first = say(core, observed=seen(p), barge_in=True).reply
    assert first.template_id == CONFIRM_COURSE
    second = say(core, observed=seen(p), barge_in=True).reply
    assert second.template_id == AFTER_QUESTION and second.text == "질문이 끝난 뒤에 말씀해 주세요."
    assert second.pending_question == first.pending_question
    assert say(core, observed=seen(p)).reply.template_id == "ack.approved"


def test_reconfirm_without_resolvable_target_asks_which():
    """대상을 정할 수 없으면 "이 코스로" 대신 "어느 변경안인지" 묻는다."""
    core, trip, [a, b] = world(n_open=2)
    ctx = context(core)
    untargeted = s.PendingQuestion(question_id="q", kind="approve_proposal")
    ctx = dataclasses.replace(ctx, pending_question=untargeted)
    plan = route(intent(confidence=0.5, source="llm"), ctx)
    assert plan.template_id == ASK_WHICH and plan.pending_question == KEEP


# --- ③ 번호 선택 본 것 확인 ---------------------------------------------------------


@pytest.mark.parametrize("observed,expected", [
    (s.Observed(list_version=1), NOT_READY),       # 일치: 계획 연결은 단위 4
    (s.Observed(list_version=2), REREAD_LIST),     # 불일치
    (s.Observed(), REREAD_LIST),                    # 빔
])
def test_select_candidate_needs_current_list_version(observed, expected):
    core, trip, _ = world(n_open=0)
    reply = say(core, FixedM2(intent(I.SELECT_CANDIDATE, slots={"ranks": [1]})), observed=observed).reply
    assert reply.template_id == expected


def test_select_candidate_with_real_m2_rereads_list_when_not_seen():
    core, trip, _ = world(n_open=0)
    assert say(core, text="1번").reply.template_id == REREAD_LIST
    assert say(core, text="1번", observed=s.Observed(list_version=1)).reply.template_id == NOT_READY


# --- ④ 기본 설정의 M2 ---------------------------------------------------------------


@pytest.mark.default_stub_mode
def test_default_setting_runs_real_m2_through_approval(monkeypatch):
    monkeypatch.delenv("STUB_MODE", raising=False)
    assert stubs.load("m2").__name__ == "nlu" and stubs.load("m4").__name__ == "stubs.m4"
    core, trip, [p] = world()
    asked(core, proposal_id=p.id)
    turn_id = "default-1"
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-default", input_mode="voice",
                                  text="응 그렇게 해", barge_in=False, observed=seen(p)))
    asyncio.run(Pipeline(core).run(turn_id))  # m2를 주입하지 않는다: 기본 선택
    last = [e for e in core.bus.history("s") if e.type == "turn.state"][-1].data
    assert last.reply.template_id == "ack.approved" and status(core, p) == "approved"
    metric = [e for e in core.metrics.all() if e.type == "turn_completed"][-1]
    assert metric.payload["understand_source"] == "rule"


# --- ⑤ 질문 결정 규칙: 열린 변경안이 있으면 승인 질문을 덮어쓰지 않는다 ---------------------


MORE = s.PendingQuestion(question_id="ask.more_candidates", kind="more_candidates")


def test_new_non_approval_question_does_not_override_approval_question():
    core, trip, [p] = world()
    _, approval = asked(core, proposal_id=p.id)
    ctx = context(core)
    assert question_for(MORE, ctx) == approval  # 승인 질문을 그대로 둔다


def test_new_non_approval_question_is_dropped_while_proposal_open_without_question():
    core, trip, [p] = world()
    assert question_for(MORE, context(core)) is None


def test_new_question_is_kept_without_open_proposal_and_approval_question_always():
    core, trip, _ = world(n_open=0)
    ctx = context(core)
    assert question_for(MORE, ctx) == MORE
    approval = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="x")
    core2, trip2, [p] = world()
    assert question_for(approval, context(core2)) == approval
    assert question_for(KEEP, ctx) is None and question_for(None, ctx) is None


# --- ⑥ 작은 문장 2건 ---------------------------------------------------------------


def test_yes_after_screen_approval_says_already_done():
    core, trip, [p] = world()
    asked(core, proposal_id=p.id)
    core.decide(p.id, "touch-ok", 0, "approve", "touch", "fp-ok")  # 화면에서 승인
    reply = say(core, observed=seen(p)).reply
    assert reply.template_id == ALREADY_DONE and reply.text == "그 변경안은 이미 처리됐어요."
    assert itinerary_version_is(core, trip, 1)


def itinerary_version_is(core, trip, version):
    return core.store.get_trip(trip.id).trip.itinerary_version == version


def test_low_confidence_reject_says_unsure_not_misheard():
    core, trip, [p] = world()
    _, question = asked(core, proposal_id=p.id)
    reply = say(core, FixedM2(intent(I.REJECT, 0.6, "llm")), observed=seen(p)).reply
    assert reply.template_id == CLARIFY_DECISION and "잘 못 들었어요" not in reply.text
    assert reply.pending_question == question and status(core, p) == "open"
    assert CLARIFY_NO_QUESTION != CLARIFY_DECISION
