"""대화 파이프라인 단위 1(뼈대): 단계 순서, 단계 사이 취소, 재전송, 시간 초과·예외, STALE 재시도, 지표.

파이프라인을 직접 부르는 테스트는 저장소·버스·지표를 새로 만든 Core를 쓴다(fresh).
REST로 끝까지 보는 테스트는 @pytest.mark.pipeline으로 실제 파이프라인을 켠다.
"""

import asyncio
import random
import time

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import clock, main
from app.core import Core
from app.events import EventBus, bus
from app.metrics import MetricStore, store
import stubs
from app.pipeline import CLARIFY_UNKNOWN, NEED_TRIP, NOT_READY, STAGES, TEMPLATE_IDS, Pipeline, Plan, route
from app.store import MemoryStore
from gate_helpers import NOW, condition

UNKNOWN_TEXT = "잘 못 들었어요. 다시 말씀해 주세요."


# --- 도구 ----------------------------------------------------------------------


def fresh(with_trip=True, session="s"):
    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(s.TripCreate(request_id="trip", session_id=session)) if with_trip else None
    return core, trip


def turn(core, turn_id, supersedes=None, session="s", text="아무 말", **extra):
    body = s.TurnCreate(id=turn_id, session_id=session, request_id="req-" + turn_id, supersedes=supersedes,
                        input_mode="voice", text=text, barge_in=False, **extra)
    created, is_new = core.create_turn(body)
    return created, is_new


def turn_states(core, session="s"):
    return [(e.data.turn_id, e.data.state) for e in core.bus.history(session) if e.type == "turn.state"]


def completed(core):
    return [e for e in core.metrics.all() if e.type == "turn_completed"]


class FakeM2:
    """단계마다 hook(이름)을 부르는 M2. hook은 그 순간 끼워 넣을 동작(취소 등)이다."""

    def __init__(self, intent=None, hook=None, yields=0):
        self.intent = intent or s.Intent(type=s.IntentType.RECOMMEND, confidence=0.9, source="rule")
        self.hook = hook or (lambda name: None)
        self.yields = yields
        self.calls = []

    async def _pause(self, name):
        self.calls.append(name)
        self.hook(name)
        for _ in range(self.yields() if callable(self.yields) else self.yields):
            await asyncio.sleep(0)

    async def understand(self, text, ctx):
        await self._pause("understand")
        return self.intent

    async def render(self, template_id, values):
        await self._pause("render")
        return "문장:" + template_id


def computing_route(m2):
    """의도와 무관하게 계산(④)을 거치는 경로. 단계 사이 취소를 모두 시험하려고 쓴다."""

    async def compute(ctx):
        await m2._pause("compute")
        return "computed"

    return lambda intent, ctx: Plan(NOT_READY, compute=compute)


def assert_settled(core, *turn_ids):
    for turn_id in turn_ids:
        assert core.turn(turn_id).state != "processing", turn_id
    assert sorted(e.payload["turn_id"] for e in completed(core)) == sorted(turn_ids)


# --- 단계와 경로 -----------------------------------------------------------------


def test_unknown_goes_to_clarify_through_stub_m2():
    core, _ = fresh()
    turn(core, "a", text="음 그러니까")
    asyncio.run(Pipeline(core).run("a"))
    last = core.bus.history("s")[-1]
    assert (last.type, last.data.state) == ("turn.state", "speaking")
    assert last.data.reply.template_id == CLARIFY_UNKNOWN and last.data.reply.text == UNKNOWN_TEXT
    [metric] = completed(core)
    assert metric.result == "ok" and metric.request_id == "req-a"
    assert metric.payload["intent_type"] == "unknown"
    assert metric.payload["understand_source"] == "fallback"
    assert metric.payload["outcome"] == "clarified"


