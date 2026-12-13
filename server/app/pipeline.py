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
- 반영이 STALE_VERSION·PROPOSAL_NOT_OPEN이면 새 문맥으로 ③부터 1번만 다시 한다. 또 실패하면 사과 문장으로 끝낸다.
- M2(understand·render)가 예외·시간 초과·잘못된 Intent를 내면 실패로 끝내지 않고 unknown 의도로 바꿔
  되묻기 문장을 말한다(상태는 바꾸지 않는다). 그 되묻기 문장마저 만들 수 없을 때만 failed다.
- 어떤 경우에도 턴을 processing에 남기지 않는다: 전체 제한 시간 초과, 작업 취소, 그 밖의 예외는 fail_turn.
- 턴마다 지표 turn_completed 1건(취소·실패도 같은 모양). 구간 길이는 단조 시계로 잰다(clock.monotonic).
- 응답 문장의 숫자는 M4·M5 결과 값으로만 채운다(통합 규칙 4). 이 단위에서는 숫자를 만들지 않는다.
- 조건 변경(set_condition·recommend): route가 바뀌는 것만 골라 ctx.basis.project(now=ctx.now)로 다음 원장을
  만들고, ④에서 그 원장으로 M4 recommend 1번(엔진 제한 시간 안), ⑥에서 조건과 후보를 한 번에 반영한다.
  응답 문장은 계산 결과를 본 뒤 Plan.respond로 정한다(후보 2개 이상·1개·0개, 계산 실패).
