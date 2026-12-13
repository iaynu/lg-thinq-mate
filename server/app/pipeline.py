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
from typing import Any, Callable, Dict, Optional, Tuple

import stubs
from app import clock
from app.approval import DECISION_INTENTS, resolve_decision_target
from app.core import Core, Projection, TurnContext, TurnOps, _call
from app.errors import ApiError
from schemas import Candidate, ConditionLedger, ErrorCode, Intent, IntentType, MetricEvent, PendingQuestion, TurnReply

log = logging.getLogger(__name__)

TURN_TIMEOUT_S = 6.0  # 초기값. 발화 끝 → 응답 시작 목표(중앙값 3초)의 두 배
M2_TIMEOUT_S = 2.0    # understand·render 한 번의 제한 시간. 넘기면 되묻기로 폴백한다(await 지점에서만 걸린다)
STAGES = ("queue", "context", "understand", "route", "engine", "render", "commit", "server_total")

# 응답 템플릿 ID. 문장은 M2 render가 만든다.
CLARIFY_UNKNOWN = "clarify.unknown"  # "잘 못 들었어요. 다시 말씀해 주세요."
NEED_TRIP = "need_trip"              # 진행 중 여행이 없는데 start_travel이 아닌 요청
NOT_READY = "not_ready"              # 의도별 처리가 아직 없는 요청(다음 단위에서 채운다)
SORRY_RETRY = "sorry.retry"          # 다시 해도 버전이 맞지 않을 때의 사과
CLARIFY_REPEAT = "clarify.repeat"            # 읽기 요청의 신뢰도 미달: "다시 말씀해 주세요."
CLARIFY_NO_QUESTION = "clarify.no_question"  # 직전 질문이 승인 요청이 아닌데 온 "응"
CONFIRM_COURSE = "ask.confirm_course"        # 승인 재확인: "이 코스로 확정할까요?"(approve_proposal 질문)
ASK_WHICH = "error.ambiguous_target"         # "어느 변경안인지 알려 주세요."(질문 유지)
ALREADY_DONE = "error.proposal_not_open"     # "그 변경안은 이미 처리됐어요."(질문 지움)
CANNOT_NOW = "error.invalid_state"           # "지금은 그 요청을 할 수 없어요."(질문 지움)
PRESS_CONFIRM = "ask.press_confirm"          # 같은 대상 재확인 반복(본 것 다름·빔): "화면에서 확정을 눌러 주세요."
AFTER_QUESTION = "ask.after_question"        # 같은 대상 재확인 반복(끼어들기): "질문이 끝난 뒤에 말씀해 주세요."
REREAD_LIST = "clarify.reread_list"          # 번호 선택인데 본 목록 버전이 다르거나 빔: 목록을 다시 보게 한다
CLARIFY_DECISION = "clarify.decision"        # 확신도 낮은 거절·보류: 어떻게 할지 확실하지 않다
ACK = {"approve": "ack.approved", "reject": "ack.rejected", "hold": "ack.held"}
TEMPLATE_IDS = (CLARIFY_UNKNOWN, NEED_TRIP, NOT_READY, SORRY_RETRY, CLARIFY_REPEAT, CLARIFY_NO_QUESTION,
                CONFIRM_COURSE, ASK_WHICH, ALREADY_DONE, CANNOT_NOW, PRESS_CONFIRM, AFTER_QUESTION, REREAD_LIST,
                CLARIFY_DECISION, *ACK.values())  # 파이프라인이 쓰는 모든 템플릿 ID

# 신뢰도 기준. 미달이면 되묻고 상태를 바꾸지 않는다. 규칙(source=rule)은 M2가 confidence 1.0으로 낸다.
MIN_CONFIDENCE_APPROVE = 0.9  # 승인
MIN_CONFIDENCE_CHANGE = 0.7   # 그 밖의 상태 변경(거절·보류, 조건, 번호 선택, 되돌리기, 종료 등)
MIN_CONFIDENCE_READ = 0.5     # 읽기(추천 요청, 자세히, 비슷한 곳, 쉬기)
READ_INTENTS = (IntentType.RECOMMEND, IntentType.MORE_DETAILS, IntentType.FIND_SIMILAR, IntentType.REQUEST_REST)

