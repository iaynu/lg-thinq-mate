"""서버 ②-A: 대기 질문을 세션 상태로 옮기고, 반영(commit_turn)이 "질문 유지 / 새 질문 / 질문 없음"을 구분한다.

막는 구멍 둘(PR #25·#26 Fable 검토, 마일스톤 M-18·M-19):
(가) 유효 시간 경계를 걸친 턴이 질문을 "유지"로 반영하면 시간이 다시 시작됐다(처음 물은 지 110초 뒤 "응"이 승인됨).
(나) 상태가 바뀐 뒤 늦게 반영된 "질문 유지"가 버려져야 할 질문을 되살렸다(조건 버전 변경, 모드 일상↔여행 왕복).
원칙: 유지면 처음 시각과 물은 때의 버전을 그대로 두고, 그사이 질문이 만료·교체·삭제됐으면 되살리지 않는다.
새로 물을 때만 지금 값으로 찍는다. 턴은 시작할 때 본 질문(TurnContext.seen_question)을 반영 때 넘긴다.

PR #29 Fable 검토 반영: 파이프라인이 유지·묻기·없음을 직접 넘긴다. 버려진 유지와 반영 뒤 죽은 질문은 응답에서
뺀다. 턴은 자기가 본 질문만 유지하거나 지울 수 있다(못 본 질문은 새 질문으로 교체할 때만 바뀐다). seen은 필수.
승인 질문은 (종류, 변경안)이 같으면 같은 질문이다.
"""

import asyncio
import itertools

import pytest

import nlu
import schemas as s
from app import clock
from app.core import KEEP_QUESTION, NO_QUESTION, PENDING_QUESTION_TTL_S
from app.errors import ApiError
from app.pipeline import CONFIRM_COURSE, KEEP, NOT_READY as NOT_READY_TEMPLATE, Pipeline, Plan, route as default_route
from test_pipeline_approve import ask, seen, status, world

I = s.IntentType
TTL = PENDING_QUESTION_TTL_S
_ids = itertools.count(1)


@pytest.fixture
def at(monkeypatch):
    """at(초): 단조 시계를 기준 시각 + 초로 고정한다."""
    base = clock.monotonic()

    def move(seconds):
        monkeypatch.setattr(clock, "monotonic", lambda: base + seconds)
    move(0)
    return move


class HookM2:
    """규칙 M2(nlu)로 이해·문장을 만들고, 문장을 만들 때(반영 직전) hook을 한 번 부른다."""

    def __init__(self, hook=None):
        self.hook, self.called = hook, False

    async def understand(self, text, ctx):
        return await nlu.understand(text, ctx)

    async def render(self, template_id, values):
        if self.hook and not self.called:
            self.called = True
            self.hook(template_id)
        return nlu.render(template_id, values)


def run_turn(core, text, observed=None, barge_in=False, hook=None, route=None):
    """턴 하나를 파이프라인으로 끝까지 돌리고 그 턴 기록을 돌려준다."""
    turn_id = "q-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=barge_in, observed=observed or s.Observed()))
    kwargs = {"route": route} if route else {}
    m2 = HookM2(hook)
    asyncio.run(Pipeline(core, m2=lambda: m2, **kwargs).run(turn_id))
    return core.turn_record(turn_id)


def mumble(core, hook=None, **kwargs):
    """알아듣지 못한 말: 되묻기(직전 질문 유지)."""
    return run_turn(core, "음 그러니까 그게", hook=hook, **kwargs)


def change_mode(core, mode):
    core.change_mode("s", s.ModeChange(request_id="m-%d" % next(_ids), mode=mode))


def change_conditions(core, trip):
    version = core.get_ledger(trip.id).version
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="cond-%d" % next(_ids), base_version=version, set=[
        s.TripConditionInput(key="parking", value="주차 쉬운 곳", scope="trip", source="touch")]))


def pending(core):
    """지금 새 턴이 보는 직전 질문(턴을 만들어 문맥만 읽는다)."""
    turn_id = "peek-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    ctx = core.turn_context(turn_id)
    core.cancel_turn(turn_id, s.TurnCancel(reason="new_request"))
    return ctx


def destination_choice(core):
    turn_id = "dc-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    question = s.PendingQuestion(question_id="destination_choice:" + turn_id, kind="destination_choice",
                                 choices=[{"value": "kakao:1", "label": "양평역"},
                                          {"value": "kakao:2", "label": "양평시장"}])
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask", text="어디로 갈까요?", pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return question


# --- 구멍 (가): 유효 시간 경계를 걸친 "질문 유지" ------------------------------------------------


