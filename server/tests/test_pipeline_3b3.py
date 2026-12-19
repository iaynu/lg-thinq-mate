"""대화 파이프라인 단위 3-B3(계약 무관 부분): 동기 엔진은 스레드에서·남은 시간 기준 제한 시간,
낡은 변경안 알림, 외부 모듈 오류 문장, 엔진 실패 집계."""

import asyncio
import itertools
import time

import pytest

import nlu
import schemas as s
from app import clock, core as core_module, pipeline
from app.core import _call
from app.errors import ApiError
from app.main import fixed_plan, fixed_recommend
from app.pipeline import (
    ALREADY_DONE, COND_ENGINE_FAILED, REC_ENGINE_FAILED, REC_MANY, STALE_CLOSED, Pipeline, engine_limit,
    recommend_compute,
)
from gate_helpers import condition, fresh_core, plan

I = s.IntentType
_ids = itertools.count(1)


# --- 도구 ----------------------------------------------------------------------


class FixedM2:
    def __init__(self, intent):
        self.intent = intent

    async def understand(self, text, ctx):
        return self.intent

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def change(*keys, type_=I.SET_CONDITION):
    return s.Intent(type=type_, slots={"conditions": [{"key": k, "value": "v-" + k} for k in keys]},
                    confidence=1.0, source="llm")


def yes(proposal_id=None):
    slots = {"proposal_id": proposal_id} if proposal_id else {}
    return s.Intent(type=I.APPROVE, slots=slots, confidence=1.0, source="rule")


def new_turn(core, session="s", observed=None):
    turn_id = "t-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id=session, request_id="req-" + turn_id, input_mode="voice",
                                  text="말", barge_in=False, observed=observed or s.Observed()))
    return turn_id


def say(core, intent, turn_id=None, observed=None, **kwargs):
    turn_id = turn_id or new_turn(core, observed=observed)
    asyncio.run(Pipeline(core, m2=lambda: FixedM2(intent), **kwargs).run(turn_id))
    return turn_id, core.turn_record(turn_id).reply


def ask(core, proposal_id):
    """변경안 승인을 물은 턴을 반영한다."""
    turn_id = new_turn(core)
    question = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id=proposal_id)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.approve_proposal", text="이대로 확정할까요?",
                                                pending_question=question), seen=core.turn_context(turn_id).seen_question)
    return question


def engine(monkeypatch, fn):
    monkeypatch.setattr(pipeline, "m4_recommend", fn)


def raising(code):
    def fn(_ledger):
        raise ApiError(code, "engine")
    return fn


def trip_state(core, trip):
    record = core.store.get_trip(trip.id)
    return record.ledger.version, record.trip.list_version


def completed(core, turn_id):
    request_id = core.turn(turn_id).request_id
    return [e for e in core.metrics.all() if e.type == "turn_completed" and e.request_id == request_id]


def sleepy(seconds):
    """실제로 seconds초 동안 막히는 동기 recommend."""
    def fn(ledger):
        time.sleep(seconds)
        return fixed_recommend(ledger)
    return fn


# === 1. 동기 엔진은 스레드에서, 제한 시간은 남은 시간 기준 ==============================


def test_sync_engine_is_cut_by_engine_timeout(monkeypatch):
    """3초 걸리는 동기 recommend도 제한 시간(여기선 0.3초)에 끊기고 조건만 반영한다."""
    core, trip = fresh_core()
    monkeypatch.setattr(pipeline, "ENGINE_TIMEOUT_S", 0.3)
    engine(monkeypatch, sleepy(3.0))
    turn_id = new_turn(core)

    async def timed():
        started = time.perf_counter()
        await Pipeline(core, m2=lambda: FixedM2(change("place_type"))).run(turn_id)
        return time.perf_counter() - started

    # 턴은 0.3초 뒤 끝난다(스레드가 끝나기를 기다리지 않는다). asyncio.run은 끝낼 때 남은 스레드를 기다리므로
    # 시간은 이벤트 루프 안에서 잰다. 서버는 루프가 계속 돌아 이 기다림이 없다.
    elapsed = asyncio.run(timed())
    assert elapsed < 2.0  # 엔진(3초)을 기다리지 않았다(부하가 커도 같은 결과가 되게 넉넉히)
    reply = core.turn_record(turn_id).reply
    assert reply.template_id == COND_ENGINE_FAILED + ".timeout"
    assert trip_state(core, trip) == (2, 1)
    assert completed(core, turn_id)[0].payload["engine_error"] == "timeout"