# 반영(commit_turn) 중 오류를 말로 바꾸는 표. 아무것도 반영하지 않고 한 번 말한다. (템플릿, 직전 질문 유지)
SPOKEN_ERRORS = {
    ErrorCode.AMBIGUOUS_TARGET: (ASK_WHICH, True),
    ErrorCode.PROPOSAL_NOT_OPEN: (ALREADY_DONE, False),
    ErrorCode.INVALID_STATE: (CANNOT_NOW, False),
}

KEEP = "keep"  # Plan.pending_question: 직전 질문을 그대로 싣는다


def min_confidence(intent_type: IntentType) -> float:
    if intent_type == IntentType.APPROVE:
        return MIN_CONFIDENCE_APPROVE
    if intent_type in READ_INTENTS:
        return MIN_CONFIDENCE_READ
    return MIN_CONFIDENCE_CHANGE


def fallback_intent() -> Intent:
    """M2 이해가 실패했을 때 대신 쓰는 의도. 되묻기로 간다."""
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id=CLARIFY_UNKNOWN, source="fallback")


@dataclass
class Plan:
    """route()의 결과. 무엇을 계산하고, 무엇을 반영하고, 무엇이라고 말할지."""

    template_id: str
    values: Dict[str, Any] = field(default_factory=dict)  # 숫자는 compute 결과에서만 넣는다
    # 응답에 실을 직전 질문. KEEP이면 문맥의 직전 질문을 그대로(되묻기·사과·처리 불가),
    # None이면 지운다(그 밖의 응답), PendingQuestion이면 새로 묻는다.
    pending_question: Any = None
    # 승인이 아닌 새 질문을 묻는 응답은 질문을 실을 수 없을 때(question_blocked) 말할 질문 없는 문장의
    # 템플릿을 반드시 함께 둔다. 들리는 문장이 질문인데 질문이 실리지 않는 일이 없게 한다.
    template_without_question: Optional[str] = None
    outcome: str = "spoken"  # spoken | clarified | refused
    spoken_error: Optional[str] = None  # refused일 때 거절 이유(ErrorCode 값). 지표 payload.spoken_error
    compute: Optional[Callable[[TurnContext], Any]] = None   # ④ 잠금 밖 계산(동기·비동기 모두)
    apply: Optional[Callable[[TurnOps, Any], Any]] = None    # ⑥ commit_turn 안에서 (ops, 계산 결과)로 실행

    def __post_init__(self) -> None:
        asks = self.pending_question
        if (isinstance(asks, PendingQuestion) and asks.kind != "approve_proposal"
                and self.template_without_question is None):
            raise ValueError("승인이 아닌 질문을 묻는 Plan에는 template_without_question이 필요합니다: "
                             + self.template_id)


def question_for(planned: Any, ctx: TurnContext) -> Optional[PendingQuestion]:
    """응답에 실을 직전 질문(Plan.pending_question 규칙). 들리는 문장과 실린 질문은 늘 같아야 한다.

    - KEEP: 지금 질문을 그대로 싣는다. 다만 끼어들기로 끊긴 질문은 다시 싣지 않는다(끊은 이 턴에게만
      유효했다). 못 알아들은 말로 끊은 뒤의 "응"이 끊긴 질문의 승인이 되는 구멍을 막는다.
    - None: 지운다.
    - PendingQuestion: 새로 묻는다. 단 열린 변경안이 있으면 승인 질문이 아닌 새 질문(예: "더 볼까요?")은
      싣지 않고 질문 없이 말한다. 기존 승인 질문을 대신 싣지 않는다(문장은 "더 볼까요?"인데 "응"이 코스를
      승인하게 된다). 이때 문장도 질문 없는 쪽(Plan.template_without_question)을 쓴다.
    """
    if planned == KEEP:
        return None if ctx.question_interrupted else ctx.pending_question
    if question_blocked(planned, ctx):
        return None
    return planned


def question_blocked(planned: Any, ctx: TurnContext) -> bool:
    """새 질문을 실을 수 없는가(열린 변경안이 있는데 승인 질문이 아닌 질문)."""
    return isinstance(planned, PendingQuestion) and planned.kind != "approve_proposal" and bool(ctx.open_proposals)


