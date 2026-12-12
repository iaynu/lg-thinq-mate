"""대화 파이프라인(M6). 접수한 턴 하나를 이해 → 경로 정하기 → 계산 → 문장 → 반영까지 처리한다.

의존 방향은 pipeline → core 한 방향이다. core는 파이프라인을 모른다.

순서(턴 하나, 새로 만든 턴에만 1번 실행)
  ① core.turn_context()   잠금 1번: Basis·열린 변경안·후보·직전 질문·observed·barge_in
  ② m2.understand()       잠금 밖. Intent
  ③ route()               순수 함수. Intent + 문맥 → Plan
  ④ 계산                   잠금 밖. Plan.compute(M4·M5 호출 자리)
  ⑤ m2.render()           응답 문장
  ⑥ core.commit_turn()    잠금 안에서 버전·턴 상태를 다시 확인하고 반영

- 취소 확인은 ②와 ④ 뒤에 한다. 취소된 턴이면 다음 단계를 부르지 않는다. 정확성은 commit_turn이 보장한다
  (확인과 반영 사이에 취소돼도 commit_turn이 TURN_CANCELLED로 버린다).
- 반영이 STALE_VERSION이면 새 문맥으로 ③부터 1번만 다시 한다. 또 실패하면 사과 문장으로 끝낸다.
- M2(understand·render)가 예외·시간 초과·잘못된 Intent를 내면 실패로 끝내지 않고 unknown 의도로 바꿔
  되묻기 문장을 말한다(상태는 바꾸지 않는다). 그 되묻기 문장마저 만들 수 없을 때만 failed다.
- 어떤 경우에도 턴을 processing에 남기지 않는다: 전체 제한 시간 초과, 작업 취소, 그 밖의 예외는 fail_turn.
- 턴마다 지표 turn_completed 1건(취소·실패도 같은 모양). 구간 길이는 단조 시계로 잰다(clock.monotonic).
- 응답 문장의 숫자는 M4·M5 결과 값으로만 채운다(통합 규칙 4). 이 단위에서는 숫자를 만들지 않는다.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

import stubs
from app import clock
from app.core import Core, TurnContext, TurnOps, _call
from app.errors import ApiError
from schemas import ErrorCode, Intent, IntentType, MetricEvent, PendingQuestion, TurnReply

log = logging.getLogger(__name__)

TURN_TIMEOUT_S = 6.0  # 초기값. 발화 끝 → 응답 시작 목표(중앙값 3초)의 두 배
M2_TIMEOUT_S = 2.0    # understand·render 한 번의 제한 시간. 넘기면 되묻기로 폴백한다(await 지점에서만 걸린다)
STAGES = ("queue", "context", "understand", "route", "engine", "render", "commit", "server_total")

# 응답 템플릿 ID. 문장은 M2 render가 만든다.
CLARIFY_UNKNOWN = "clarify.unknown"  # "잘 못 들었어요. 다시 말씀해 주세요."
NEED_TRIP = "need_trip"              # 진행 중 여행이 없는데 start_travel이 아닌 요청
NOT_READY = "not_ready"              # 의도별 처리가 아직 없는 요청(다음 단위에서 채운다)
SORRY_RETRY = "sorry.retry"          # 다시 해도 버전이 맞지 않을 때의 사과
TEMPLATE_IDS = (CLARIFY_UNKNOWN, NEED_TRIP, NOT_READY, SORRY_RETRY)  # 파이프라인이 쓰는 모든 템플릿 ID


def fallback_intent() -> Intent:
    """M2 이해가 실패했을 때 대신 쓰는 의도. 되묻기로 간다."""
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id=CLARIFY_UNKNOWN, source="fallback")


@dataclass
class Plan:
    """route()의 결과. 무엇을 계산하고, 무엇을 반영하고, 무엇이라고 말할지."""

    template_id: str
    values: Dict[str, Any] = field(default_factory=dict)  # 숫자는 compute 결과에서만 넣는다
    pending_question: Optional[PendingQuestion] = None
    outcome: str = "spoken"  # spoken | clarified
    compute: Optional[Callable[[TurnContext], Any]] = None   # ④ 잠금 밖 계산(동기·비동기 모두)
    apply: Optional[Callable[[TurnOps, Any], Any]] = None    # ⑥ commit_turn 안에서 (ops, 계산 결과)로 실행


def route(intent: Intent, ctx: TurnContext) -> Plan:
    """순수 함수. 상태를 읽거나 바꾸지 않는다. 의도별 처리는 다음 단위에서 더한다."""
    if intent.type == IntentType.UNKNOWN or intent.needs_clarification:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, outcome="clarified")
    if ctx.trip is None and intent.type != IntentType.START_TRAVEL:
        return Plan(NEED_TRIP, outcome="clarified")
    return Plan(NOT_READY)


class _Stop(Exception):
    """턴이 취소돼 더 진행하지 않는다."""


class _M2Failed(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # 예: understand_error, understand_timeout, understand_invalid, render_error


@dataclass
class _Run:
    turn_id: str
    started: float
    stage_ms: Dict[str, Optional[int]] = field(default_factory=lambda: {k: None for k in STAGES})
    intent: Optional[Intent] = None
    retried: bool = False
    outcome: Optional[str] = None  # spoken | clarified | fallback | apologized | cancelled | failed
    result: Optional[str] = None   # ok | fail | timeout | unknown(취소)
    fallback_reason: Optional[str] = None  # M2 폴백 이유. 폴백하지 않았으면 None
    llm_timeout: bool = False
    t_first_response: Any = None

    def add(self, stage: str, start: float) -> None:
        self.stage_ms[stage] = (self.stage_ms[stage] or 0) + clock.elapsed_ms(start)


class Pipeline:
    def __init__(self, core: Core, m2: Callable[[], Any] = lambda: stubs.load("m2"),
                 route: Callable[[Intent, TurnContext], Plan] = route,
                 timeout_s: float = TURN_TIMEOUT_S, m2_timeout_s: float = M2_TIMEOUT_S) -> None:
        self.core = core
        self.m2 = m2  # 호출할 때마다 모듈을 가져온다(STUB_MODE를 그때 읽는다)
        self.route = route
        self.timeout_s = timeout_s
        self.m2_timeout_s = m2_timeout_s

    async def run(self, turn_id: str) -> None:
        run = _Run(turn_id, clock.monotonic())
        try:
            await asyncio.wait_for(self._steps(run), self.timeout_s)
        except _Stop:
            run.outcome, run.result = "cancelled", "unknown"
        except asyncio.TimeoutError:
            run.outcome, run.result = "failed", "timeout"
            self.core.fail_turn(turn_id, ApiError(ErrorCode.INTERNAL, "턴 처리 시간이 초과됐습니다"))
        except ApiError as error:
            run.outcome = "failed"
            self.core.fail_turn(turn_id, error)
        except Exception:
            log.exception("turn %s failed", turn_id)
            run.outcome = "failed"
            self.core.fail_turn(turn_id, ApiError(ErrorCode.INTERNAL, "턴 처리 중 오류가 났습니다"))
        finally:
            # 작업 자체가 취소돼도(서버 종료 등) processing으로 남기지 않는다.
            turn = self.core.turn(turn_id)
            if turn is not None and turn.state == "processing":
                self.core.fail_turn(turn_id, ApiError(ErrorCode.INTERNAL, "턴 처리가 중단됐습니다"))
            self._record(run)

    # --- 단계 -------------------------------------------------------------------

    async def _steps(self, run: _Run) -> None:
        ctx = self._context(run)                                     # ①
        m2 = self.m2()

        t = clock.monotonic()                                        # ②
        try:
            intent = await self._understand(m2, ctx)
        except _M2Failed as failure:
            run.fallback_reason = failure.reason
            run.llm_timeout = failure.reason.endswith("timeout")
            intent = fallback_intent()
        run.add("understand", t)
        run.intent = intent
        self._check_cancel(run)

        for attempt in range(2):
            t = clock.monotonic()                                    # ③
            # 이해에 실패했으면 경로와 무관하게 되묻기만 한다(상태를 바꾸지 않는다).
            plan = Plan(CLARIFY_UNKNOWN, outcome="clarified") if run.fallback_reason else self.route(intent, ctx)
            run.add("route", t)

            computed = None
            if plan.compute is not None:                             # ④
                t = clock.monotonic()
                computed = await _call(plan.compute, ctx)
                run.add("engine", t)
            self._check_cancel(run)

            try:
                reply = await self._render(run, m2, plan)            # ⑤
            except _M2Failed as failure:
                # 문장을 만들 수 없다: 반영하지 않고 되묻는다. 되묻기 문장도 실패하면 failed.
                run.fallback_reason = run.fallback_reason or failure.reason
                reply = await self._render_clarify(run, m2)
                self._commit(run, None, reply, None)
                run.outcome, run.result = "fallback", "ok"
                return

            apply = None
            if plan.apply is not None:
                apply = lambda ops, plan=plan, computed=computed: plan.apply(ops, computed)  # noqa: E731
            try:
                self._commit(run, ctx, reply, apply)                 # ⑥
            except ApiError as error:
                if error.code != ErrorCode.STALE_VERSION:
                    raise
                if attempt == 0:
                    run.retried = True
                    ctx = self._context(run)  # 새 스냅숏으로 ③부터 1번만 다시
                    continue
                # 다시 해도 버전이 맞지 않는다: 아무것도 반영하지 않고 사과한다.
                try:
                    sorry = await self._render(run, m2, Plan(SORRY_RETRY))
                except _M2Failed as failure:
                    run.fallback_reason = run.fallback_reason or failure.reason
                    sorry = await self._render_clarify(run, m2)
                self._commit(run, None, sorry, None)
                run.outcome, run.result = "apologized", "fail"
                return
            run.outcome = "fallback" if run.fallback_reason else plan.outcome
            run.result = "ok"
            return

    def _context(self, run: _Run) -> TurnContext:
        t = clock.monotonic()
        ctx = self.core.turn_context(run.turn_id)
        run.add("context", t)
        if ctx is None:
            raise _Stop  # 시작 전에 취소됐다
        return ctx

    def _check_cancel(self, run: _Run) -> None:
        turn = self.core.turn(run.turn_id)
        if turn is None or turn.state != "processing":
            raise _Stop

    async def _m2_call(self, name: str, fn: Callable[..., Any], *args: Any) -> Any:
        """M2 호출 하나. 예외·시간 초과를 _M2Failed로 바꾼다(작업 취소는 그대로 올린다)."""
        try:
            return await asyncio.wait_for(_call(fn, *args), self.m2_timeout_s)
        except asyncio.TimeoutError:
            raise _M2Failed(name + "_timeout")
        except Exception:
            log.exception("m2.%s failed", name)
            raise _M2Failed(name + "_error")

    async def _understand(self, m2: Any, ctx: TurnContext) -> Intent:
        raw = await self._m2_call("understand", m2.understand, ctx.turn.text or "", ctx.understand_context())
        try:
            return Intent.model_validate(raw)
        except Exception:
            raise _M2Failed("understand_invalid")

    async def _render(self, run: _Run, m2: Any, plan: Plan) -> TurnReply:
        t = clock.monotonic()
        try:
            text = await self._m2_call("render", m2.render, plan.template_id, plan.values)
            if not isinstance(text, str) or not text:
                raise _M2Failed("render_invalid")
        finally:
            run.add("render", t)
        return TurnReply(template_id=plan.template_id, values=plan.values, text=text,
                         pending_question=plan.pending_question)

    async def _render_clarify(self, run: _Run, m2: Any) -> TurnReply:
        """폴백 되묻기 문장. 이것마저 실패하면 예외가 올라가 failed로 끝난다."""
        try:
            return await self._render(run, m2, Plan(CLARIFY_UNKNOWN))
        except _M2Failed as failure:
            raise ApiError(ErrorCode.INTERNAL, "응답 문장을 만들 수 없습니다: " + failure.reason)

    def _commit(self, run: _Run, ctx: Optional[TurnContext], reply: TurnReply,
                apply: Optional[Callable[[TurnOps], Any]]) -> None:
        t = clock.monotonic()
        try:
            self.core.commit_turn(run.turn_id, ctx.basis if ctx else None, reply, apply)
        except ApiError as error:
            run.add("commit", t)
            if error.code == ErrorCode.TURN_CANCELLED:
                raise _Stop  # 확인 뒤에 취소됐다. commit_turn이 결과를 버렸다
            raise
        run.add("commit", t)
        run.t_first_response = clock.now()  # speaking을 반영한 시각

    # --- 지표 -------------------------------------------------------------------

    def _record(self, run: _Run) -> None:
        record = self.core.turn_record(run.turn_id)
        if record is None:
            return
        end = clock.monotonic()
        accepted = record.accepted_at if record.accepted_at is not None else run.started
        run.stage_ms["queue"] = clock.elapsed_ms(accepted, run.started)
        run.stage_ms["server_total"] = clock.elapsed_ms(accepted, end)
        if record.turn.state == "cancelled":  # 최종 상태가 cancelled면 늘 cancelled(턴 성공률의 분모에서 뺀다)
            run.outcome, run.result = "cancelled", "unknown"
        elif run.outcome is None:  # 예상 밖의 종료(작업 취소 등)
            run.outcome = "failed"
        result = run.result or ("ok" if run.outcome in ("spoken", "clarified", "fallback") else "fail")
        turn = record.turn
        self.core.metrics.add(MetricEvent(
            session_id=turn.session_id, request_id=turn.request_id, type="turn_completed",
            input_mode=turn.input_mode, simulated=False, result=result,
            t_utterance_end=record.t_utterance_end, t_first_response=run.t_first_response,
            t_result=clock.now(),
            payload={
                "turn_id": turn.id,
                "intent_type": run.intent.type.value if run.intent else None,
                "understand_source": run.intent.source if run.intent else None,
                "stage_ms": dict(run.stage_ms),
                "llm_timeout": run.llm_timeout,  # M2 understand 시간 초과(LLM은 단위 5에서 연결)
                "retried": run.retried,
                "outcome": run.outcome,
                "fallback_reason": run.fallback_reason,
            },
        ))