async def _run_with_cancel(core, turn_id, other_id):
    """turn_id를 파이프라인으로 돌리는 동안 0.05초 뒤 다른 턴 둘(other_id, turn_id)을 취소하고,
    취소가 실제로 처리된 시각(시작부터 초)을 돌려준다."""
    started = time.perf_counter()
    cancelled_at = {}

    async def canceller():
        await asyncio.sleep(0.05)
        core.cancel_turn(other_id, s.TurnCancel(reason="user"))
        cancelled_at["other"] = time.perf_counter() - started
        core.cancel_turn(turn_id, s.TurnCancel(reason="user"))
        cancelled_at["self"] = time.perf_counter() - started

    await asyncio.gather(Pipeline(core, m2=lambda: FixedM2(change("place_type"))).run(turn_id), canceller())
    return cancelled_at


def test_sync_engine_does_not_delay_other_cancels(monkeypatch):
    """3초짜리 동기 recommend가 도는 동안에도 다른 요청의 취소가 바로 처리된다(이벤트 루프가 막히지 않는다).
    계산 중 취소된 턴은 조건도 후보도 남기지 않는다."""
    core, trip = fresh_core()
    engine(monkeypatch, sleepy(3.0))
    other = new_turn(core, session="s2")
    turn_id = new_turn(core)
    cancelled_at = asyncio.run(_run_with_cancel(core, turn_id, other))
    assert cancelled_at["other"] < 1.5 and cancelled_at["self"] < 1.5  # 엔진(3초)이 끝나기를 기다리지 않았다
    assert core.turn(other).state == "cancelled" and core.turn(turn_id).state == "cancelled"
    assert trip_state(core, trip) == (1, 1)


def test_blocking_call_would_delay_cancels(monkeypatch):
    """대조군: 스레드 없이 부르면(예전 _call) 취소가 동기 함수가 끝날 때까지 밀린다. 위 테스트가 의미 있음을 보인다."""
    core, trip = fresh_core()
    engine(monkeypatch, sleepy(3.0))
    monkeypatch.setattr(pipeline, "call_engine", lambda fn, *args, timeout_s=None: _call(fn, *args))
    other = new_turn(core, session="s2")
    turn_id = new_turn(core)
    cancelled_at = asyncio.run(_run_with_cancel(core, turn_id, other))
    assert cancelled_at["other"] >= 2.9


def test_engine_limit_uses_remaining_turn_time(monkeypatch):
    """엔진 제한 시간은 ENGINE_TIMEOUT_S(1.0)와 (턴에 남은 시간 − 여유 0.5초) 중 작은 값이다."""
    assert engine_limit() == pipeline.ENGINE_TIMEOUT_S  # 파이프라인 밖: 남은 시간 없음
    token = pipeline._TURN_DEADLINE.set(clock.monotonic() + 0.8)
    try:
        assert 0.2 < engine_limit() <= 0.8 - pipeline.ENGINE_RESERVE_S
        core, trip = fresh_core()

        async def timed():
            started = time.perf_counter()
            result = await recommend_compute(core.get_ledger(trip.id), sleepy(3.0))(None)
            return result, time.perf_counter() - started

        result, elapsed = asyncio.run(timed())
        assert result.error == "timeout" and elapsed < 1.5  # 엔진(3초)을 기다리지 않고 남은 시간 안에서 끊었다
    finally:
        pipeline._TURN_DEADLINE.reset(token)


def test_engine_not_called_when_no_time_left():
    calls = []
    token = pipeline._TURN_DEADLINE.set(clock.monotonic() - 1)
    try:
        core, trip = fresh_core()
        result = asyncio.run(recommend_compute(core.get_ledger(trip.id), lambda l: calls.append(l))(None))
    finally:
        pipeline._TURN_DEADLINE.reset(token)
    assert result.error == "timeout" and calls == []


