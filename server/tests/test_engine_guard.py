"""엔진 호출 안전장치(진짜 M4·M5 연결 전): 엔진 전용 스레드 풀, 남은 시간 − 여유 기준 제한 시간,
끊고 버린 호출 기록, REST 계산 제한 시간."""

import asyncio
import itertools
import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient

import nlu
import schemas as s
from app import core as core_module, pipeline
from app.core import ENGINE_POOL_SIZE, ENGINE_THREAD_PREFIX, call_engine, engine_stats, shutdown_engine_pool
from app.errors import ApiError
from app.main import fixed_plan, fixed_recommend, fixed_replan
from app.pipeline import COND_ENGINE_FAILED, REC_MANY, Pipeline
from gate_helpers import fresh_core, plan

I = s.IntentType
_ids = itertools.count(1)


@pytest.fixture(autouse=True)
def fresh_pool():
    """테스트마다 새 풀에서 시작하고, 끝나면 버린 스레드가 다음 테스트의 풀을 차지하지 않게 풀을 바꾼다."""
    shutdown_engine_pool()
    yield
    shutdown_engine_pool()


class SlowM2:
    """understand에 understand_s초 걸리는 M2(진짜 nlu 문장)."""

    def __init__(self, intent, understand_s=0.0):
        self.intent, self.understand_s = intent, understand_s

    async def understand(self, text, ctx):
        await asyncio.sleep(self.understand_s)
        return self.intent

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def change(*keys, type_=I.SET_CONDITION):
    return s.Intent(type=type_, slots={"conditions": [{"key": k, "value": "v-" + k} for k in keys]},
                    confidence=1.0, source="llm")


def new_turn(core):
    turn_id = "g-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text="말", barge_in=False))
    return turn_id


def sleepy(seconds, calls=None):
    def fn(*args):
        if calls is not None:
            calls.append(threading.current_thread().name)
        time.sleep(seconds)
        return fixed_recommend(args[0]) if args else None
    return fn


def trip_state(core, trip):
    record = core.store.get_trip(trip.id)
    return record.ledger.version, record.trip.list_version


# --- 1. 엔진 전용 스레드 풀 ---------------------------------------------------------


def test_sync_engine_runs_in_named_engine_pool():
    names = []
    result = asyncio.run(call_engine(sleepy(0, names)))
    assert result is None and names[0].startswith(ENGINE_THREAD_PREFIX)


def test_engine_pool_has_fixed_size():
    names = []

    async def burst():
        await asyncio.gather(*(call_engine(sleepy(0.05, names)) for _ in range(3 * ENGINE_POOL_SIZE)))

    asyncio.run(burst())
    assert ENGINE_POOL_SIZE == 8 and 1 <= len(set(names)) <= ENGINE_POOL_SIZE


def test_server_shutdown_closes_engine_pool():
    from app import main

    core_module.engine_pool()
    with TestClient(main.app):
        pass  # 나가며 lifespan이 종료 처리를 한다
    assert core_module._engine_pool is None
    assert asyncio.run(call_engine(sleepy(0))) is None  # 다음 호출은 새 풀을 만든다


# --- 2·3. 끊고 버린 호출 기록 --------------------------------------------------------


def test_abandoned_calls_are_counted_and_logged(caplog):
    """4초짜리 호출 40번을 끊고 버리면: 줄에 있던 것은 취소되고 도는 것은 풀 크기만큼만 남는다. 모두 기록된다."""
    before = engine_stats()

    async def burst():
        calls = [call_engine(sleepy(4.0), timeout_s=0.05) for _ in range(40)]
        return await asyncio.gather(*calls, return_exceptions=True)

    with caplog.at_level(logging.WARNING, logger="app.core"):
        results = asyncio.run(burst())
    assert all(isinstance(r, asyncio.TimeoutError) for r in results)
    after = engine_stats()
    assert after["abandoned_total"] - before["abandoned_total"] == 40
    assert after["abandoned_running"] - before["abandoned_running"] == ENGINE_POOL_SIZE  # 나머지 32개는 줄에서 취소
    logged = [r for r in caplog.records if "버렸습니다" in r.getMessage()]
    assert len(logged) == 40
    assert "%d/%d" % (ENGINE_POOL_SIZE, ENGINE_POOL_SIZE) in logged[-1].getMessage()  # 풀이 찬 것이 로그에 보인다