def route(intent: Intent, ctx: TurnContext) -> Plan:
    """순수 함수. 상태를 읽거나 바꾸지 않는다(바꾸는 일은 Plan.apply가 commit_turn 안에서 한다)."""
    if ctx.dropped_question == "proposal_closed" and _answers_question(intent):
        # 질문의 변경안이 그사이 화면 등에서 처리됐다: "모르겠어요"가 아니라 이미 처리됐다고 말한다.
        return Plan(ALREADY_DONE, pending_question=None, outcome="refused",
                    spoken_error=ErrorCode.PROPOSAL_NOT_OPEN.value)
    if intent.type == IntentType.UNKNOWN or intent.needs_clarification:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if ctx.trip is None and intent.type != IntentType.START_TRAVEL:
        return Plan(NEED_TRIP, pending_question=KEEP, outcome="clarified")
    if intent.type in DECISION_INTENTS:
        return _decision(intent, ctx)
    if intent.confidence < min_confidence(intent.type):
        if intent.type in READ_INTENTS:
            return Plan(CLARIFY_REPEAT, pending_question=KEEP, outcome="clarified")
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.SELECT_CANDIDATE and not _saw_current_list(ctx):
        # 번호는 사용자가 본 목록에 묶는다. 본 목록 버전이 지금과 다르거나 비면 받지 않고 목록을 다시 보게 한다.
        return Plan(REREAD_LIST, pending_question=KEEP, outcome="clarified")
    return Plan(NOT_READY, pending_question=KEEP)  # 의도별 처리는 다음 단위에서 더한다


def _answers_question(intent: Intent) -> bool:
    """직전 질문에 대한 짧은 답(응·아니·보류)으로 보이는가. M2가 질문 없음으로 되물은 경우 포함."""
    return intent.type in DECISION_INTENTS or intent.clarify_question_id == CLARIFY_NO_QUESTION


def _saw_current_list(ctx: TurnContext) -> bool:
    current = ctx.basis.list_version if ctx.basis else None
    return current is not None and ctx.observed.list_version == current


def _decision(intent: Intent, ctx: TurnContext) -> Plan:
    """승인·거절·보류. 대상은 approval.resolve_decision_target이 정하고, 게이트(ops.decide)는 반영 때 부른다."""
    decision = {IntentType.APPROVE: "approve", IntentType.REJECT: "reject", IntentType.HOLD: "hold"}[intent.type]
    kind, value = resolve_decision_target(intent, ctx.observed, ctx.open_proposals, ctx.pending_question,
                                          ctx.barge_in, min_confidence(intent.type))
    if kind == "approve":
        return Plan(ACK[decision], pending_question=None,
                    apply=lambda ops, _computed: ops.decide(value, decision))
    if kind == "ignore":  # 직전 질문이 승인 요청이 아니다: "응"은 승인이 아니다
        open_ids = [p.id for p in ctx.open_proposals]
        if decision == "approve" and len(open_ids) == 1 and ctx.observed.proposal_id == open_ids[0]:
            # 다만 열린 1개를 보고 있는 긍정이면 그 변경안으로 확정할지 묻는다(승인은 다음 "응"에서).
            question = PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=open_ids[0])
            return Plan(CONFIRM_COURSE, pending_question=question, outcome="clarified")
        return Plan(CLARIFY_NO_QUESTION, pending_question=KEEP, outcome="clarified")
    if value == "ambiguous_target":
        return Plan(ASK_WHICH, pending_question=KEEP, outcome="clarified")
    if value == "target_not_open":
        return Plan(ALREADY_DONE, pending_question=None, outcome="refused",
                    spoken_error=ErrorCode.PROPOSAL_NOT_OPEN.value)
    if decision == "approve":  # low_confidence, barge_in, observed_mismatch: 다시 확인한다
        question = _confirm_question(intent, ctx)
        if question is None:  # 대상을 정할 수 없다: "이 코스로"라고 묻지 않는다
            return Plan(ASK_WHICH, pending_question=KEEP, outcome="clarified")
        current = ctx.pending_question
        if (current is not None and current.question_id == CONFIRM_COURSE
                and current.proposal_id == question.proposal_id and value in ("barge_in", "observed_mismatch")):
            # 같은 대상을 또 재확인하게 됐다: 문장만 바꾸고 질문은 유지한다(그 뒤의 올바른 "응"은 승인된다).
            # 본 것이 대상과 다르거나 비면 기다려도 통과하지 않으므로 끼어들기여도 화면 확정을 안내한다.
            # 끊긴 질문이어도 같은 대상의 확정 질문을 이 턴이 다시 묻는 것이므로 명시해서 싣는다.
            seen = ctx.observed.proposal_id == question.proposal_id
            template_id = AFTER_QUESTION if seen else PRESS_CONFIRM
            return Plan(template_id, pending_question=current, outcome="clarified")
        return Plan(CONFIRM_COURSE, pending_question=question, outcome="clarified")
    # 확신도 낮은 거절·보류: 잘 못 들은 것이 아니라 어떻게 할지 확실하지 않다(상태는 바꾸지 않는다).
    return Plan(CLARIFY_DECISION, pending_question=KEEP, outcome="clarified")