def test_hole_a_keep_across_ttl_boundary_does_not_restart_time(at):
    """50초에 시작한 턴이 70초에 질문을 유지로 반영해도 시간은 0초부터다. 110초의 "응"은 승인이 아니다."""
    core, trip, [p] = world()
    question = ask(core, p.id)
    at(50)
    kept = mumble(core, hook=lambda _t: at(70))  # 문맥은 50초(유효), 반영은 70초(이미 만료)
    # 들리는 문장은 되묻기지만, 버려진 질문은 응답에서 뺀다(응답의 질문 = 서버가 기다리는 질문)
    assert kept.question_outcome == "keep_dropped" and kept.reply.pending_question is None and question
    at(110)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


def test_hole_a_session_has_no_question_after_late_keep(at):
    core, trip, [p] = world()
    ask(core, p.id)
    at(50)
    mumble(core, hook=lambda _t: at(70))
    at(75)
    ctx = pending(core)
    assert ctx.pending_question is None


# --- 구멍 (나): 상태가 바뀐 뒤 늦게 반영된 "질문 유지" ------------------------------------------


def test_hole_b_keep_after_condition_change_does_not_revive_destination_choice():
    core, trip, _ = world()
    destination_choice(core)
    mumble(core, hook=lambda _t: change_conditions(core, trip))  # 처리 중 조건 버전이 바뀜
    ctx = pending(core)
    assert ctx.pending_question is None


def test_hole_b_keep_after_mode_round_trips_does_not_revive_approval():
    """처리 중 모드가 일상→여행으로 두 번 바뀐 뒤(지금은 다시 여행) 유지로 반영돼도 질문은 되살아나지 않는다."""
    core, trip, [p] = world()
    ask(core, p.id)

    def round_trips(_template_id):
        for mode in ("daily", "travel", "daily", "travel"):
            change_mode(core, mode)
    kept = mumble(core, hook=round_trips)
    assert core.get_session("s").mode == "travel"
    assert kept.question_outcome == "keep_dropped" and kept.reply.pending_question is None
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


# --- 유효 시간 경계: 59초 안의 "응"은 승인, 만료 뒤는 아님 ------------------------------------


@pytest.mark.parametrize("second,approved", [(TTL - 1, True), (TTL + 1, False)])
def test_yes_within_ttl_is_approved_after_it_is_not(at, second, approved):
    core, trip, [p] = world()
    ask(core, p.id)
    at(second)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == ("approved" if approved else "open")


@pytest.mark.parametrize("second,approved", [(TTL - 1, True), (TTL + 1, False)])
def test_keep_inside_ttl_keeps_first_time(at, second, approved):
    """30초의 되묻기(유지)는 시간을 늘리지 않는다: 59초 "응"은 승인, 61초 "응"은 아니다."""
    core, trip, [p] = world()
    ask(core, p.id)
    at(30)
    kept = mumble(core)
    assert kept.question_outcome == "keep"
    at(second)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == ("approved" if approved else "open")


def test_yes_after_mode_change_is_not_approval():
    core, trip, [p] = world()
    ask(core, p.id)
    change_mode(core, "daily")
    change_mode(core, "travel")
    assert pending(core).dropped_question == "mode_changed"
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "open"


# --- 세 갈래 구분 --------------------------------------------------------------------------


def test_outcomes_new_keep_none(at):
    core, trip, [p] = world()
    question = ask(core, p.id)
    asked = core.store.get_session("s").question
    assert asked.question == question and asked.asked_at == clock.monotonic()
    at(20)
    kept = mumble(core)
    assert kept.question_outcome == "keep"
    after = core.store.get_session("s").question
    assert (after.asked_by, after.asked_at, after.mode_version, after.condition_version) == \
        (asked.asked_by, asked.asked_at, asked.mode_version, asked.condition_version)
    assert after.spoken_by == kept.turn.id  # 마지막으로 실은 턴만 바뀐다
    turn_id = "n-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ack", text="네."),
                     seen=core.turn_context(turn_id).seen_question)
    assert core.turn_record(turn_id).question_outcome is None
    assert core.store.get_session("s").question is None
    ask(core, p.id)
    assert core.store.get_session("s").question.asked_by != asked.asked_by  # 새 질문: 새 인스턴스


def test_same_shape_asked_by_a_turn_that_saw_nothing_is_new(at):
    """만료 뒤 시작한 턴이 같은 모양의 질문을 물으면 새 질문이다(새 시간)."""
    core, trip, [p] = world()
    ask(core, p.id)
    at(TTL + 1)
    ctx = pending(core)
    assert ctx.seen_question.question is None  # 걸려 있지만 무효
    ask(core, p.id)
    assert core.store.get_session("s").question.asked_at == clock.monotonic()