def test_healthy_recommend_succeeds_once_abandoned_calls_end():
    """끊긴 4초짜리 호출 40번 뒤: 줄에 섰던 32개는 취소돼 돌지 않으므로, 돌던 8개가 끝나는 약 4초 뒤
    (40개를 차례로 다 돌면 20초) 재시작 없이 멀쩡한 엔진의 추천이 시간 안에 성공한다."""
    core, trip = fresh_core()

    async def scenario():
        burst_started = time.perf_counter()
        await asyncio.gather(*(call_engine(sleepy(4.0), timeout_s=0.05) for _ in range(40)),
                             return_exceptions=True)
        while engine_stats()["abandoned_running"] and time.perf_counter() - burst_started < 6.0:
            await asyncio.sleep(0.05)
        recovered = time.perf_counter() - burst_started
        turn_id = new_turn(core)
        started = time.perf_counter()
        await Pipeline(core, m2=lambda: SlowM2(change(type_=I.RECOMMEND))).run(turn_id)
        return turn_id, recovered, time.perf_counter() - started

    turn_id, recovered, elapsed = asyncio.run(scenario())
    assert recovered < 5.5  # 8개만 돌았다
    assert core.turn_record(turn_id).reply.template_id == REC_MANY and elapsed < 1.0
    assert trip_state(core, trip) == (1, 2)


def test_full_pool_makes_new_calls_time_out_not_hang():
    """끊긴 호출이 풀을 모두 차지하면 새 호출은 줄을 서다가 제한 시간에 시간 초과로 끝난다(멈추지 않는다)."""

    async def scenario():
        await asyncio.gather(*(call_engine(sleepy(4.0), timeout_s=0.05) for _ in range(40)),
                             return_exceptions=True)
        started = time.perf_counter()
        with pytest.raises(asyncio.TimeoutError):
            await call_engine(sleepy(0), timeout_s=0.3)
        return time.perf_counter() - started

    assert asyncio.run(scenario()) < 0.8


# --- 2. 엔진 제한 시간 = min(ENGINE_TIMEOUT_S, 남은 시간 − 여유) ---------------------


def test_slow_understand_leaves_no_engine_time_but_turn_still_answers(monkeypatch):
    """턴 제한 1.2초, 이해 0.8초, 엔진 3초: 남은 0.4초에서 여유 0.5초를 빼면 엔진에 줄 시간이 없다.
    엔진을 부르지 않고 시간 초과 문장으로 끝난다(전에는 턴 전체가 시간 초과로 failed, 응답 없음)."""
    core, trip = fresh_core()
    calls = []
    monkeypatch.setattr(pipeline, "m4_recommend", sleepy(3.0, calls))
    turn_id = new_turn(core)

    async def scenario():
        started = time.perf_counter()
        await Pipeline(core, m2=lambda: SlowM2(change("place_type"), understand_s=0.8), timeout_s=1.2).run(turn_id)
        return time.perf_counter() - started

    elapsed = asyncio.run(scenario())
    record = core.turn_record(turn_id)
    assert record.turn.state == "speaking" and elapsed < 1.2
    assert record.reply.template_id == COND_ENGINE_FAILED + ".timeout"
    assert "시간이 너무 오래 걸렸어요" in record.reply.text
    assert calls == []  # 엔진을 부르지 않았다
    event = [e for e in core.metrics.all() if e.type == "turn_completed" and e.request_id == "req-" + turn_id][-1]
    assert event.payload["outcome"] == "engine_failed" and event.payload["engine_error"] == "timeout"
    assert trip_state(core, trip) == (2, 1)  # 조건만 반영