def test_route_is_pure_and_covers_unit1_cases():
    core, _ = fresh()
    turn(core, "a")
    ctx = core.turn_context("a")
    unknown = s.Intent(type=s.IntentType.UNKNOWN, confidence=0.0, source="fallback")
    vague = s.Intent(type=s.IntentType.RECOMMEND, confidence=0.4, needs_clarification=True,
                     clarify_question_id="clarify.which", source="rule")
    recommend = s.Intent(type=s.IntentType.RECOMMEND, confidence=0.9, source="rule")
    assert route(unknown, ctx).template_id == CLARIFY_UNKNOWN
    assert route(vague, ctx).template_id == "clarify.which"
    assert route(recommend, ctx).template_id == NOT_READY

    no_trip, _ = fresh(with_trip=False)
    turn(no_trip, "b")
    bare = no_trip.turn_context("b")
    assert bare.trip is None and bare.basis is None
    assert bare.mode == "daily"  # 처음 보는 세션은 일상 모드: 여행 모드 밖의 요청은 모드 안내(refused)
    assert route(recommend, bare).template_id == "error.travel_only"
    import dataclasses
    assert route(recommend, dataclasses.replace(bare, mode="travel")).template_id == NEED_TRIP
    start = s.Intent(type=s.IntentType.START_TRAVEL, confidence=0.9, source="rule")
    assert route(start, bare).template_id == "ack.start_travel"  # 여행 시작(서버 ①)


def test_metric_shape_and_stage_lengths():
    core, _ = fresh()
    turn(core, "a", t_utterance_end="2026-12-12T09:00:00+09:00")
    m2 = FakeM2()
    asyncio.run(Pipeline(core, m2=lambda: m2, route=computing_route(m2)).run("a"))
    [metric] = completed(core)
    assert metric.t_utterance_end is not None and metric.t_first_response is not None
    assert metric.input_mode == "voice" and metric.simulated is False
    payload = metric.payload
    assert set(payload) == {"turn_id", "intent_type", "understand_source", "stage_ms", "llm_timeout",
                            "retried", "outcome", "fallback_reason", "spoken_error", "engine_error",
                            "llm", "invalid_slots"}
    assert set(payload["stage_ms"]) == set(STAGES)
    assert all(isinstance(v, int) and v >= 0 for v in payload["stage_ms"].values())
    assert payload == {**payload, "turn_id": "a", "intent_type": "recommend", "understand_source": "rule",
                       "llm_timeout": False, "retried": False, "outcome": "spoken",
                       "fallback_reason": None, "spoken_error": None, "engine_error": None}


def test_elapsed_ms_uses_monotonic_clock():
    start = clock.monotonic()
    time.sleep(0.02)
    assert clock.elapsed_ms(start) >= 15
    assert clock.elapsed_ms(start, start + 0.25) == 250


# --- 단계 사이 취소 ----------------------------------------------------------------

# 취소를 끼워 넣는 지점 → (불린 M2 단계, 최종 상태, speaking 이벤트 수, 지표 outcome, 늦은 결과 버림 지표 수)
CANCEL_POINTS = {
    "before_start": ([], "cancelled", 0, "cancelled", 0),
    "understand": (["understand"], "cancelled", 0, "cancelled", 0),      # ② 뒤 확인에서 멈춘다
    "compute": (["understand", "compute"], "cancelled", 0, "cancelled", 0),  # ④ 뒤 확인에서 멈춘다
    "render": (["understand", "compute", "render"], "cancelled", 0, "cancelled", 1),  # commit_turn이 버린다
    "after_commit": (["understand", "compute", "render"], "cancelled", 1, "spoken", 0),  # 음성만 멈춘다
}


@pytest.mark.parametrize("point", sorted(CANCEL_POINTS))
@pytest.mark.parametrize("how", ["cancel", "supersede"])
def test_cancel_between_each_stage(point, how):
    core, _ = fresh()
    turn(core, "a")

    def cancel():
        if how == "cancel":
            core.cancel_turn("a", s.TurnCancel(reason="barge_in"))
        else:
            turn(core, "b", supersedes="a")

    m2 = FakeM2(hook=lambda name: cancel() if name == point else None)
    pipeline = Pipeline(core, m2=lambda: m2, route=computing_route(m2))
    if point == "before_start":
        cancel()
    asyncio.run(pipeline.run("a"))
    if point == "after_commit":
        cancel()

    calls, state, speaking, outcome, late = CANCEL_POINTS[point]
    assert m2.calls == calls
    assert core.turn("a").state == state
    assert [x for x in turn_states(core) if x == ("a", "speaking")] == [("a", "speaking")] * speaking
    [metric] = [e for e in completed(core) if e.payload["turn_id"] == "a"]
    assert metric.payload["outcome"] == outcome
    assert metric.result == ("ok" if outcome == "spoken" else "unknown")
    assert (metric.t_first_response is not None) == (outcome == "spoken")
    assert len([e for e in core.metrics.all() if e.type == "late_result_discarded"]) == late