def test_pipeline_passes_remaining_time_to_engine(monkeypatch):
    """파이프라인 안에서 엔진(스레드)이 보는 제한 시간은 턴 전체 시간보다 작다."""
    core, trip = fresh_core()
    seen = []

    def recommend(ledger):
        seen.append(engine_limit())  # 스레드에서도 턴의 마감 시각을 본다(contextvars 복사)
        return fixed_recommend(ledger)

    engine(monkeypatch, recommend)
    say(core, change("place_type"), timeout_s=0.8)
    assert len(seen) == 1 and 0 < seen[0] < 0.8


def test_engine_gets_copies_not_store_objects(monkeypatch):
    """스레드의 계산은 복사본을 받는다: 바꿔도 저장소는 그대로다."""
    core, trip = fresh_core()
    stored = core.store.get_trip(trip.id).ledger

    def meddling(ledger):
        assert ledger is not stored
        ledger.version = 999
        return fixed_recommend(ledger)

    engine(monkeypatch, meddling)
    _, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.template_id == REC_MANY
    assert core.get_ledger(trip.id).version == 1


def test_rest_recommend_runs_sync_engine_in_thread():
    """REST 추천도 동기 계산을 스레드에서 돌린다: 그동안 다른 요청의 취소가 막히지 않는다."""
    core, trip = fresh_core()
    other = new_turn(core, session="s2")

    async def scenario():
        started = time.perf_counter()
        body = s.RecommendRequest(request_id="rec-2", base_version=1)
        task = asyncio.ensure_future(core.recommend(trip.id, body, sleepy(0.5)))
        await asyncio.sleep(0.05)
        core.cancel_turn(other, s.TurnCancel(reason="user"))
        at = time.perf_counter() - started
        await task
        return at

    assert asyncio.run(scenario()) < 0.4
    assert core.store.get_trip(trip.id).trip.list_version == 2


def test_rest_plan_gets_copies():
    core, trip = fresh_core()
    stored = core.store.get_trip(trip.id)

    def planning(stops, snapshot):
        assert snapshot is not stored.ledger and stops[0] is not stored.candidates[0]
        snapshot.conditions.clear()
        return fixed_plan(stops, snapshot)

    body = s.ItineraryCreate(request_id="plan", trip_id=trip.id, candidate_ids=["candidate-stub-1"], list_version=1)
    assert asyncio.run(core.create_itinerary(body, planning)).proposal.status == "open"


# === 2. 낡은 변경안 알림 ===========================================================


def test_closing_turn_says_so_and_drops_the_approval_question():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask(core, proposal.id)
    _, reply = say(core, change("place_type"))
    assert reply.text.startswith("조건이 바뀌어 그 안은 닫았어요.")
    assert reply.pending_question is None
    assert core.store.get_proposal(proposal.id).status == "stale"
    assert core.turn_context(new_turn(core)).pending_question is None  # 승인 질문이 남지 않는다


def test_engine_failure_while_closing_drops_the_approval_question(monkeypatch):
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask(core, proposal.id)
    engine(monkeypatch, raising(s.ErrorCode.PROVIDER_UNAVAILABLE))
    _, reply = say(core, change("place_type"))
    assert reply.text.startswith("조건이 바뀌어 그 안은 닫았어요.")
    assert reply.pending_question is None


def test_answer_to_question_closed_by_condition_change():
    """승인 질문 뒤 다른 곳(REST)에서 조건이 바뀌어 변경안이 stale: "응"에 닫은 까닭을 말한다."""
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask(core, proposal.id)
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="p", base_version=1, set=[condition("x")]))
    _, reply = say(core, yes(proposal.id), observed=s.Observed(proposal_id=proposal.id))
    assert reply.template_id == STALE_CLOSED and reply.text == "조건이 바뀌어 그 안은 닫았어요."
    assert reply.pending_question is None
    assert core.store.get_proposal(proposal.id).status == "stale"