def test_engine_gets_remaining_minus_reserve(monkeypatch):
    """남은 시간이 넉넉하지 않으면 엔진 제한 시간은 남은 시간 − 0.5초이고, 그 안에 끊긴 뒤 문장으로 끝난다."""
    core, trip = fresh_core()
    monkeypatch.setattr(pipeline, "m4_recommend", sleepy(3.0))
    turn_id = new_turn(core)

    async def scenario():
        started = time.perf_counter()
        await Pipeline(core, m2=lambda: SlowM2(change("place_type"), understand_s=0.3), timeout_s=1.2).run(turn_id)
        return time.perf_counter() - started

    elapsed = asyncio.run(scenario())
    record = core.turn_record(turn_id)
    # 남은 약 0.9초 − 0.5초 = 약 0.4초에 엔진을 끊고, 여유 안에 문장·반영을 마친다.
    assert record.turn.state == "speaking" and 0.6 < elapsed < 1.2
    assert record.reply.template_id == COND_ENGINE_FAILED + ".timeout"


# --- 4. REST 계산 제한 시간 ---------------------------------------------------------


def test_rest_recommend_timeout_leaves_nothing():
    core, trip = fresh_core()
    core.engine_timeout_s = 0.2
    body = s.RecommendRequest(request_id="rec-slow", base_version=1)
    with pytest.raises(ApiError) as failed:
        asyncio.run(core.recommend(trip.id, body, sleepy(2.0)))
    assert failed.value.code == s.ErrorCode.INTERNAL and "시간" in failed.value.message
    assert trip_state(core, trip) == (1, 1)
    # 실패는 멱등 기록을 남기지 않는다: 같은 request_id로 다시 보내면 새로 계산한다
    assert asyncio.run(core.recommend(trip.id, body, fixed_recommend)).list_version == 2


def test_rest_course_draft_timeout_leaves_nothing():
    core, trip = fresh_core()
    core.engine_timeout_s = 0.2
    body = s.ItineraryCreate(request_id="plan-slow", trip_id=trip.id, candidate_ids=["candidate-stub-1"],
                             list_version=1)

    def slow_plan(stops, snapshot):
        time.sleep(2.0)
        return fixed_plan(stops, snapshot)

    with pytest.raises(ApiError) as failed:
        asyncio.run(core.create_itinerary(body, slow_plan))
    assert failed.value.code == s.ErrorCode.INTERNAL
    assert core.proposals(trip.id) == []
    assert asyncio.run(core.create_itinerary(body, fixed_plan)).proposal.trigger == "user"  # 같은 request_id로 새로 계산


def test_rest_revert_timeout_leaves_nothing():
    core, trip = fresh_core()
    for n in range(2):
        p = plan(core, trip, "plan-%d" % n)
        core.decide(p.id, "ok-%d" % n, n, "approve", "touch", "fp-%d" % n)
    before = [p.id for p in core.proposals(trip.id)]
    core.engine_timeout_s = 0.2

    def slow_replan(event, itinerary, snapshot):
        time.sleep(2.0)
        return fixed_replan(event, itinerary, snapshot)

    with pytest.raises(ApiError) as failed:
        asyncio.run(core.revert(trip.id, s.RevertRequest(request_id="rv", base_version=2), slow_replan))
    assert failed.value.code == s.ErrorCode.INTERNAL
    assert [p.id for p in core.proposals(trip.id)] == before
    assert core.store.get_trip(trip.id).trip.itinerary_version == 2
    retried = asyncio.run(core.revert(trip.id, s.RevertRequest(request_id="rv", base_version=2), fixed_replan))
    assert retried.proposal.trigger == "revert"  # 실패는 멱등 기록을 남기지 않는다


def test_rest_timeout_is_500_over_http():
    from app import main

    client = TestClient(main.app)
    trip = client.post("/v1/trips", json={"request_id": "eg-trip", "session_id": "eg-session"}).json()
    main.core.engine_timeout_s = 0.2
    original = main.fixed_recommend
    try:
        main.fixed_recommend = sleepy(2.0)
        response = client.post("/v1/trips/%s/recommend" % trip["id"], json={"request_id": "eg-rec", "base_version": 1})
    finally:
        main.fixed_recommend = original
        main.core.engine_timeout_s = core_module.REST_ENGINE_TIMEOUT_S
        client.post("/v1/trips/%s/end" % trip["id"], json={"request_id": "eg-end"})
    assert response.status_code == 500 and response.json()["code"] == "INTERNAL"