# --- 동시 도착: 같은 질문을 본 두 턴 -------------------------------------------------------------


def _two_turns_seeing(core):
    contexts = []
    for _ in range(2):
        turn_id = "c-%d" % next(_ids)
        core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                      barge_in=False))
        contexts.append(core.turn_context(turn_id))
    assert contexts[0].seen_question.question is not None
    assert contexts[0].seen_question == contexts[1].seen_question
    return contexts


def _commit(core, ctx, question, action=None):
    core.commit_turn(ctx.turn.id, None, s.TurnReply(template_id="t", text="?", pending_question=question),
                     seen=ctx.seen_question, question=action)
    return core.turn_record(ctx.turn.id)


def test_concurrent_both_keep_keeps_first_time(at):
    core, trip, [p] = world()
    question = ask(core, p.id)
    first = core.store.get_session("s").question
    at(30)
    a, b = _two_turns_seeing(core)
    at(40)
    assert _commit(core, b, question, KEEP_QUESTION).question_outcome == "keep"
    at(50)
    assert _commit(core, a, question, KEEP_QUESTION).question_outcome == "keep"
    assert core.store.get_session("s").question.asked_at == first.asked_at
    at(TTL + 1)
    assert pending(core).dropped_question == "expired"


@pytest.mark.parametrize("other", ["new_question", "no_question"])
def test_concurrent_keep_after_replace_or_delete_is_dropped(at, other):
    """먼저 반영된 턴이 질문을 바꾸거나 지웠으면, 늦게 반영된 "유지"는 옛 질문을 되살리지 않는다.
    먼저 걸린 새 질문은 늦은 턴이 본 적 없는 질문이라 지우지도 않는다."""
    core, trip, [p] = world()
    question = ask(core, p.id)
    a, b = _two_turns_seeing(core)
    replaced = s.PendingQuestion(question_id="ask.other", kind="other")
    _commit(core, b, replaced if other == "new_question" else None)
    late = _commit(core, a, question, KEEP_QUESTION)
    assert late.question_outcome == "keep_dropped" and late.reply.pending_question is None
    left = core.store.get_session("s").question
    assert (left.question if left else None) == (replaced if other == "new_question" else None)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "open"


def test_keep_after_same_shape_reasked_as_new_instance_is_dropped(at):
    """그사이 만료 뒤 다른 턴이 같은 모양의 질문을 새로 물었다(새 인스턴스). 옛 인스턴스를 본 턴의 유지는
    버려지고(교체), 새 인스턴스는 그 턴이 본 적 없는 질문이라 그대로 남는다."""
    core, trip, [p] = world()
    question = ask(core, p.id)
    at(50)
    a, = _two_turns_seeing(core)[:1]
    at(TTL + 1)
    ask(core, p.id)  # 새 인스턴스(새 시간)
    fresh = core.store.get_session("s").question
    assert _commit(core, a, question, KEEP_QUESTION).question_outcome == "keep_dropped"
    assert core.store.get_session("s").question == fresh


# --- 취소·끼어들기와 겹침 ---------------------------------------------------------------------


def test_cancelled_turn_does_not_touch_session_question(at):
    core, trip, [p] = world()
    question = ask(core, p.id)
    before = core.store.get_session("s").question
    at(50)
    a, = _two_turns_seeing(core)[:1]
    core.cancel_turn(a.turn.id, s.TurnCancel(reason="new_request"))
    at(55)
    with pytest.raises(ApiError) as failed:
        _commit(core, a, question)
    assert failed.value.code == s.ErrorCode.TURN_CANCELLED
    assert core.store.get_session("s").question == before