@pytest.mark.parametrize("seed", range(150))
def test_shuffled_cancels_never_leave_processing(seed):
    """턴 3개(b는 a를, c는 b를 대체)와 별도 취소 요청을 무작위로 섞는다.
    단계마다 양보 횟수를 무작위로 줘서 매번 다른 순서로 끼어든다."""
    rng = random.Random(seed)
    core, _ = fresh()
    m2 = FakeM2(yields=lambda: rng.randint(0, 3))
    pipeline = Pipeline(core, m2=lambda: m2, route=computing_route(m2))
    started = []

    async def submit(turn_id, supersedes, delay):
        for _ in range(delay):
            await asyncio.sleep(0)
        try:
            _, is_new = turn(core, turn_id, supersedes=supersedes)
        except Exception:
            return  # 먼저 온 취소 때문에 거절(TURN_CANCELLED)
        if is_new:
            started.append(turn_id)
            await pipeline.run(turn_id)

    async def cancel(turn_id, delay):
        for _ in range(delay):
            await asyncio.sleep(0)
        core.cancel_turn(turn_id, s.TurnCancel(reason="user"))

    async def scenario():
        jobs = [submit("a", None, rng.randint(0, 6)), submit("b", "a", rng.randint(0, 12)),
                submit("c", "b", rng.randint(0, 18))]
        if rng.random() < 0.6:
            jobs.append(cancel(rng.choice("abc"), rng.randint(0, 20)))
        await asyncio.gather(*jobs)

    asyncio.run(scenario())
    assert_settled(core, *started)
    spoken = [t for t, state in turn_states(core) if state == "speaking"]
    assert len(spoken) == len(set(spoken))  # 한 턴은 많아야 한 번 말한다
    for turn_id in spoken:  # 말한 턴은 반영 순간 취소되지 않았다
        record = core.turn_record(turn_id)
        assert record.applied and record.reply is not None


# --- 재전송·시간 초과·예외 ----------------------------------------------------------


def test_resent_create_returns_not_new():
    core, _ = fresh()
    first, new1 = turn(core, "a")
    again, new2 = turn(core, "a")
    assert (new1, new2) == (True, False) and again.id == first.id


@pytest.fixture
def live(monkeypatch):
    main.state.clear()
    bus.clear()
    store.clear()
    with TestClient(main.app) as client:
        yield client


def rest_turn(turn_id, text="음 그러니까", session="live-s", supersedes=None):
    return {"id": turn_id, "session_id": session, "request_id": "req-" + turn_id, "supersedes": supersedes,
            "input_mode": "text", "text": text, "barge_in": False,
            "t_utterance_end": "2026-12-12T09:00:00+09:00"}


def wait_until(predicate, timeout=30.0):  # 넉넉히: 참이 되면 바로 돌아간다(부하가 큰 컴퓨터에서도 같은 결과)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.mark.pipeline
def test_text_unknown_turn_speaks_clarify_over_ws(live):
    with live.websocket_connect("/v1/ws?session_id=live-s&replay=live") as socket:
        response = live.post("/v1/turns", json=rest_turn("a"))
        assert response.status_code == 202 and response.json()["state"] == "processing"
        events = [s.TurnStateEvent.model_validate_json(socket.receive_text()) for _ in range(2)]
    assert [(e.data.turn_id, e.data.state) for e in events] == [("a", "processing"), ("a", "speaking")]
    assert events[-1].data.reply.text == UNKNOWN_TEXT and events[-1].request_id == "req-a"
    assert wait_until(lambda: any(e.type == "turn_completed" for e in store.all()))
    [metric] = [e for e in store.all() if e.type == "turn_completed"]
    assert metric.result == "ok" and metric.payload["outcome"] == "clarified"
    assert metric.payload["understand_source"] == "fallback"
    assert metric.t_utterance_end is not None and metric.t_first_response is not None


