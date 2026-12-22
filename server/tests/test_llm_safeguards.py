"""LLM을 붙이기 전 서버 안전장치(LLM PR 2, docs/iaynu/llm-integration-design.md 0절·1절·3절).

1. 슬롯 검사: M2 결과를 받는 한 곳(_understand)에서 모든 의도를 validate_slots로 검사한다. 실패하면 되묻는다.
2. 확신도 표: LLM은 certainty 3단계만 말하고 서버가 표로 매긴다(clear 0.8, likely 0.6, unsure 0.3).
   source="llm"인 의도가 0.9 이상으로 들어와도 0.8로 낮춘다(승인·종료가 LLM 경로에서 바로 실행되지 않는다).
3. LLM end_trip likely(0.6)는 "잘 못 알아들었어요"가 아니라 종료 재확인 질문.
4. 턴 지표 payload["llm"]: 모델·지연·토큰·실패 이유·추정 비용(정해진 칸만, 발화 원문 없음).
5. 동기 M2는 LLM 전용 풀에서 돌아 이벤트 루프를 멈추지 않고, 제한 시간에 끊긴다(버린 호출을 센다).
"""

import asyncio
import itertools
import json
import math
import threading
import time

import pytest

import nlu
import schemas as s
from app.core import LLM_POOL_SIZE, LLM_THREAD_PREFIX, call_llm, llm_stats, shutdown_engine_pool
from app.pipeline import CLARIFY_UNKNOWN, CONFIRM_COURSE, M2_TIMEOUT_S, Pipeline
from gate_helpers import fresh_core, plan
from nlu.llm_types import (
    CERTAINTY_CONFIDENCE, LLM_MAX_CONFIDENCE, LlmIntent, Understood, cap_llm_confidence, llm_metrics, to_intent,
)

I = s.IntentType
_ids = itertools.count(1)
SECRET = "비밀발화문장XYZ"  # 지표에 실리면 안 되는 발화 원문


@pytest.fixture(autouse=True)
def fresh_pool():
    shutdown_engine_pool()  # LLM 풀도 같이 닫는다
    yield
    shutdown_engine_pool()


class M2:
    """정한 결과(Intent·LlmIntent·Understood·dict)를 돌려주는 M2. 문장은 nlu 템플릿."""

    def __init__(self, result=None):
        self.result = result

    async def understand(self, text, ctx):
        if self.result is None:
            return await nlu.understand(text, ctx)
        return self.result

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def world(n_open=1):
    core, trip = fresh_core()
    proposals = [plan(core, trip, "plan-%d" % i) for i in range(n_open)]
    return core, trip, proposals


def run(core, m2, text=SECRET, observed=None, **pipeline_kw):
    turn_id = "l-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=False, observed=observed or s.Observed()))
    asyncio.run(Pipeline(core, m2=lambda: m2, **pipeline_kw).run(turn_id))
    return core.turn_record(turn_id)


def metric(core):
    return [e for e in core.metrics.all() if e.type == "turn_completed"][-1]


def ask(core, proposal_id):
    """시스템이 변경안 승인을 물었다(승인 질문이 걸려 있다)."""
    turn_id = "ask-%d" % next(_ids)
    question = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id=proposal_id)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.approve_proposal", text="이대로 확정할까요?",
                                                pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return question


def trip_state(core, trip):
    record = core.store.get_trip(trip.id)
    return record.trip.status, record.ledger.version, record.trip.itinerary_version


def condition(key="place_type"):
    return {"conditions": [{"key": key, "value": "v-" + key}]}


def llm(type_, certainty, slots=None):
    return LlmIntent(type=type_, slots=slots or {}, certainty=certainty)