def test_answer_to_question_already_decided_elsewhere_keeps_old_sentence():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask(core, proposal.id)
    fp = core_module.fingerprint("decide", {"p": proposal.id})
    core.decide(proposal.id, "touch-1", 0, "reject", "touch", fp)
    _, reply = say(core, yes(proposal.id), observed=s.Observed(proposal_id=proposal.id))
    assert reply.template_id == ALREADY_DONE and reply.pending_question is None


def test_answer_to_question_closed_by_other_proposal_approval():
    """변경안 2개 → 첫째 안의 승인을 물음 → 화면에서 둘째 안 승인 → 첫째 안 stale(조건 버전은 그대로).
    이때 "응"은 조건 변경 문장이 아니라 "그 변경안은 이미 처리됐어요."이고 승인 질문은 싣지 않는다."""
    core, trip = fresh_core()
    first, second = plan(core, trip, "plan-1"), plan(core, trip, "plan-2")
    ask(core, first.id)
    fp = core_module.fingerprint("decide", {"p": second.id})
    core.decide(second.id, "touch-2", 0, "approve", "touch", fp)
    assert core.store.get_proposal(first.id).status == "stale"
    assert core.store.get_proposal(first.id).condition_version == core.get_ledger(trip.id).version
    ctx = core.turn_context(new_turn(core))
    assert ctx.dropped_question == "proposal_closed" and ctx.dropped_reason is None
    _, reply = say(core, yes(first.id), observed=s.Observed(proposal_id=first.id))
    assert reply.template_id == ALREADY_DONE and reply.text == "그 변경안은 이미 처리됐어요."
    assert reply.pending_question is None
    assert core.turn_context(new_turn(core)).pending_question is None


def test_closed_reason_is_conditions_changed_only_when_versions_differ():
    """조건 변경으로 stale이 되면 까닭은 conditions_changed(변경안의 조건 버전 ≠ 지금 원장 버전)."""
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask(core, proposal.id)
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="p", base_version=1, set=[condition("x")]))
    assert core.store.get_proposal(proposal.id).condition_version != core.get_ledger(trip.id).version
    ctx = core.turn_context(new_turn(core))
    assert ctx.dropped_question == "proposal_closed" and ctx.dropped_reason == "conditions_changed"
    _, reply = say(core, yes(proposal.id), observed=s.Observed(proposal_id=proposal.id))
    assert reply.template_id == STALE_CLOSED and reply.pending_question is None


# === 3. 외부 모듈 오류 문장 =========================================================

REASONS = [
    (s.ErrorCode.PROVIDER_UNAVAILABLE, "provider_unavailable", "바깥 정보를 지금 가져올 수 없어요."),
    (s.ErrorCode.PROVIDER_RATE_LIMITED, "provider_rate_limited", "요청이 많아서 바깥 정보를 잠시 가져올 수 없어요."),
]


@pytest.mark.parametrize("code,reason,why", REASONS)
def test_provider_error_sentence_with_condition_change(monkeypatch, code, reason, why):
    core, trip = fresh_core()
    engine(monkeypatch, raising(code))
    _, reply = say(core, change("place_type"))
    assert reply.template_id == COND_ENGINE_FAILED + "." + reason
    assert reply.text == "조건은 반영했어요. " + why + " 추천은 잠시 뒤 다시 요청해 주세요."
    assert trip_state(core, trip) == (2, 1)


@pytest.mark.parametrize("code,reason,why", REASONS)
def test_provider_error_sentence_for_recommend_only(monkeypatch, code, reason, why):
    core, trip = fresh_core()
    engine(monkeypatch, raising(code))
    _, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.template_id == REC_ENGINE_FAILED + "." + reason
    assert reply.text == why + " 잠시 뒤 다시 요청해 주세요."
    assert trip_state(core, trip) == (1, 1)


def test_other_engine_error_uses_general_sentence(monkeypatch):
    core, trip = fresh_core()
    engine(monkeypatch, raising(s.ErrorCode.INSUFFICIENT_CANDIDATES))
    _, reply = say(core, change("place_type"))
    assert reply.template_id == COND_ENGINE_FAILED
    assert reply.text == "조건은 반영했어요. 추천은 다시 요청해 주세요."