@pytest.mark.pipeline
def test_resent_request_starts_pipeline_once(live, monkeypatch):
    runs = []
    original = main.pipeline.run

    async def counting(turn_id):
        runs.append(turn_id)
        await original(turn_id)

    monkeypatch.setattr(main.pipeline, "run", counting)
    live.post("/v1/turns", json=rest_turn("a"))
    live.post("/v1/turns", json=rest_turn("a"))
    assert wait_until(lambda: main.core.turn("a").state == "speaking")
    live.post("/v1/turns", json=rest_turn("a"))  # 반영 뒤 재전송도 다시 시작하지 않는다
    time.sleep(0.1)
    assert runs == ["a"]
    history = [(e.data.turn_id, e.data.state) for e in bus.history("live-s") if e.type == "turn.state"]
    assert history == [("a", "processing"), ("a", "speaking")]
    assert len([e for e in store.all() if e.type == "turn_completed"]) == 1


class SlowUnderstand(FakeM2):
    async def understand(self, text, ctx):
        await asyncio.sleep(0.2)  # 이해하는 동안 취소·대체가 도착한다
        return self.intent


@pytest.mark.pipeline
def test_superseded_rest_turns_speak_once(live, monkeypatch):
    monkeypatch.setattr(main.pipeline, "m2", SlowUnderstand)
    live.post("/v1/turns", json=rest_turn("a"))
    live.post("/v1/turns/a/cancel", json={"reason": "barge_in"})
    live.post("/v1/turns", json=rest_turn("b"))
    live.post("/v1/turns", json=rest_turn("c", supersedes="b"))
    assert wait_until(lambda: len([e for e in store.all() if e.type == "turn_completed"]) == 3)
    for turn_id in "abc":
        assert main.core.turn(turn_id).state != "processing"
    speaking = [e.data.turn_id for e in bus.history("live-s") if e.type == "turn.state" and e.data.state == "speaking"]
    assert speaking == ["c"]
    late = [e.payload["outcome"] for e in store.all() if e.type == "turn_completed"]
    assert sorted(late) == ["cancelled", "cancelled", "refused"]  # 여행이 없어 need_trip


def test_timeout_fails_turn():
    core, _ = fresh()
    turn(core, "a")

    class Slow(FakeM2):
        async def understand(self, text, ctx):
            await asyncio.sleep(5)

    asyncio.run(Pipeline(core, m2=Slow, timeout_s=0.05).run("a"))
    assert core.turn("a").state == "failed"
    last = core.bus.history("s")[-1]
    assert last.data.state == "failed" and last.data.error.code == s.ErrorCode.INTERNAL
    [metric] = completed(core)
    assert metric.result == "timeout" and metric.payload["outcome"] == "failed"
    assert metric.payload["intent_type"] is None and metric.payload["stage_ms"]["understand"] is None


@pytest.mark.parametrize("stage", ["compute", "route"])
def test_exception_outside_m2_fails_turn(stage):
    core, _ = fresh()
    turn(core, "a")

    def boom(name):
        if name == stage:
            raise RuntimeError("boom")

    m2 = FakeM2(hook=boom)
    inner = computing_route(m2)

    def route_(intent, ctx):
        if stage == "route":
            raise RuntimeError("boom")
        return inner(intent, ctx)

    asyncio.run(Pipeline(core, m2=lambda: m2, route=route_).run("a"))
    assert core.turn("a").state == "failed"
    [metric] = completed(core)
    assert metric.result == "fail" and metric.payload["outcome"] == "failed"


# --- M2 실패 폴백: 실패로 끝내지 않고 되묻는다 -------------------------------------


def assert_clarify_fallback(core, reason, llm_timeout=False, trip_id=None):
    assert core.turn("a").state == "speaking"
    last = core.bus.history("s")[-1]
    assert (last.type, last.data.state) == ("turn.state", "speaking")
    assert last.data.reply.template_id == CLARIFY_UNKNOWN and last.data.reply.text == "문장:" + CLARIFY_UNKNOWN
    [metric] = completed(core)
    assert metric.result == "ok" and metric.payload["outcome"] == "fallback"
    assert metric.payload["fallback_reason"] == reason
    assert metric.payload["llm_timeout"] is llm_timeout
    if trip_id:  # 상태는 바꾸지 않는다
        assert core.get_ledger(trip_id).version == 1


def changing_route(intent, ctx):
    """정상이면 조건을 바꾸는 경로. 폴백하면 반영되지 않아야 한다."""
    return Plan(NOT_READY, apply=lambda ops, _: ops.patch_conditions(ops.basis.project([condition("x")], (), now=NOW)))