# --- 1. 슬롯 검사 -----------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["llm", "rule"])
def test_end_trip_with_extra_slot_is_not_used(source):
    """end_trip에 남는 칸: 의도를 쓰지 않고 되묻는다. 여행은 그대로(설계서 0절 문제 1: 전에는 그대로 끝났다)."""
    core, trip, _ = world()
    before = trip_state(core, trip)
    intent = s.Intent(type=I.END_TRIP, slots={"confirm": True}, confidence=0.95, source=source)
    record = run(core, M2(intent))
    assert record.reply.template_id == CLARIFY_UNKNOWN and trip_state(core, trip) == before
    payload = metric(core).payload
    assert payload["fallback_reason"] == source + "_invalid_slots" and payload["outcome"] == "fallback"
    assert payload["invalid_slots"] == {"intent": "end_trip", "fields": ["extra"]}  # 모델에 없는 칸 이름은 싣지 않는다


def test_unknown_mode_is_not_used():
    core, trip, _ = world()
    mode = core.get_session("s")
    record = run(core, M2(s.Intent(type=I.SET_MODE, slots={"mode": "sleep"}, confidence=0.8, source="llm")))
    assert record.reply.template_id == CLARIFY_UNKNOWN
    after = core.get_session("s")
    assert (after.mode, after.mode_version) == (mode.mode, mode.mode_version)
    assert metric(core).payload["invalid_slots"] == {"intent": "set_mode", "fields": ["mode"]}


def test_llm_intent_shape_is_checked_too():
    core, trip, _ = world()
    before = trip_state(core, trip)
    record = run(core, M2(llm(I.END_TRIP, "clear", {"extra": 1})))
    assert record.reply.template_id == CLARIFY_UNKNOWN and trip_state(core, trip) == before
    assert metric(core).payload["fallback_reason"] == "llm_invalid_slots"


def test_invalid_slots_metric_has_no_values_or_utterance():
    core, trip, _ = world()
    run(core, M2(s.Intent(type=I.SET_MODE, slots={"mode": SECRET}, confidence=0.8, source="llm")))
    assert SECRET not in json.dumps(metric(core).model_dump(mode="json"), ensure_ascii=False)


def test_rule_layer_output_still_passes():
    """진짜 규칙 계층의 결과는 슬롯 검사를 통과한다(규칙 경로 회귀)."""
    core, trip, _ = world()
    record = run(core, M2(), text="일상 모드")
    assert record.reply.template_id != CLARIFY_UNKNOWN and core.get_session("s").mode == "daily"
    assert metric(core).payload["invalid_slots"] is None


# --- 2. 확신도 표와 방어선 ------------------------------------------------------------------------


def test_certainty_table_and_conversion():
    assert CERTAINTY_CONFIDENCE == {"clear": 0.8, "likely": 0.6, "unsure": 0.3} and LLM_MAX_CONFIDENCE == 0.8
    for certainty, confidence in CERTAINTY_CONFIDENCE.items():
        intent = to_intent(llm(I.RECOMMEND, certainty))
        assert (intent.confidence, intent.source) == (confidence, "llm")


def test_cap_touches_every_non_rule_source():
    high = s.Intent(type=I.APPROVE, confidence=0.95, source="llm")
    assert cap_llm_confidence(high).confidence == 0.8
    assert cap_llm_confidence(high.model_copy(update={"source": "fallback"})).confidence == 0.8
    assert cap_llm_confidence(high.model_copy(update={"source": "rule"})).confidence == 0.95
    assert cap_llm_confidence(s.Intent(type=I.APPROVE, confidence=0.6, source="llm")).confidence == 0.6


def test_llm_end_trip_at_095_asks_instead_of_ending():
    core, trip, _ = world()
    record = run(core, M2(s.Intent(type=I.END_TRIP, confidence=0.95, source="llm")))
    assert record.reply.template_id == "ask.end_again"
    assert record.reply.pending_question.question_id == "end_confirm:" + trip.id
    assert trip_state(core, trip)[0] == "active"


def test_fallback_end_trip_at_095_asks_and_records_cap():
    core, trip, _ = world()
    record = run(core, M2(s.Intent(type=I.END_TRIP, confidence=0.95, source="fallback")))
    assert record.reply.template_id == "ask.end_again" and trip_state(core, trip)[0] == "active"
    assert metric(core).payload["llm"] == {"confidence_capped": True}