def test_engine_error_keeps_pending_question(monkeypatch):
    """조건을 바꾸지 않은(변경안을 닫지 않은) 실패는 직전 질문을 그대로 싣는다."""
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    question = ask(core, proposal.id)
    engine(monkeypatch, raising(s.ErrorCode.PROVIDER_UNAVAILABLE))
    _, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.template_id == REC_ENGINE_FAILED + ".provider_unavailable"
    assert reply.pending_question == question
    assert core.store.get_proposal(proposal.id).status == "open"


def test_engine_error_without_change_or_question_carries_none(monkeypatch):
    core, trip = fresh_core()
    engine(monkeypatch, raising(s.ErrorCode.PROVIDER_RATE_LIMITED))
    _, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.pending_question is None


# === 4. 엔진 실패 집계 =============================================================


def success_rate(events):
    """dev-a-rules 응답 지연 예산 절의 규칙: outcome 기준, 분모는 cancelled를 뺀 전체,
    분자는 spoken만. clarified(되묻기)·refused·engine_failed·fallback·apologized·failed는 성공이 아니고 따로 센다."""
    outcomes = [e.payload["outcome"] for e in events]
    denominator = [o for o in outcomes if o != "cancelled"]
    numerator = [o for o in denominator if o == "spoken"]
    return len(numerator), len(denominator)


def test_engine_failure_is_counted_once_and_not_as_success(monkeypatch):
    core, trip = fresh_core()
    turns = []

    turns.append(say(core, change("a"))[0])                      # 성공(spoken)
    engine(monkeypatch, raising(s.ErrorCode.PROVIDER_UNAVAILABLE))
    turns.append(say(core, change("b"))[0])                      # engine_failed

    cancelled = new_turn(core)

    async def cancel_then_fail(_ledger):                         # 계산 중 취소 + 엔진 실패 → cancelled
        core.cancel_turn(cancelled, s.TurnCancel(reason="user"))  # async 엔진 함수: 이벤트 루프에서 돈다
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "x")

    engine(monkeypatch, cancel_then_fail)
    say(core, change("c"), turn_id=cancelled)
    turns.append(cancelled)

    per_turn = [completed(core, t) for t in turns]
    assert [len(events) for events in per_turn] == [1, 1, 1]  # 턴마다 정확히 1건
    events = [e[0] for e in per_turn]
    assert [e.payload["outcome"] for e in events] == ["spoken", "engine_failed", "cancelled"]
    assert [e.result for e in events] == ["ok", "fail", "unknown"]
    assert events[1].payload["engine_error"] == "PROVIDER_UNAVAILABLE"
    assert events[2].payload["engine_error"] is None  # 취소된 턴은 엔진 실패로 세지 않는다
    assert success_rate(events) == (1, 2)


def test_engine_failure_after_stale_retry_is_counted_once(monkeypatch):
    """첫 반영이 STALE로 다시 해도 지표는 1건이고, 마지막 시도의 결과(엔진 실패)를 남긴다."""
    core, trip = fresh_core()
    calls = []

    async def recommend(ledger):                                 # async 엔진 함수: 이벤트 루프에서 돈다
        calls.append(1)
        if len(calls) == 1:
            core.patch_conditions(trip.id, s.ConditionPatch(request_id="race", base_version=1,
                                                            set=[condition("first")]))
            return fixed_recommend(ledger)
        raise ApiError(s.ErrorCode.PROVIDER_RATE_LIMITED, "x")

    engine(monkeypatch, recommend)
    turn_id, reply = say(core, change("place_type"))
    events = completed(core, turn_id)
    assert len(events) == 1 and events[0].payload["retried"] is True
    assert events[0].payload["outcome"] == "engine_failed"
    assert events[0].payload["engine_error"] == "PROVIDER_RATE_LIMITED"
    assert reply.template_id == COND_ENGINE_FAILED + ".provider_rate_limited"


def test_success_rate_counts_only_spoken_as_success():
    """분자는 spoken만, clarified·refused·engine_failed는 성공이 아니고, 분모는 cancelled만 뺀다."""
    from types import SimpleNamespace
    events = [SimpleNamespace(payload={"outcome": o})
              for o in ["spoken", "clarified", "refused", "engine_failed", "cancelled", "spoken"]]
    assert success_rate(events) == (2, 5)