def test_bad_intent_from_m2_falls_back_to_clarify():
    core, trip = fresh()
    turn(core, "a")

    class Broken(FakeM2):
        async def understand(self, text, ctx):
            return {"type": "nope"}

    asyncio.run(Pipeline(core, m2=Broken, route=changing_route).run("a"))
    assert_clarify_fallback(core, "understand_invalid", trip_id=trip.id)
    [metric] = completed(core)
    assert metric.payload["intent_type"] == "unknown" and metric.payload["understand_source"] == "fallback"


def test_understand_exception_falls_back_to_clarify():
    core, trip = fresh()
    turn(core, "a")

    class Raising(FakeM2):
        async def understand(self, text, ctx):
            raise RuntimeError("m2 down")

    asyncio.run(Pipeline(core, m2=Raising, route=changing_route).run("a"))
    assert_clarify_fallback(core, "understand_error", trip_id=trip.id)


def test_understand_timeout_falls_back_to_clarify():
    core, trip = fresh()
    turn(core, "a")

    class Slow(FakeM2):
        async def understand(self, text, ctx):
            await asyncio.sleep(5)

    asyncio.run(Pipeline(core, m2=Slow, route=changing_route, m2_timeout_s=0.05).run("a"))
    assert_clarify_fallback(core, "understand_timeout", llm_timeout=True, trip_id=trip.id)


@pytest.mark.parametrize("failure", ["raise", "timeout", "empty"])
def test_render_failure_falls_back_to_clarify_without_applying(failure):
    core, trip = fresh()
    turn(core, "a")

    class BadRender(FakeM2):
        async def render(self, template_id, values):
            if template_id == CLARIFY_UNKNOWN:
                return await super().render(template_id, values)
            if failure == "raise":
                raise RuntimeError("render down")
            if failure == "timeout":
                await asyncio.sleep(5)
            return ""

    asyncio.run(Pipeline(core, m2=BadRender, route=changing_route, m2_timeout_s=0.05).run("a"))
    reason = {"raise": "render_error", "timeout": "render_timeout", "empty": "render_invalid"}[failure]
    assert_clarify_fallback(core, reason, trip_id=trip.id)


def test_failed_only_when_even_clarify_cannot_be_rendered():
    core, trip = fresh()
    turn(core, "a")

    class Mute(FakeM2):
        async def understand(self, text, ctx):
            raise RuntimeError("m2 down")

        async def render(self, template_id, values):
            raise RuntimeError("render down")

    asyncio.run(Pipeline(core, m2=Mute, route=changing_route).run("a"))
    assert core.turn("a").state == "failed"
    assert core.bus.history("s")[-1].data.error.code == s.ErrorCode.INTERNAL
    assert core.get_ledger(trip.id).version == 1
    [metric] = completed(core)
    assert metric.result == "fail" and metric.payload["outcome"] == "failed"
    assert metric.payload["fallback_reason"] == "understand_error"


def test_every_pipeline_template_has_a_stub_m2_sentence():
    """파이프라인이 쓰는 모든 템플릿 ID를 지금 M2가 문장으로 만든다. 모르는 ID는 고정 문장으로 떨어지므로 실패한다."""
    m2 = stubs.load("m2")
    unknown = m2.render("no.such.template", {})
    for template_id in TEMPLATE_IDS:
        text = m2.render(template_id, {})
        assert text and text != unknown, template_id
    assert m2.render(CLARIFY_UNKNOWN, {}) == UNKNOWN_TEXT
    assert m2.understand("음", s.UnderstandContext(session_id="s")).clarify_question_id in TEMPLATE_IDS


def test_cancelled_pipeline_task_does_not_leave_processing():
    core, _ = fresh()
    turn(core, "a")

    class Hang(FakeM2):
        async def understand(self, text, ctx):
            await asyncio.sleep(10)

    async def scenario():
        task = asyncio.ensure_future(Pipeline(core, m2=Hang).run("a"))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert core.turn("a").state == "failed"
    assert len(completed(core)) == 1


# --- 반영이 STALE_VERSION일 때 ----------------------------------------------------