def test_rule_end_trip_at_095_ends():
    core, trip, _ = world()
    record = run(core, M2(s.Intent(type=I.END_TRIP, confidence=0.95, source="rule")))
    assert record.reply.template_id == "ack.end_trip" and trip_state(core, trip)[0] == "ended"
    assert metric(core).payload["llm"] is None


def test_llm_cap_is_recorded_with_usage():
    core, trip, _ = world()
    run(core, M2(Understood(s.Intent(type=I.END_TRIP, confidence=0.95, source="llm"), {"model": "claude-haiku-5-5"})))
    assert metric(core).payload["llm"] == {"model": "claude-haiku-5-5", "confidence_capped": True}


# --- A. 규칙이 아닌 출처의 되묻기 문장은 정해진 clarify.* 목록만 -----------------------------------------------


@pytest.mark.parametrize("type_,confidence,slots", [
    (I.UNKNOWN, 0.0, {}), (I.UNKNOWN, 0.8, {}), (I.SET_CONDITION, 0.6, condition())])
@pytest.mark.parametrize("bad_id", ["ack.end_trip", "ack.approved"])
def test_non_rule_clarify_id_outside_list_becomes_unknown(type_, confidence, slots, bad_id):
    core, trip, [p] = world()
    ask(core, p.id)
    before = trip_state(core, trip)
    intent = s.Intent(type=type_, slots=slots, confidence=confidence, needs_clarification=True,
                      clarify_question_id=bad_id, source="llm")
    record = run(core, M2(intent), observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id == CLARIFY_UNKNOWN and record.reply.text == nlu.render(CLARIFY_UNKNOWN, {})
    assert "마칠게요" not in record.reply.text
    assert trip_state(core, trip) == before and core.store.get_proposal(p.id).status == "open"


def test_listed_clarify_id_from_llm_is_kept():
    core, trip, _ = world(0)
    intent = s.Intent(type=I.UNKNOWN, confidence=0.0, needs_clarification=True,
                      clarify_question_id="clarify.repeat", source="llm")
    assert run(core, M2(intent)).reply.template_id == "clarify.repeat"


def test_llm_intent_has_no_clarify_fields():
    assert set(LlmIntent.model_fields) == {"type", "slots", "certainty"}
    with pytest.raises(ValueError):
        LlmIntent(type=I.UNKNOWN, certainty="clear", clarify_question_id="ack.end_trip")
    intent = to_intent(llm(I.UNKNOWN, "clear"))
    assert intent.clarify_question_id == CLARIFY_UNKNOWN and intent.needs_clarification


# --- E. 확신도가 너무 낮은 답 ---------------------------------------------------------------------


@pytest.mark.parametrize("value", ["keep", "end"])
def test_unsure_answer_changes_nothing(value):
    core, trip, _ = world()
    question = core.change_mode("s", s.ModeChange(request_id="m-%d" % next(_ids), mode="daily")).question
    record = run(core, M2(llm(I.ANSWER, "unsure", {"value": value})))
    assert record.reply.template_id == CLARIFY_UNKNOWN
    stored = core.store.get_trip(trip.id)
    assert stored.trip.status == "active" and not stored.kept_on_leave
    assert core.store.get_session("s").question.question == question  # 질문은 그대로


def test_likely_keep_answer_still_keeps():
    core, trip, _ = world()
    core.change_mode("s", s.ModeChange(request_id="m-%d" % next(_ids), mode="daily"))
    assert run(core, M2(llm(I.ANSWER, "likely", {"value": "keep"}))).reply.template_id == "ack.trip_kept"
    assert core.store.get_trip(trip.id).kept_on_leave


def test_llm_approve_at_095_asks_instead_of_approving():
    core, trip, [p] = world()
    ask(core, p.id)
    intent = s.Intent(type=I.APPROVE, slots={"proposal_id": p.id}, confidence=0.95, source="llm")
    record = run(core, M2(intent), observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id == CONFIRM_COURSE
    assert core.store.get_proposal(p.id).status == "open" and trip_state(core, trip)[2] == 0


def test_clear_llm_approve_asks_then_rule_yes_approves():
    """질문이 걸린 승인에 clear LLM 의도: "이 코스로 확정할까요?"를 묻고, 다음 규칙 "응"으로 승인된다."""
    core, trip, [p] = world()
    ask(core, p.id)
    seen = s.Observed(proposal_id=p.id)
    first = run(core, M2(llm(I.APPROVE, "clear")), observed=seen)
    assert first.reply.template_id == CONFIRM_COURSE and first.reply.pending_question.proposal_id == p.id
    assert core.store.get_proposal(p.id).status == "open"
    second = run(core, M2(), text="응", observed=seen)  # 진짜 규칙 계층
    assert second.reply.template_id == "ack.approved" and core.store.get_proposal(p.id).status == "approved"


def test_clear_llm_change_and_read_are_executed():
    core, trip, _ = world(0)
    run(core, M2(llm(I.SET_CONDITION, "clear", condition())))
    assert trip_state(core, trip)[1] == 2  # 되돌릴 수 있는 변경(0.7): clear면 실행
    record = run(core, M2(llm(I.RECOMMEND, "clear")))
    assert record.reply.template_id not in (CLARIFY_UNKNOWN, "clarify.repeat")  # 읽기(0.5): 실행


def test_likely_llm_change_is_asked_not_executed():
    """말 이해 ④: likely 변경은 실행하지 않고 확인 질문으로 묻는다(바로 되묻기 대신). 상태는 그대로다."""
    core, trip, _ = world(0)
    record = run(core, M2(llm(I.SET_CONDITION, "likely", condition())))
    assert record.reply.template_id == "ask.likely.set_condition" and trip_state(core, trip)[1] == 1


@pytest.mark.parametrize("type_,slots", [(I.SET_CONDITION, condition()), (I.RECOMMEND, {}), (I.APPROVE, {})])
def test_unsure_llm_is_clarified(type_, slots):
    core, trip, [p] = world()
    before = trip_state(core, trip)
    record = run(core, M2(llm(type_, "unsure", slots)), observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id in (CLARIFY_UNKNOWN, "clarify.repeat", CONFIRM_COURSE, "clarify.no_question")
    assert trip_state(core, trip) == before and core.store.get_proposal(p.id).status == "open"


# --- 3. LLM end_trip likely → 종료 재확인 -------------------------------------------------------------


def test_likely_llm_end_trip_asks_end_confirm():
    core, trip, _ = world()
    record = run(core, M2(llm(I.END_TRIP, "likely")))
    assert record.reply.template_id == "ask.end_again"
    assert record.reply.pending_question.question_id == "end_confirm:" + trip.id
    assert trip_state(core, trip)[0] == "active"
    assert run(core, M2(), text="끝내줘").reply.template_id == "ack.end_trip"  # 마지막 한마디는 규칙의 닫힌 말
    assert trip_state(core, trip)[0] == "ended"


def test_unsure_llm_end_trip_is_clarified_without_question():
    core, trip, _ = world()
    record = run(core, M2(llm(I.END_TRIP, "unsure")))
    assert record.reply.template_id == CLARIFY_UNKNOWN and record.reply.pending_question is None
    assert trip_state(core, trip)[0] == "active"


# --- 4. LLM 지표 통로 --------------------------------------------------------------------------


def test_llm_usage_goes_to_turn_metric_without_utterance():
    core, trip, _ = world(0)
    usage = {"model": "claude-haiku-5-5", "latency_ms": 640, "input_tokens": 1200, "output_tokens": 40,
             "failure": None, "cost_usd": 0.00032, "prompt": SECRET, "utterance": SECRET, "text": SECRET}
    run(core, M2(Understood(llm(I.RECOMMEND, "clear"), usage)))
    payload = metric(core).payload
    assert payload["llm"] == {"model": "claude-haiku-5-5", "latency_ms": 640, "input_tokens": 1200,
                              "output_tokens": 40, "cost_usd": 0.00032}
    assert payload["understand_source"] == "llm"
    assert SECRET not in json.dumps(metric(core).model_dump(mode="json"), ensure_ascii=False)


def test_llm_failure_reason_is_kept():
    core, trip, _ = world(0)
    usage = {"model": "claude-haiku-5-5", "failure": "llm_rate_limited", "latency_ms": 12}
    unknown = s.Intent(type=I.UNKNOWN, confidence=0.0, needs_clarification=True,
                       clarify_question_id=CLARIFY_UNKNOWN, source="fallback")
    run(core, M2(Understood(unknown, usage)))
    assert metric(core).payload["llm"] == usage


def test_llm_metric_is_none_without_llm():
    core, trip, _ = world(0)
    run(core, M2(), text="일상 모드")
    assert metric(core).payload["llm"] is None


def test_llm_metrics_filter():
    assert llm_metrics(None) is None and llm_metrics({"prompt": "x"}) is None
    assert llm_metrics({"model": "m" * 65, "input_tokens": True, "latency_ms": 3}) == {"latency_ms": 3}
    bad_numbers = {"latency_ms": math.nan, "input_tokens": math.inf, "output_tokens": -1, "cost_usd": "0.1"}
    assert llm_metrics(bad_numbers) is None
    assert llm_metrics({"failure": "llm_timeout", "confidence_capped": True, "cache_read_tokens": 0}) == {
        "failure": "llm_timeout", "confidence_capped": True, "cache_read_tokens": 0}


def test_utterance_text_cannot_leak_through_field_names_failure_or_model():
    """칸 이름·failure·model에 발화 글자를 넣어도 지표에 남지 않는다."""
    core, trip, _ = world()
    usage = {"model": SECRET, "failure": SECRET, "latency_ms": 5}
    intent = s.Intent(type=I.END_TRIP, slots={SECRET: 1}, confidence=0.8, source="llm")
    run(core, M2(Understood(intent, usage)))
    payload = metric(core).payload
    assert payload["invalid_slots"] == {"intent": "end_trip", "fields": ["extra"]}
    assert payload["llm"] == {"failure": "other", "latency_ms": 5}
    assert SECRET not in json.dumps(metric(core).model_dump(mode="json"), ensure_ascii=False)


def test_known_slot_field_name_is_kept():
    core, trip, _ = world()
    run(core, M2(s.Intent(type=I.SET_MODE, slots={"mode": "sleep", "x": 1}, confidence=0.8, source="llm")))
    assert metric(core).payload["invalid_slots"] == {"intent": "set_mode", "fields": ["extra", "mode"]}


# --- 5. 느린 동기 M2: 이벤트 루프를 멈추지 않고 제한 시간에 끊긴다 ------------------------------------------


class SyncSlowM2:
    """understand가 동기 함수로 seconds초 걸린다(동기 SDK를 흉내)."""

    def __init__(self, seconds, intent=None):
        self.seconds, self.intent, self.threads = seconds, intent, []

    def understand(self, text, ctx):
        self.threads.append(threading.current_thread().name)
        time.sleep(self.seconds)
        return self.intent or s.Intent(type=I.END_TRIP, confidence=1.0, source="rule")

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def test_sync_slow_m2_does_not_block_loop_and_times_out():
    core, trip, _ = world()
    other = "other-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=other, session_id="other", request_id="req-" + other, input_mode="voice",
                                  text="말", barge_in=False))
    turn_id = "l-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=SECRET, barge_in=False))
    m2 = SyncSlowM2(3.0)  # 결과는 여행 종료(늦게 오면 버려야 한다)
    before = llm_stats()["abandoned_total"]

    async def cancel_other():
        started = time.perf_counter()
        await asyncio.sleep(0.3)
        lag = time.perf_counter() - started - 0.3
        core.cancel_turn(other, s.TurnCancel(reason="user"))
        return lag

    async def scenario():
        started = time.perf_counter()
        _, lag = await asyncio.gather(Pipeline(core, m2=lambda: m2).run(turn_id), cancel_other())
        return time.perf_counter() - started, lag

    elapsed, lag = asyncio.run(scenario())
    assert lag < 0.1  # 다른 요청의 취소가 막히지 않았다
    assert core.turn(other).state == "cancelled"
    assert M2_TIMEOUT_S - 0.05 < elapsed < M2_TIMEOUT_S + 0.5  # 2초에 끊겼다(3초를 기다리지 않음)
    record = core.turn_record(turn_id)
    assert record.reply.template_id == CLARIFY_UNKNOWN and trip_state(core, trip)[0] == "active"
    payload = metric(core).payload
    assert payload["fallback_reason"] == "understand_timeout" and payload["llm_timeout"] is True
    assert m2.threads[0].startswith(LLM_THREAD_PREFIX)
    stats = llm_stats()
    assert stats["abandoned_total"] == before + 1 and stats["pool_size"] == LLM_POOL_SIZE


def test_abandoned_running_count_returns_to_zero_when_thread_finishes():
    m2 = SyncSlowM2(0.3)

    async def scenario():
        before = llm_stats()["abandoned_running"]  # 앞 테스트에서 버린 스레드가 아직 돌 수 있다
        with pytest.raises(asyncio.TimeoutError):
            await call_llm(m2.understand, "말", None, timeout_s=0.05)
        running = llm_stats()["abandoned_running"]
        await asyncio.sleep(0.5)
        return before, running
    before, running = asyncio.run(scenario())
    assert running == before + 1 and llm_stats()["abandoned_running"] <= running - 1


def test_async_m2_is_awaited_on_the_loop_not_in_pool():
    names = []

    async def understand(text, ctx):
        names.append(threading.current_thread().name)
        return "ok"
    assert asyncio.run(call_llm(understand, "말", None, timeout_s=1.0)) == "ok"
    assert not names[0].startswith(LLM_THREAD_PREFIX)


class AsyncUnderstandSyncRender:
    """이해는 async(규칙 계층), 문장은 동기(nlu.render 그대로)."""

    async def understand(self, text, ctx):
        return await nlu.understand(text, ctx)

    def render(self, template_id, values):
        return nlu.render(template_id, values)


def test_render_does_not_wait_for_full_llm_pool():
    """버린 동기 호출 4개가 LLM 풀을 모두 차지해도 문장(동기 render)은 풀을 거치지 않아 정상으로 말한다."""
    core, trip, _ = world()
    blocker = SyncSlowM2(1.5)

    async def scenario():
        for _ in range(LLM_POOL_SIZE):
            with pytest.raises(asyncio.TimeoutError):
                await call_llm(blocker.understand, "말", None, timeout_s=0.01)
        busy = llm_stats()["abandoned_running"]
        turn_id = "l-%d" % next(_ids)
        core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                      text="여행 끝내줘", barge_in=False))
        await Pipeline(core, m2=lambda: AsyncUnderstandSyncRender()).run(turn_id)
        return turn_id, busy
    turn_id, busy = asyncio.run(scenario())
    assert busy >= LLM_POOL_SIZE  # 풀이 모두 찬 상태에서 턴을 돌렸다
    record = core.turn_record(turn_id)
    assert record.reply.template_id == "ack.end_trip" and trip_state(core, trip)[0] == "ended"
    assert metric(core).payload["fallback_reason"] is None


def test_m2_limit_uses_remaining_time():
    """턴에 남은 시간이 M2 제한보다 적으면 남은 시간 − 여유(0.2초)에 끊고 되묻기로 끝낸다(턴 실패가 아니다)."""
    core, trip, _ = world()
    record = run(core, SyncSlowM2(2.0), timeout_s=1.0)
    assert record.turn.state == "speaking" and record.reply.template_id == CLARIFY_UNKNOWN
    assert metric(core).payload["fallback_reason"] == "understand_timeout"
    assert trip_state(core, trip)[0] == "active"