"""

import asyncio
import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import stubs
from app import clock
from app.approval import DECISION_INTENTS, resolve_decision_target
from app.core import (  # noqa: F401 (effective_change: 테스트가 여기서 가져온다)
    Core, Projection, TurnContext, TurnOps, _call, call_engine, effective_change, new_proposal_id, pick_destination,
)
from app.errors import ApiError
from app.fixtures import load
from schemas import (
    Candidate, ConditionCheck, ConditionLedger, ErrorCode, Intent, IntentType, Itinerary, MetricEvent, PendingQuestion,
    SetModeSlots, Trip, TripConditionInput, TripSummary, TurnReply,
)

log = logging.getLogger(__name__)

TURN_TIMEOUT_S = 6.0  # 초기값. 발화 끝 → 응답 시작 목표(중앙값 3초)의 두 배
M2_TIMEOUT_S = 2.0    # understand·render 한 번의 제한 시간. 넘기면 되묻기로 폴백한다(await 지점에서만 걸린다)
# 엔진(M4 recommend) 한 번의 제한 시간. STALE_VERSION 재시도로 한 턴에 두 번 부를 수 있어도
# 이해 2초 + 엔진 1초 × 2 + 문장 2초 미만이 되도록 잡았다(전체 6초). 넘기면 조건만 반영한다.
# 동기 함수는 끝날 때까지 끊을 수 없다(await 지점에서만 걸린다).
ENGINE_TIMEOUT_S = 1.0
STAGES = ("queue", "context", "understand", "route", "engine", "render", "commit", "server_total")

# 응답 템플릿 ID. 문장은 M2 render가 만든다.
CLARIFY_UNKNOWN = "clarify.unknown"  # "잘 못 들었어요. 다시 말씀해 주세요."
NEED_TRIP = "need_trip"              # 진행 중 여행이 없는데 start_travel이 아닌 요청
NOT_READY = "not_ready"              # 의도별 처리가 아직 없는 요청(다음 단위에서 채운다)
SORRY_RETRY = "sorry.retry"          # 다시 해도 버전이 맞지 않을 때의 사과
CLARIFY_REPEAT = "clarify.repeat"            # 읽기 요청의 신뢰도 미달: "다시 말씀해 주세요."
CLARIFY_NO_QUESTION = "clarify.no_question"  # 직전 질문이 승인 요청이 아닌데 온 "응"
CONFIRM_COURSE = "ask.confirm_course"        # 승인 재확인: "이 코스로 확정할까요?"(approve_proposal 질문)
CONFIRM_VIOLATION = CONFIRM_COURSE + ".violation"  # 위반이 있는 안의 확정 질문. 조건 하나면 아래의 문장
CONFIRM_WARNED = {key: CONFIRM_COURSE + "." + name
                  for key, name in (("weather", "rain"), ("hours", "hours"), ("return_by", "return"))}
ASK_WHICH = "error.ambiguous_target"         # "어느 변경안인지 알려 주세요."(질문 유지)
ALREADY_DONE = "error.proposal_not_open"     # "그 변경안은 이미 처리됐어요."(질문 지움)
CANNOT_NOW = "error.invalid_state"           # "지금은 그 요청을 할 수 없어요."(질문 지움)
PRESS_CONFIRM = "ask.press_confirm"          # 같은 대상 재확인 반복(본 것 다름·빔): "화면에서 확정을 눌러 주세요."
AFTER_QUESTION = "ask.after_question"        # 같은 대상 재확인 반복(끼어들기): "질문이 끝난 뒤에 말씀해 주세요."
REREAD_LIST = "clarify.reread_list"          # 번호 선택인데 본 목록 버전이 다르거나 빔: 목록을 다시 보게 한다
CLARIFY_DECISION = "clarify.decision"        # 확신도 낮은 거절·보류: 어떻게 할지 확실하지 않다
# 세션 모드(계약 1.4). 모드 검사의 진짜 규칙은 core(_require_travel)에 있고, 여기서는 말만 고른다.
TRAVEL_ONLY = "error.travel_only"            # "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요."(refused)
ACK_START_TRAVEL = "ack.start_travel"        # 여행 모드로(여행이 없으면 새로 시작)
ACK_END_TRIP = "ack.end_trip"
ACK_MODE = {"care": "ack.mode_care", "daily": "ack.mode_daily"}  # 여행 모드 밖으로
ACK = {"approve": "ack.approved", "reject": "ack.rejected", "hold": "ack.held"}
STALE_CLOSED = "error.proposal_stale"         # 답하려던 질문의 변경안이 조건 변경으로 stale: "조건이 바뀌어 그 안은 닫았어요."
# 조건 변경·추천. ".closed"는 앞에 "조건이 바뀌어 그 안은 닫았어요."를 붙인 문장(조건 변경으로 열린 변경안이 stale).
# 추천 응답은 모두 질문 없는 문장이다: "나머지도 들려 드릴까요?"·"조건을 바꿔 볼까요?"의 답을 처리할 곳이
# 아직 없다(나머지 읽어 주기를 구현하면 질문 있는 문장을 더한다). 숫자는 넣지 않는다.
ALREADY_SET = "ack.already_set"              # 바뀌는 것이 없는 변경: "이미 그렇게 되어 있어요."
REC_MANY = "rec.many.noq"                    # 후보 2개 이상: 상위 2개(질문 없음)
REC_MANY_CLOSED = "rec.many.closed"
REC_ONE = "rec.one"                          # 후보 1개
REC_TOP = "rec.top"                          # 둘째 후보는 조건을 다 채우지 못함: 첫째만
REC_DOUBT = {"violated": "rec.violated", "unknown": "rec.unknown"}  # 첫 후보가 위반·확인 필요
REC_NONE = "rec.none"                        # 후보 0개: 안내 문장(질문 없음). 후보 목록은 새로 만들지 않는다
COND_APPLIED = "cond.applied"                # 조건만 반영(후보 목록이 아직 없음)
COND_KEPT_ITINERARY = "cond.kept_itinerary"  # 조건만 반영(확정 일정이 있어 다시 추천하지 않음)
COND_ENGINE_FAILED = "cond.engine_failed"    # 계산 실패: "조건은 반영했어요. 추천은 다시 요청해 주세요."
REC_ENGINE_FAILED = "rec.engine_failed"      # 조건 변경 없는 추천 요청의 계산 실패(아무것도 반영하지 않음)
# 계산 실패 사유별 문장. 템플릿 ID는 위 두 ID 뒤에 ".사유"를 붙인다. 표에 없는 사유는 사유 없는 문장.
ENGINE_FAILURE_REASONS = {
    ErrorCode.PROVIDER_UNAVAILABLE.value: "provider_unavailable",    # 장소·경로·날씨 외부 API 실패
    ErrorCode.PROVIDER_RATE_LIMITED.value: "provider_rate_limited",  # 외부 API 호출 한도
    "timeout": "timeout",                                            # 엔진 제한 시간 초과
}
COURSE_FAILED = "course.failed"              # 번호로 고른 곳의 코스 계산 실패(변경안을 열지 않음)
DEST_SET = "dest.set"                        # 목적지 저장. 자동 추천은 하지 않는다
DEST_NOT_FOUND = "dest.not_found"            # 못 찾음: 함께 말한 조건까지 아무것도 저장하지 않는다
DEST_FAILED = "dest.failed"                  # 목적지 조회 실패
DESTINATION_TEMPLATE_IDS = (DEST_SET, DEST_SET + ".closed", DEST_NOT_FOUND, DEST_FAILED)
CLOSED = ".closed"
CONDITION_TEMPLATE_IDS = (
    ALREADY_SET, REC_ENGINE_FAILED, REC_MANY, REC_MANY_CLOSED, REC_NONE, REC_NONE + CLOSED,
    REC_ONE, REC_ONE + CLOSED, COND_APPLIED, COND_APPLIED + CLOSED,
    *(t + c for t in (REC_TOP, *REC_DOUBT.values()) for c in ("", CLOSED)),
    COND_KEPT_ITINERARY, COND_KEPT_ITINERARY + CLOSED, COND_ENGINE_FAILED, COND_ENGINE_FAILED + CLOSED,
    *(REC_ENGINE_FAILED + "." + r for r in ENGINE_FAILURE_REASONS.values()),
    *(COND_ENGINE_FAILED + "." + r for r in ENGINE_FAILURE_REASONS.values()),
    *(COND_ENGINE_FAILED + "." + r + CLOSED for r in ENGINE_FAILURE_REASONS.values()),
)
TEMPLATE_IDS = (CLARIFY_UNKNOWN, NEED_TRIP, NOT_READY, SORRY_RETRY, CLARIFY_REPEAT, CLARIFY_NO_QUESTION,
                CONFIRM_COURSE, CONFIRM_VIOLATION, *CONFIRM_WARNED.values(), ASK_WHICH, ALREADY_DONE, CANNOT_NOW,
                PRESS_CONFIRM, AFTER_QUESTION, REREAD_LIST, CLARIFY_DECISION, STALE_CLOSED, COURSE_FAILED,
                TRAVEL_ONLY, ACK_START_TRAVEL, ACK_END_TRIP, *ACK_MODE.values(),
                *DESTINATION_TEMPLATE_IDS, *ACK.values(), *CONDITION_TEMPLATE_IDS)  # 파이프라인이 쓰는 모든 템플릿 ID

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
    outcome: str = "spoken"  # spoken | clarified | refused | engine_failed
    spoken_error: Optional[str] = None  # refused일 때 거절 이유(ErrorCode 값). 지표 payload.spoken_error
    compute: Optional[Callable[[TurnContext], Any]] = None   # ④ 잠금 밖 계산(동기·비동기 모두)
    apply: Optional[Callable[[TurnOps, Any], Any]] = None    # ⑥ commit_turn 안에서 (ops, 계산 결과)로 실행
    # ④ 뒤에 계산 결과로 최종 Plan(문장·질문·apply)을 정한다. 문장이 계산 결과에 달린 경로(추천)만 쓴다.
    respond: Optional[Callable[[Any], "Plan"]] = None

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
    # 다만 지금 열린 1개를 보고 하는 "아니"는 닫힌 질문의 답이 아니라 그 안의 거절이다
    seen_no = intent.type == IntentType.REJECT and [p.id for p in ctx.open_proposals] == [ctx.observed.proposal_id]
    if ctx.dropped_question == "proposal_closed" and _answers_question(intent) and not seen_no:
        # 질문의 변경안이 그사이 닫혔다: "모르겠어요"가 아니라 닫힌 까닭에 맞게 말한다(질문은 지운다).
        # 조건 변경으로 닫혔으면(까닭은 turn_context가 버전으로 판정) "조건이 바뀌어 그 안은 닫았어요",
        # 그 밖(다른 변경안 승인으로 stale, 화면에서 결정 등)은 "이미 처리됐어요".
        template_id = STALE_CLOSED if ctx.dropped_reason == "conditions_changed" else ALREADY_DONE
        return Plan(template_id, pending_question=None, outcome="refused",
                    spoken_error=ErrorCode.PROPOSAL_NOT_OPEN.value)
    if intent.type == IntentType.UNKNOWN or intent.needs_clarification:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if ctx.mode != "travel" and not _allowed_outside_travel(intent):
        # 여행 모드 밖: 조건 변경·추천·코스·변경안 결정(승인·거절·보류)·되돌리기는 하지 않는다(core 연산도 같은 규칙).
        return Plan(TRAVEL_ONLY, pending_question=None, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if ctx.trip is None and intent.type not in (IntentType.START_TRAVEL, IntentType.SET_MODE):
        return Plan(NEED_TRIP, pending_question=KEEP, outcome="clarified")
    if intent.type in DECISION_INTENTS:
        return _decision(intent, ctx)
    if intent.confidence < min_confidence(intent.type):
        if intent.type in READ_INTENTS:
            return Plan(CLARIFY_REPEAT, pending_question=KEEP, outcome="clarified")
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.SELECT_CANDIDATE and not _saw_current_list(ctx):
        # 번호는 사용자가 본 목록에 묶는다. 본 목록 버전이 지금과 다르거나 비면 받지 않고 목록을 다시 보게 한다.
        # 목록이 지금 조건 원장으로 계산한 것이 아니어도(조건만 바뀐 뒤) 받지 않는다.
        return Plan(REREAD_LIST, pending_question=KEEP, outcome="clarified")
    if intent.type in (IntentType.SET_CONDITION, IntentType.RECOMMEND):
        return _conditions(intent, ctx)
    if intent.type == IntentType.SELECT_CANDIDATE:
        return _course(intent, ctx)
    if intent.type == IntentType.SET_DESTINATION:
        return _destination(intent, ctx)
    if intent.type == IntentType.START_TRAVEL:
        return _set_mode(ctx, "travel")
    if intent.type == IntentType.SET_MODE:
        try:
            return _set_mode(ctx, SetModeSlots.model_validate(intent.slots).mode)
        except ValueError:  # 모르는 모드 값
            return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.END_TRIP:
        return Plan(ACK_END_TRIP, pending_question=None, apply=lambda ops, _computed: ops.end_trip(summarize_trip))
    return Plan(NOT_READY, pending_question=KEEP)  # 의도별 처리는 다음 단위에서 더한다


OUTSIDE_TRAVEL_OK = (IntentType.SET_MODE, IntentType.START_TRAVEL, IntentType.ANSWER, IntentType.END_TRIP)


def _allowed_outside_travel(intent: Intent) -> bool:
    """여행 모드 밖에서 받는 의도: 모드 변경, 여행 시작, 걸린 질문에 대한 답, 여행 종료, 모드 조회."""
    return intent.type in OUTSIDE_TRAVEL_OK or (
        intent.type == IntentType.ASK_STATUS and intent.slots.get("what") == "mode")


def _set_mode(ctx: TurnContext, mode: str) -> Plan:
    """set_mode와 start_travel은 같은 연산이다(travel로 가는데 여행이 없으면 새로 시작). 같은 모드면 바꾸지 않는다."""
    if mode == ctx.mode and (mode != "travel" or ctx.trip is not None):
        return Plan(ALREADY_SET, pending_question=KEEP)
    template_id = ACK_START_TRAVEL if mode == "travel" else ACK_MODE[mode]
    return Plan(template_id, pending_question=None, apply=lambda ops, _computed: ops.set_mode(mode))


def summarize_trip(trip: Trip) -> TripSummary:
    """여행 종료 요약. 버튼(main.fixed_summary)과 같은 고정 데이터다(3주차 기억·종료 작업 전까지)."""
    return load("trip_summary", TripSummary)


def _answers_question(intent: Intent) -> bool:
    """직전 질문에 대한 짧은 답(응·아니·보류)으로 보이는가. M2가 질문 없음으로 되물은 경우 포함."""
    return intent.type in DECISION_INTENTS or intent.clarify_question_id == CLARIFY_NO_QUESTION


def _saw_current_list(ctx: TurnContext) -> bool:
    current = ctx.basis.list_version if ctx.basis else None
    return (current is not None and ctx.observed.list_version == current
            and ctx.list_condition_version == ctx.basis.condition_version)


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
            return Plan(_confirm_open(ctx, question), pending_question=question, outcome="clarified")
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
        return Plan(_confirm_open(ctx, question), pending_question=question, outcome="clarified")
    # 확신도 낮은 거절·보류: 잘 못 들은 것이 아니라 어떻게 할지 확실하지 않다(상태는 바꾸지 않는다).
    return Plan(CLARIFY_DECISION, pending_question=KEEP, outcome="clarified")


def _confirm_template(violations: Sequence[ConditionCheck]) -> str:
    """확정 질문의 문장. 위반(violated)이 있으면 짧게 함께 말한다. 확인 불가(unknown)는 위반으로 말하지 않는다.
    question_id는 문장과 상관없이 CONFIRM_COURSE다."""
    keys = {c.key for c in violations if c.state == "violated"}
    if not keys:
        return CONFIRM_COURSE
    return CONFIRM_WARNED.get(next(iter(keys)) if len(keys) == 1 else None, CONFIRM_VIOLATION)


def _confirm_open(ctx: TurnContext, question: PendingQuestion) -> str:
    return _confirm_template([c for p in ctx.open_proposals if p.id == question.proposal_id for c in p.violations])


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


ENGINE_TIMEOUT = "timeout"  # Chained.error: 엔진 제한 시간 초과. 그 밖에는 ApiError의 코드 값

# 턴 전체 마감 시각(clock.monotonic). Pipeline.run이 턴마다 정하고, 엔진 제한 시간은 남은 시간을 넘지 않는다.
_TURN_DEADLINE: ContextVar[Optional[float]] = ContextVar("turn_deadline", default=None)


def remaining_s() -> Optional[float]:
    """이 턴에 남은 시간(초). 파이프라인 밖(테스트에서 compute를 바로 부를 때 등)이면 None."""
    deadline = _TURN_DEADLINE.get()
    return None if deadline is None else deadline - clock.monotonic()


# 엔진 뒤에 남겨 둘 시간(문장·반영). 엔진 제한 시간이 턴 전체 제한과 같은 순간에 끝나 턴이 응답 없이 failed가
# 되지 않게 한다. 남은 시간에서 이것을 뺀 값이 ENGINE_MIN_S보다 작으면 엔진을 부르지 않고 바로 시간 초과로 본다.
# (문장 만들기가 템플릿처럼 빠르다는 전제. LLM으로 문장을 만들면 여유를 다시 정한다.)
ENGINE_RESERVE_S = 0.5
ENGINE_MIN_S = 0.1


def engine_limit(timeout_s: Optional[float] = None) -> float:
    """엔진 한 번의 제한 시간: ENGINE_TIMEOUT_S(또는 timeout_s)와 (턴에 남은 시간 − ENGINE_RESERVE_S) 중 작은 값."""
    base = ENGINE_TIMEOUT_S if timeout_s is None else timeout_s
    left = remaining_s()
    return base if left is None else min(base, left - ENGINE_RESERVE_S)


@dataclass(frozen=True)
class Chained:
    """계산 1단계의 결과. 계산이 실패하면 결과 칸은 None이고 error에 사유(ErrorCode 값 또는 timeout)를 둔다."""

    candidates: Optional[Tuple[Candidate, ...]] = None
    error: Optional[str] = None
    course: Optional[Itinerary] = None  # 번호 선택의 M5 plan 결과
    destinations: Optional[Tuple[dict, ...]] = None  # M5 resolve_destination 결과


def recommend_compute(ledger: ConditionLedger, recommend: Callable[[ConditionLedger], Any],
                      timeout_s: Optional[float] = None) -> Callable[[TurnContext], Any]:
    """Plan.compute용. recommend에는 원장의 복사본을 넘겨 계산이 원장을 바꿀 수 없게 한다.

    - 동기 recommend는 엔진 전용 스레드 풀에서 돈다(core.call_engine). 그동안 다른 요청의 취소·접수가 막히지 않는다.
    - 제한 시간(engine_limit) 초과와 ApiError(코드 보존)는 실패 결과(Chained.error)로 돌려준다.
      부르는 쪽은 조건만 반영한다. 제한 시간이 ENGINE_MIN_S보다 작으면 부르지 않고 시간 초과로 본다.
    - 그 밖의 예외(TypeError 등)는 코드 잘못이라 삼키지 않고 그대로 올린다(턴은 failed).
    - 작업 취소(CancelledError)도 그대로 올린다.
    """
    return _engine_compute(recommend, (ledger,), lambda found: Chained(candidates=tuple(found)), timeout_s)


def course_compute(stops: Sequence[str], ledger: ConditionLedger) -> Callable[[TurnContext], Any]:
    """Plan.compute용. 고른 곳(stops)으로 M5 plan 1번. 규칙은 recommend_compute와 같다."""
    return _engine_compute(m5_plan, (list(stops), ledger), lambda course: Chained(course=course), None)


def _engine_compute(call: Callable[..., Any], args: Tuple[Any, ...], wrap: Callable[[Any], Chained],
                    timeout_s: Optional[float]) -> Callable[[TurnContext], Any]:
    async def compute(_ctx: TurnContext) -> Chained:
        limit = engine_limit(timeout_s)
        if limit < ENGINE_MIN_S:  # 문장·반영할 시간을 남기면 엔진에 줄 시간이 없다: 부르지 않는다
            log.warning("턴에 남은 시간이 모자라 엔진을 부르지 않았습니다(제한 %.2f초)", limit)
            return Chained(error=ENGINE_TIMEOUT)
        try:
            result = await call_engine(call, *args, timeout_s=limit)
        except asyncio.TimeoutError:
            log.warning("엔진 계산 시간 초과(%.1f초)", limit)
            return Chained(error=ENGINE_TIMEOUT)
        except ApiError as error:
            log.warning("엔진 계산 실패: %s %s", error.code.value, error.message)
            return Chained(error=error.code.value)
        return wrap(result)

    return compute


def chain_compute(projection: Projection, recommend: Callable[[ConditionLedger], Any],
                  timeout_s: Optional[float] = None) -> Callable[[TurnContext], Any]:
    """Plan.compute용. projection 원장으로 계산 1단계(recommend)를 한다(recommend_compute 규칙)."""
    return recommend_compute(projection.ledger, recommend, timeout_s)


def chain_apply(projection: Projection) -> Callable[[TurnOps, Any], Any]:
    """Plan.apply용. 조건을 저장하고, 계산한 후보가 1개 이상이면 같은 원장 버전으로 후보 목록을 저장한다.
    계산이 실패했거나 후보가 0개면 조건만 반영한다(후보 목록을 새로 만들지 않는다)."""

    def apply(ops: TurnOps, chained: Any) -> Any:
        ledger = ops.patch_conditions(projection)
        if isinstance(chained, Chained) and chained.candidates:
            ops.set_candidates(chained.candidates, projection.ledger.version)
        return ledger

    return apply


def candidates_apply(condition_version: int) -> Callable[[TurnOps, Any], Any]:
    """Plan.apply용. 조건 변경 없는 추천: 후보가 1개 이상이면 후보 목록만 저장한다."""

    def apply(ops: TurnOps, chained: Any) -> Any:
        if isinstance(chained, Chained) and chained.candidates:
            return ops.set_candidates(chained.candidates, condition_version)
        return None

    return apply


def conditions_only_apply(projection: Projection) -> Callable[[TurnOps, Any], Any]:
    """Plan.apply용. 계산 없이(또는 계산 결과를 버리고) 조건만 반영한다."""
    return lambda ops, _computed: ops.patch_conditions(projection)


def m4_recommend(ledger: ConditionLedger) -> Any:
    """M4 recommend 호출 자리. 부를 때 모듈을 가져온다(STUB_MODE를 그때 읽는다).
    찜(saved)·기억(prefs)은 저장소가 생기면 넘긴다."""
    return stubs.load("m4").recommend(ledger, [], [])


def m5_plan(stops: List[str], ledger: ConditionLedger) -> Any:
    """M5 plan 호출 자리(STUB_MODE를 그때 읽는다)."""
    return stubs.load("m5").plan(stops, ledger)


def m5_resolve(trip_id: str, query: str) -> Any:
    """M5 resolve_destination 호출 자리(STUB_MODE를 그때 읽는다)."""
    return stubs.load("m5").resolve_destination(trip_id, query, None)


# --- 목적지 저장 ---------------------------------------------------------------


def _destination(intent: Intent, ctx: TurnContext) -> Plan:
    """말한 목적지와 함께 말한 조건을 한 번에 저장한다(REST 목적지 확정과 같은 core 연산)."""
    place, area = intent.slots.get("place"), intent.slots.get("area") or "both"
    parsed = condition_patch(intent.slots.get("conditions"))
    if not isinstance(place, str) or not place.strip() or area not in ("both", "on_route", "near_destination") \
            or parsed is None:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    compute = _engine_compute(m5_resolve, (ctx.basis.trip_id, place),
                              lambda found: Chained(destinations=tuple(found)), None)
    return Plan(NOT_READY, compute=compute,
                respond=lambda chained: _destination_reply(chained, ctx, place, area, *parsed))


def _destination_reply(chained: Chained, ctx: TurnContext, place: str, area: str,
                       sets: List[TripConditionInput], removes: List[str]) -> Plan:
    if chained.error is not None:
        return Plan(DEST_FAILED, pending_question=KEEP, outcome="engine_failed")
    found = pick_destination(chained.destinations or (), place)
    if found is None:
        return Plan(DEST_NOT_FOUND, pending_question=KEEP, outcome="clarified")
    destination = found.model_copy(update={"area": area})
    stored = TripConditionInput(key="destination", value=destination.model_dump(mode="json", exclude_none=True),
                                scope="trip", source="utterance")
    if effective_change(ctx.basis.ledger, [*sets, stored], removes) == ([], []):
        return Plan(ALREADY_SET)
    return Plan(_closed(DEST_SET, bool(ctx.open_proposals)), values={"name": destination.name},
                apply=lambda ops, _computed: ops.set_destination(destination, sets, removes))


# --- 번호 선택 → 코스 초안 ------------------------------------------------------


def _course(intent: Intent, ctx: TurnContext) -> Plan:
    """말한 번호(1부터)를 지금 목록의 장소로 바꿔 코스 초안을 만든다. 초안일 뿐이고 확정은 승인 관문이 한다.
    본 목록 검사는 route가 끝냈다."""
    ranked = sorted(ctx.candidates, key=lambda c: c.rank)
    ranks = intent.slots.get("ranks")
    if not isinstance(ranks, list) or not ranks or not all(type(r) is int and 1 <= r <= len(ranked) for r in ranks):
        return Plan(REREAD_LIST, pending_question=KEEP, outcome="clarified")
    picked = [ranked[r - 1] for r in dict.fromkeys(ranks)]  # 말한 순서, 같은 번호는 한 번
    candidate_ids = [c.id for c in picked]
    return Plan(NOT_READY, compute=course_compute([c.place_id for c in picked], ctx.basis.ledger),
                respond=lambda chained: _course_reply(chained, candidate_ids))


def _course_reply(chained: Chained, candidate_ids: List[str]) -> Plan:
    if chained.error is not None:
        # 직전 질문을 지운다: 새 코스를 말한 뒤의 "응"이 앞서 물은 다른 안의 승인이 되지 않게 한다.
        return Plan(COURSE_FAILED, pending_question=None, outcome="engine_failed")
    proposal_id = new_proposal_id()  # 질문이 가리킬 ID를 반영 전에 정한다
    question = PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=proposal_id)
    return Plan(_confirm_template(chained.course.checks), pending_question=question,
                apply=lambda ops, _computed: ops.open_itinerary(candidate_ids, chained.course, proposal_id))


# --- 조건 변경 경로(set_condition·recommend) --------------------------------------------


def convert_value(key: str, value: Any) -> Any:
    """말한 값의 변환 자리. 지금은 말한 표현 그대로 저장한다(구간·시각 변환은 M4·M5 규칙이 정해지면)."""
    return value


def condition_patch(items: Any) -> Optional[Tuple[List[TripConditionInput], List[str]]]:
    """의도의 conditions 슬롯 → (sets, removes). 모양이 틀리면 None.

    항목: {key, value?, unlimited?, remove?, scope?, replaces?}
    - 같은 키가 두 번 오면 마지막 항목만 남긴다(임시 규칙, 개발 C 확인 전).
    - remove=true면 그 키를 지운다. unlimited=true면 stated_unlimited=true로 둔다.
    - replaces는 정정에서 버린 값(예: "전시 말고 공원"의 "전시")이라 무시한다. 같은 키의 새 값이 덮어쓴다.
    - source는 utterance, scope 기본값은 trip.
    """
    if items is None:
        return [], []
    if not isinstance(items, list):
        return None
    latest: Dict[str, Dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not item["key"]:
            return None
        latest.pop(item["key"], None)  # 마지막 항목을 순서의 끝에 둔다
        latest[item["key"]] = item
    sets: List[TripConditionInput] = []
    removes: List[str] = []
    try:
        for key, item in latest.items():
            if item.get("remove"):
                removes.append(key)
                continue
            sets.append(TripConditionInput(
                key=key, value=convert_value(key, item.get("value")), scope=item.get("scope") or "trip",
                source="utterance", stated_unlimited=True if item.get("unlimited") else None,
                margin_min=item.get("margin_min"),
            ))
    except Exception:  # pydantic 검증 실패(잘못된 scope 등)
        return None
    return sets, removes


def _conditions(intent: Intent, ctx: TurnContext) -> Plan:
    """조건 변경과 추천. 임시 정책: 조건 변경은 후보 목록이 있고 확정 일정이 없을 때만 다시 추천하고,
    그 밖에는 조건만 반영한다. 추천 요청(recommend)은 늘 추천한다."""
    parsed = condition_patch(intent.slots.get("conditions"))
    if parsed is None:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    sets, removes = effective_change(ctx.basis.ledger, *parsed)
    changed = bool(sets or removes)
    if intent.type == IntentType.SET_CONDITION and not changed:
        return Plan(ALREADY_SET)  # 버전·변경안·후보 모두 그대로
    if changed and intent.confidence < MIN_CONFIDENCE_CHANGE:
        # 조건이 실린 추천 요청은 읽기 기준(0.5)이 아니라 상태 변경 기준(0.7)을 넘어야 조건을 바꾼다.
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    projection = ctx.basis.project(sets, removes, now=ctx.now) if changed else None
    closed = changed and bool(ctx.open_proposals)  # 이 변경으로 열린 변경안이 stale이 된다
    recompute = intent.type == IntentType.RECOMMEND or (bool(ctx.candidates) and ctx.itinerary_version == 0)
    if not recompute:
        template_id = COND_KEPT_ITINERARY if ctx.itinerary_version else COND_APPLIED
        return Plan(_closed(template_id, closed), apply=conditions_only_apply(projection))
    if projection is not None:
        compute, apply = chain_compute(projection, m4_recommend), chain_apply(projection)
    else:
        compute = recommend_compute(ctx.basis.ledger, m4_recommend)
        apply = candidates_apply(ctx.basis.condition_version)
    return Plan(NOT_READY, compute=compute, apply=apply,
                respond=lambda chained: _recommend_reply(chained, changed, closed, apply))


def _closed(template_id: str, closed: bool) -> str:
    return template_id + CLOSED if closed else template_id


def _engine_failed_template(error: str, changed: bool, closed: bool) -> str:
    reason = ENGINE_FAILURE_REASONS.get(error)
    base = COND_ENGINE_FAILED if changed else REC_ENGINE_FAILED
    template_id = base + "." + reason if reason else base
    return _closed(template_id, closed) if changed else template_id


def _spoken_name(candidate: Candidate) -> str:
    """문장에 넣을 장소 이름. 이름이 없으면 place_id."""
    return candidate.place.name if candidate.place and candidate.place.name else candidate.place_id


def _standing(candidate: Candidate) -> str:
    """후보의 판정 요약: 위반이 하나라도 있으면 violated, 그다음 unknown, 아니면 met."""
    states = {c.state for c in candidate.checks}
    return next((s for s in ("violated", "unknown") if s in states), "met")


def _recommend_reply(chained: Chained, changed: bool, closed: bool,
                     apply: Callable[[TurnOps, Any], Any]) -> Plan:
    """계산 결과로 문장을 정한다. 숫자는 넣지 않는다(후보의 거리·시간은 M4 결과 필드가 생기면 그 값만)."""
    if chained.error is not None:
        # 직전 질문은 유지한다(되묻기·사과와 같다). 다만 이 변경으로 열린 변경안을 닫았으면 그 승인 질문은 지운다.
        return Plan(_engine_failed_template(chained.error, changed, closed), apply=apply if changed else None,
                    pending_question=None if closed else KEEP, outcome="engine_failed")
    ranked = sorted(chained.candidates or (), key=lambda c: c.rank)
    if not ranked:
        return Plan(_closed(REC_NONE, closed), apply=apply)
    first = {"first": _spoken_name(ranked[0])}
    doubt = REC_DOUBT.get(_standing(ranked[0]))
    if doubt or len(ranked) == 1:
        return Plan(_closed(doubt or REC_ONE, closed), values=first, apply=apply)
    if _standing(ranked[1]) != "met":
        return Plan(_closed(REC_TOP, closed), values=first, apply=apply)
    return Plan(REC_MANY_CLOSED if closed else REC_MANY,
                values={**first, "second": _spoken_name(ranked[1])}, apply=apply)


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
    # spoken | clarified | refused | engine_failed | fallback | apologized | cancelled | failed
    outcome: Optional[str] = None
    result: Optional[str] = None   # ok | fail | timeout | unknown(취소)
    fallback_reason: Optional[str] = None  # M2 폴백 이유. 폴백하지 않았으면 None
    llm_timeout: bool = False
    spoken_error: Optional[str] = None  # 말로 바꾼 반영 오류 코드
    engine_error: Optional[str] = None  # 엔진 계산 실패 사유(ErrorCode 값 또는 timeout)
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
        deadline = _TURN_DEADLINE.set(run.started + self.timeout_s)  # 엔진 제한 시간이 남은 시간을 넘지 않게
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
            try:
                self._record(run)
            finally:
                _TURN_DEADLINE.reset(deadline)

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
                if plan.respond is not None:  # 문장·질문·apply를 계산 결과로 정한다
                    plan = plan.respond(computed)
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
                if error.code == ErrorCode.PROPOSAL_NOT_OPEN and attempt == 0:
                    # 처리하는 도중 변경안이 닫혔다(조건 변경·화면 결정 등): STALE_VERSION처럼 새 문맥으로 1번 다시 한다.
                    # route의 첫 갈래가 닫힌 까닭에 맞는 문장을 고른다. 두 번째에도 나면 아래 SPOKEN_ERRORS가 말한다.
                    run.retried = True
                    ctx = self._context(run)
                    continue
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
            if isinstance(computed, Chained) and computed.error is not None:
                run.engine_error = computed.error
                run.outcome = "engine_failed"  # 말은 했지만 추천은 실패: 성공(spoken)으로 세지 않는다
            run.result = "fail" if run.outcome == "engine_failed" else "ok"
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
            # 진행 중 여행이 없는 턴의 반영은 세션 연산(여행 시작·모드 변경)뿐이다(route가 그렇게만 만든다).
            self.core.commit_turn(run.turn_id, ctx.basis if ctx else None, reply, apply,
                                  session_level=ctx is not None and ctx.basis is None)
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
                "engine_error": run.engine_error,
            },
        ))