def stale_route(core, trip, bumps):
    """반영에서 조건을 바꾸는 경로. 계산 중에 다른 요청이 조건 버전을 bumps번 올린다."""
    seen = []

    def compute(ctx):
        seen.append(ctx.basis.condition_version)
        if len(seen) <= bumps:
            version = core.get_ledger(trip.id).version
            core.patch_conditions(trip.id, s.ConditionPatch(
                request_id="touch-%d" % len(seen), base_version=version, set=[condition("k%d" % len(seen))]))

    plan = lambda intent, ctx: Plan("done", compute=compute,  # noqa: E731
                                    apply=lambda ops, _: ops.patch_conditions(ops.basis.project([condition("voice")], (), now=NOW)))
    return plan, seen


def test_stale_commit_retries_once_with_new_snapshot():
    core, trip = fresh()
    turn(core, "a")
    plan, seen = stale_route(core, trip, bumps=1)
    asyncio.run(Pipeline(core, m2=FakeM2, route=plan).run("a"))
    assert seen == [1, 2]  # 두 번째는 새 스냅숏
    assert core.turn("a").state == "speaking"
    assert "voice" in {c.key for c in core.get_ledger(trip.id).conditions}
    [metric] = completed(core)
    assert metric.payload["retried"] is True and metric.payload["outcome"] == "spoken"


def test_stale_twice_ends_with_apology_and_applies_nothing():
    core, trip = fresh()
    turn(core, "a")
    plan, seen = stale_route(core, trip, bumps=2)
    asyncio.run(Pipeline(core, m2=FakeM2, route=plan).run("a"))
    assert len(seen) == 2
    last = core.bus.history("s")[-1]
    assert last.data.state == "speaking" and last.data.reply.template_id == "sorry.retry"
    assert "voice" not in {c.key for c in core.get_ledger(trip.id).conditions}
    [metric] = completed(core)
    assert metric.payload["retried"] is True and metric.payload["outcome"] == "apologized"
    assert metric.result == "fail"


# --- 문맥(turn_context)·세션 규칙 ---------------------------------------------------


def test_turn_context_carries_create_values_and_last_pending_question():
    core, trip = fresh()
    observed = s.Observed(proposal_id="p1", condition_version=1)
    turn(core, "a", observed=observed)
    ctx = core.turn_context("a")
    assert ctx.observed == observed and ctx.barge_in is False and ctx.pending_question is None
    assert ctx.basis.trip_id == trip.id and ctx.basis.condition_version == 1

    asked = s.PendingQuestion(question_id="q1", kind="other")  # 변경안에 묶인 질문은 test_pipeline_approve
    core.commit_turn("a", None, s.TurnReply(template_id="ask", text="할까요?", pending_question=asked),
                     seen=ctx.seen_question)
    turn(core, "b")
    core.commit_turn("b", None, s.TurnReply(template_id="ok", text="네"), seen=core.turn_context("b").seen_question)
    turn(core, "c")
    # 가장 최근에 반영된 턴(b)의 질문: 없음
    assert core.turn_context("c").pending_question is None
    core.commit_turn("c", None, s.TurnReply(template_id="ask", text="할까요?", pending_question=asked),
                     seen=core.turn_context("c").seen_question)
    turn(core, "d")
    understand = core.turn_context("d").understand_context()
    assert understand.pending_question == asked and understand.trip_id == trip.id


def test_turn_context_is_none_for_cancelled_turn():
    core, _ = fresh()
    turn(core, "a")
    core.cancel_turn("a", s.TurnCancel(reason="user"))
    assert core.turn_context("a") is None


def test_one_active_trip_per_session():
    core, trip = fresh()
    with pytest.raises(Exception) as error:
        core.create_trip(s.TripCreate(request_id="trip-2", session_id="s"))
    assert error.value.code == s.ErrorCode.INVALID_STATE
    assert core.create_trip(s.TripCreate(request_id="trip", session_id="s")).id == trip.id  # 재전송은 같은 결과
    core.end_trip(trip.id, s.TripEnd(request_id="end"), main.fixed_summary)
    assert core.create_trip(s.TripCreate(request_id="trip-3", session_id="s")).id != trip.id


def test_commit_rejects_turn_from_other_session():
    core, trip = fresh(session="other")
    turn(core, "a", session="s")
    basis = core.snapshot(trip.id)
    with pytest.raises(Exception) as error:
        core.commit_turn("a", basis, s.TurnReply(template_id="t", text="네"),
                         lambda ops: ops.patch_conditions(ops.basis.project([condition("x")], (), now=NOW)), seen=None)
    assert error.value.code == s.ErrorCode.INVALID_STATE
    assert core.get_ledger(trip.id).version == 1