def _confirm_course(core, p):
    """"이 코스로 확정할까요?"(CONFIRM_COURSE)를 물은 턴."""
    turn_id = "cc-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    question = s.PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=p.id)
    core.commit_turn(turn_id, None, s.TurnReply(template_id=CONFIRM_COURSE, text="?", pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return turn_id, question


@pytest.mark.parametrize("second,approved", [(TTL - 1, True), (TTL + 1, False)])
def test_barge_in_reconfirm_keeps_first_time(at, second, approved):
    """끼어들어 "응": 같은 대상 재확인이라 질문을 유지한다(시간 이어짐). 끊은 턴 다음의 "응"은 그 시간 안에서만 승인."""
    core, trip, [p] = world()
    asker, question = _confirm_course(core, p)
    at(30)
    core.cancel_turn(asker, s.TurnCancel(reason="barge_in"))
    barged = run_turn(core, "응", observed=seen(p), barge_in=True)
    # 같은 대상 재확인은 "묻기"다. 본 질문이 아직 유효한 같은 질문이라 처음 시각만 이어받는다
    assert barged.reply.pending_question == question and barged.question_outcome == "reask"
    assert status(core, p) == "open"
    at(second)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == ("approved" if approved else "open")


def test_kept_question_interrupted_later_is_dropped_for_others(at):
    """유지로 반영한 턴이 말하는 중 끊기면, 끊은 턴이 아닌 다음 턴에게 질문은 없다."""
    core, trip, [p] = world()
    ask(core, p.id)
    at(10)
    kept = mumble(core)
    core.cancel_turn(kept.turn.id, s.TurnCancel(reason="barge_in"))
    at(20)
    assert pending(core).dropped_question == "turn_cancelled"


# --- STALE 재시도와 겹침 ---------------------------------------------------------------------


def _other_question(core):
    turn_id = "oq-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    question = s.PendingQuestion(question_id="ask.other", kind="other")  # 여행·모드에만 묶임(조건 변경과 무관)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask", text="?", pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return question


def stale_route(core, trip, at, moves):
    """시도마다 계산 중 시계를 moves[n]초로 옮기고 조건을 올려 반영이 STALE_VERSION이 되게 한다(질문은 유지)."""
    from gate_helpers import NOW, condition
    calls = []

    def route_(intent_, ctx):
        calls.append(1)
        n = len(calls)

        def compute(_ctx):
            at(moves[n - 1])
            version = core.get_ledger(trip.id).version
            core.patch_conditions(trip.id, s.ConditionPatch(request_id="bump-%d-%d" % (n, next(_ids)),
                                                            base_version=version, set=[condition("k%d" % n)]))
        return Plan("ack.approved", pending_question=KEEP, compute=compute,
                    apply=lambda ops, _c: ops.patch_conditions(ops.basis.project([condition("v")], (), now=NOW)))
    return route_


def test_stale_retry_inside_ttl_keeps_first_time(at):
    """재시도는 문맥을 다시 읽어도 같은 질문 인스턴스를 보므로 유지다(사과 문장, 처음 시각 그대로)."""
    core, trip, _ = world()
    question = _other_question(core)
    at(50)
    record = run_turn(core, "응", route=stale_route(core, trip, at, [52, 55]))
    assert record.reply.template_id == "sorry.retry" and record.reply.pending_question == question
    assert record.question_outcome == "keep"
    at(TTL + 1)
    assert pending(core).dropped_question == "expired"


def test_stale_retry_across_ttl_boundary_does_not_revive(at):
    """두 번째 문맥(55초)은 질문을 봤지만 사과를 반영한 70초에는 만료: 되살리지 않는다."""
    core, trip, _ = world()
    _other_question(core)
    at(50)
    record = run_turn(core, "응", route=stale_route(core, trip, at, [55, 70]))
    assert record.reply.template_id == "sorry.retry" and record.reply.pending_question is None
    assert record.question_outcome == "keep_dropped"
    at(75)
    assert pending(core).pending_question is None


def test_stale_retry_context_after_expiry_sees_nothing(at):
    """재시도 문맥이 이미 만료 뒤면 그 턴은 질문을 보지 못했다: 응답에도 싣지 않는다."""
    core, trip, _ = world()
    _other_question(core)
    at(50)
    record = run_turn(core, "응", route=stale_route(core, trip, at, [70, 72]))
    assert record.reply.pending_question is None and record.question_outcome is None
    assert core.store.get_session("s").question is None


# --- 내부 칸이 밖으로 새지 않음 ----------------------------------------------------------------


INTERNAL = {"asked_by", "asked_at", "spoken_by", "question_outcome", "seen_question"}


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def test_session_question_does_not_leak(at):
    core, trip, [p] = world()
    ask(core, p.id)
    at(10)
    mumble(core)
    state = core.get_session("s").model_dump(mode="json")
    assert "question" not in state and not INTERNAL & set(_keys(state))
    for event in core.bus.history("s"):
        assert not INTERNAL & set(_keys(event.model_dump(mode="json")))
    for metric in core.metrics.all():
        assert not INTERNAL & set(_keys(metric.model_dump(mode="json")))


# --- PR #29 검토 반영 ---------------------------------------------------------------------------


def test_seen_is_required():
    """seen 기본값은 "반영 순간의 질문을 봤다"로 쳐서 구멍 (가)를 그대로 가졌다: 기본값을 두지 않는다."""
    core, trip, [p] = world()
    turn_id = "r-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    with pytest.raises(TypeError):
        core.commit_turn(turn_id, None, s.TurnReply(template_id="ack", text="네."))


def test_turn_that_saw_nothing_does_not_clear_question_set_meanwhile():
    """질문이 걸리기 전에 시작한 턴이 질문 없음으로 반영해도, 그사이 걸린(못 본) 질문은 남는다."""
    core, trip, [p] = world()
    turn_id = "blind-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    ctx = core.turn_context(turn_id)
    assert ctx.seen_question is None
    question = ask(core, p.id)  # 그사이 다른 턴이 질문을 건다
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ack", text="네."), seen=ctx.seen_question,
                     question=NO_QUESTION)
    assert core.store.get_session("s").question.question == question
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "approved"


def test_turn_that_saw_dead_question_clears_it():
    """끊긴 질문을 본(그래서 무효로 본) 다음 턴이 질문 없음으로 반영하면 그 질문은 지워진다.
    그 뒤 끼어드는 턴이 옛 끊긴 질문을 끊긴 질문으로 다시 보지 않는다."""
    core, trip, [p] = world()
    turn_id, _ = _confirm_course(core, p)
    core.cancel_turn(turn_id, s.TurnCancel(reason="barge_in"))
    other = run_turn(core, "추천 그만")  # 끼어들기가 아닌 다음 턴: 끊긴 질문은 무효
    assert other.reply.pending_question is None
    assert core.store.get_session("s").question is None
    core.cancel_turn(other.turn.id, s.TurnCancel(reason="barge_in"))
    run_turn(core, "응", observed=seen(p), barge_in=True)
    assert status(core, p) == "open"


def test_reconfirm_after_seen_question_vanished_is_a_new_question(at):
    """같은 대상 재확인("이 코스로 확정할까요?")은 묻기다. 본 질문이 반영 전에 만료됐으면 새 질문(새 시간)으로 찍힌다."""
    core, trip, [p] = world()
    asker, question = _confirm_course(core, p)
    at(50)
    core.cancel_turn(asker, s.TurnCancel(reason="barge_in"))
    barged = run_turn(core, "응", observed=seen(p), barge_in=True, hook=lambda _t: at(70))
    assert barged.question_outcome == "new" and barged.reply.pending_question == question
    asked = core.store.get_session("s").question
    assert asked.asked_by == barged.turn.id and asked.asked_at == clock.monotonic()
    at(70 + TTL - 1)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == "approved"


def test_kept_question_made_dead_by_own_apply_is_removed_from_reply():
    """이 턴의 반영이 조건을 바꿔 다음 턴에서 버려질 유지 질문(목적지 보기)은 응답에서 뺀다."""
    from gate_helpers import NOW, condition
    core, trip, _ = world()
    destination_choice(core)

    def route_(intent_, ctx):
        return Plan(NOT_READY_TEMPLATE, pending_question=KEEP,
                    apply=lambda ops, _c: ops.patch_conditions(ops.basis.project([condition("v")], (), now=NOW)))
    record = run_turn(core, "음", route=route_)
    assert record.question_outcome == "keep_dropped" and record.reply.pending_question is None
    assert core.store.get_session("s").question is None


def test_kept_question_still_valid_after_own_apply_stays():
    """조건과 무관한 질문(other: 여행·모드에만 묶임)은 이 턴이 조건을 바꿔도 유지된다."""
    from gate_helpers import NOW, condition
    core, trip, _ = world()
    question = _other_question(core)

    def route_(intent_, ctx):
        return Plan(NOT_READY_TEMPLATE, pending_question=KEEP,
                    apply=lambda ops, _c: ops.patch_conditions(ops.basis.project([condition("v")], (), now=NOW)))
    record = run_turn(core, "음", route=route_)
    assert record.question_outcome == "keep" and record.reply.pending_question == question


@pytest.mark.parametrize("second,approved", [(TTL - 1, True), (TTL + 1, False)])
def test_low_confidence_first_reconfirm_does_not_gain_time(at, second, approved):
    """"이대로 확정할까요?" 뒤 확신 낮은 "응" → "이 코스로 확정할까요?"(question_id가 다름). 같은 변경안의 승인
    질문이라 처음 시각을 이어받는다: 60초를 더 얻지 않는다."""
    core, trip, [p] = world()
    ask(core, p.id)
    at(30)
    low = run_turn(core, "응", observed=seen(p), route=lambda i, c: default_route(
        i.model_copy(update={"confidence": 0.5}), c))
    assert low.reply.template_id == CONFIRM_COURSE and low.question_outcome == "reask"
    assert status(core, p) == "open"
    at(second)
    run_turn(core, "응", observed=seen(p))
    assert status(core, p) == ("approved" if approved else "open")