def _confirm_question(intent: Intent, ctx: TurnContext) -> Optional[PendingQuestion]:
    """"이 코스로 확정할까요?"가 묻는 변경안. 정할 수 없으면 None(대신 "어느 변경안인지" 되묻는다)."""
    open_ids = [p.id for p in ctx.open_proposals]
    named = intent.slots.get("proposal_id")
    if named in open_ids:
        target = named
    elif len(open_ids) == 1:
        target = open_ids[0]
    else:
        target = ctx.pending_question.proposal_id if ctx.pending_question else None
    if target is None:
        return None
    return PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=target)


# --- 조건 변경 체인: 조건 변경 → 계산 1단계 -------------------------------------------
# ③ route가 ctx.basis.project(sets, removes)로 Projection을 만든다(잠금 밖, 저장하지 않는다).
# ④ chain_compute가 projection.ledger로 계산 1단계(recommend)만 한다. 부작용 없음.
# ⑥ chain_apply가 한 commit_turn 안에서 조건과 후보를 함께 반영한다. 계산이 실패했으면 조건만 반영한다.
#    그사이 원장이 바뀌었으면 STALE_VERSION으로 둘 다 남지 않는다(파이프라인이 새 문맥으로 1번 다시 한다).


@dataclass(frozen=True)
class Chained:
    """조건 변경 뒤 계산 1단계의 결과. 계산이 실패하면 candidates는 None이고 error에 사유를 둔다."""

    candidates: Optional[Tuple[Candidate, ...]] = None
    error: Optional[str] = None


def chain_compute(projection: Projection,
                  recommend: Callable[[ConditionLedger], Any]) -> Callable[[TurnContext], Any]:
    """Plan.compute용. recommend에는 projection 원장의 복사본을 넘겨 계산이 원장을 바꿀 수 없게 한다."""

    async def compute(_ctx: TurnContext) -> Chained:
        try:
            candidates = await _call(recommend, projection.ledger.model_copy(deep=True))
        except Exception as error:  # 계산 실패는 조건만 반영하는 경로로(취소는 BaseException이라 잡지 않는다)
            log.warning("조건 변경 뒤 계산 실패: %r", error)
            return Chained(error=type(error).__name__)
        return Chained(candidates=tuple(candidates))

    return compute


def chain_apply(projection: Projection) -> Callable[[TurnOps, Any], Any]:
    """Plan.apply용. 조건을 저장하고, 계산 결과가 있으면 같은 원장 버전으로 후보를 저장한다."""

    def apply(ops: TurnOps, chained: Any) -> Any:
        ledger = ops.patch_conditions(projection)
        if isinstance(chained, Chained) and chained.candidates is not None:
            ops.set_candidates(chained.candidates, projection.ledger.version)
        return ledger

    return apply


def conditions_only_apply(projection: Projection) -> Callable[[TurnOps, Any], Any]:
    """Plan.apply용. 계산 없이(또는 계산 결과를 버리고) 조건만 반영한다."""
    return lambda ops, _computed: ops.patch_conditions(projection)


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
    outcome: Optional[str] = None  # spoken | clarified | refused | fallback | apologized | cancelled | failed
    result: Optional[str] = None   # ok | fail | timeout | unknown(취소)
    fallback_reason: Optional[str] = None  # M2 폴백 이유. 폴백하지 않았으면 None
    llm_timeout: bool = False
    spoken_error: Optional[str] = None  # 말로 바꾼 반영 오류 코드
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
            plan = (Plan(CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified") if run.fallback_reason
                    else self.route(intent, ctx))
            run.add("route", t)

            computed = None
            if plan.compute is not None:                             # ④
                t = clock.monotonic()
                computed = await _call(plan.compute, ctx)
                run.add("engine", t)
            self._check_cancel(run)

            try:
                reply = await self._render(run, m2, plan, ctx)       # ⑤
            except _M2Failed as failure:
                # 문장을 만들 수 없다: 반영하지 않고 되묻는다. 되묻기 문장도 실패하면 failed.
                run.fallback_reason = run.fallback_reason or failure.reason
                reply = await self._render_clarify(run, m2, ctx)
                self._commit(run, None, reply, None)
                run.outcome, run.result = "fallback", "ok"
                return

            apply = None
            if plan.apply is not None:
                apply = lambda ops, plan=plan, computed=computed: plan.apply(ops, computed)  # noqa: E731
            try:
                self._commit(run, ctx, reply, apply)                 # ⑥
            except ApiError as error:
                if error.code in SPOKEN_ERRORS:
                    # 반영 중 오류를 말로 바꾼다. apply가 쓴 것은 버려졌고, 말만 한 번 반영한다.
                    template_id, keep = SPOKEN_ERRORS[error.code]
                    spoken = Plan(template_id, pending_question=KEEP if keep else None)
                    try:
                        reply = await self._render(run, m2, spoken, ctx)
                    except _M2Failed as failure:
                        run.fallback_reason = run.fallback_reason or failure.reason
                        reply = await self._render_clarify(run, m2, ctx)
                    self._commit(run, None, reply, None)
                    run.outcome, run.result = "refused", "ok"
                    run.spoken_error = error.code.value
                    return
                if error.code != ErrorCode.STALE_VERSION:
                    raise
                if attempt == 0:
                    run.retried = True
                    ctx = self._context(run)  # 새 스냅숏으로 ③부터 1번만 다시
                    continue
                # 다시 해도 버전이 맞지 않는다: 아무것도 반영하지 않고 사과한다.
                try:
                    sorry = await self._render(run, m2, Plan(SORRY_RETRY, pending_question=KEEP), ctx)
                except _M2Failed as failure:
                    run.fallback_reason = run.fallback_reason or failure.reason
                    sorry = await self._render_clarify(run, m2, ctx)
                self._commit(run, None, sorry, None)
                run.outcome, run.result = "apologized", "fail"
                return
            run.outcome = "fallback" if run.fallback_reason else plan.outcome
            run.spoken_error = plan.spoken_error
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

    async def _render(self, run: _Run, m2: Any, plan: Plan, ctx: TurnContext) -> TurnReply:
        """문장은 M2가 만들고(문자열 또는 TurnReply), 직전 질문은 파이프라인이 정한다(Plan.pending_question)."""
        t = clock.monotonic()
        # 질문을 실을 수 없으면 질문 없는 문장을 쓴다(들리는 문장과 실린 질문을 맞춘다).
        template_id = plan.template_without_question if question_blocked(plan.pending_question, ctx) \
            else plan.template_id
        try:
            rendered = await self._m2_call("render", m2.render, template_id, plan.values)
            text = rendered.text if isinstance(rendered, TurnReply) else rendered
            if not isinstance(text, str) or not text:
                raise _M2Failed("render_invalid")
        finally:
            run.add("render", t)
        question = question_for(plan.pending_question, ctx)
        return TurnReply(template_id=template_id, values=plan.values, text=text, pending_question=question)

    async def _render_clarify(self, run: _Run, m2: Any, ctx: TurnContext) -> TurnReply:
        """폴백 되묻기 문장(직전 질문 유지). 이것마저 실패하면 예외가 올라가 failed로 끝난다."""
        try:
            return await self._render(run, m2, Plan(CLARIFY_UNKNOWN, pending_question=KEEP), ctx)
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
        result = run.result or ("ok" if run.outcome in ("spoken", "clarified", "refused", "fallback") else "fail")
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
                "spoken_error": run.spoken_error,
            },
        ))
