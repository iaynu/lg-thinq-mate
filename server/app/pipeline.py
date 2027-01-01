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
import importlib
import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import stubs
from nlu import place_names
from nlu.llm_schema import RULE_ONLY
from nlu.llm_types import M2_LIMIT_S, LlmIntent, Understood, cap_llm_confidence, llm_metrics, to_intent
from app import clock
from app.approval import SITUATION_TRIGGERS, DECISION_INTENTS, resolve_decision_target, seen_situation, seen_situation_no
from app.core import (  # noqa: F401 (effective_change: 테스트가 여기서 가져온다)
    Core, Projection, TurnContext, TurnOps, _call, advise_outside, call_engine, call_llm, effective_change, env_seconds,
    new_proposal_id, new_trip_id, pick_destination, pick_limit, shape_candidates,
)
from app.core import (
    ACK_TRIP_KEPT, ASK_MODE_SWITCH, ASK_QUESTION, KEEP_QUESTION, NO_QUESTION, RESUME_TRAVEL, QuestionGone,
    END_CONFIRM_PREFIX, LEAVE_PREFIX, leave_travel_step, mode_switch_question, resume_template,
    DIRECT_PREFIX, RATING_PREFIX, later_plan,
)
from app.course_speech import clock_label, spoken_place_name
from nlu.understand import goes_as_is, goes_with_this_course
from app.drive import DRIVE_TEMPLATE_IDS, plan as drive_plan
from app import likely, rest
from app.rest import REST_TEMPLATE_IDS
from nlu.spec_phrases import says_this_way
from app.screen import SCREEN_TEMPLATE_IDS, plan as screen_plan
from app.errors import ApiError
from app.times import (AFTER_ASKED, ORDER, TimeIssue, already_passed, ledger_order_violation, meridiem_of, readback,
                       resolve_items, with_yo)
from app.times import label as time_label
from app.fixtures import load
from schemas import (
    TIME_CONDITION_KEYS, AnswerSlots, Candidate, ChangeProposal, ConditionCheck, ConditionLedger, ErrorCode, Intent,
    IntentType, Itinerary, MetricEvent, PendingQuestion, QuestionChoice, SetModeSlots,
    Trip,
    SLOT_MODELS, TripConditionInput, TripSummary, TurnReply, validate_slots,
)

log = logging.getLogger(__name__)

TURN_TIMEOUT_S = 6.0  # 초기값. 발화 끝 → 응답 시작 목표(중앙값 3초)의 두 배
# understand·render 한 번의 제한 시간. 넘기면 되묻기로 폴백한다. 환경 변수 M2_TIMEOUT_S로 바꾼다(범위 0.5~4초, 기본 2초).
# 4초 상한: 턴 6초에서 이해 뒤 엔진(engine_limit, 여유 0.5초)이 돌 시간을 남긴다. LLM 제한(nlu.llm)은 이 값에 맞춰 줄어든다.
M2_TIMEOUT_S = env_seconds("M2_TIMEOUT_S", 2.0, 0.5, 4.0)
# M2 호출 뒤에 남겨 둘 시간(템플릿 문장·반영). M2 제한 시간은 M2_TIMEOUT_S와 (턴에 남은 시간 − M2_RESERVE_S) 중 작은
# 값이다. 그 값이 M2_MIN_S보다 작으면 따로 끊지 않고 턴 제한 시간이 끊는다(되묻기로 끝낼 시간이 없다).
# 동기 M2는 LLM 전용 스레드 풀(core.call_llm)에서 돌아 이벤트 루프를 멈추지 않고, 제한 시간에 끊긴다.
M2_RESERVE_S = 0.2
M2_MIN_S = 0.1
# 엔진(M4 recommend) 한 번의 제한 시간(1.5.1: 2초, 환경 변수 ENGINE_TIMEOUT_S로 바꾼다. 개발 C C-3).
# 턴 전체는 TURN_TIMEOUT_S(6초)이고, 엔진 한 번은 engine_limit()가 min(ENGINE_TIMEOUT_S, 턴에 남은 시간 −
# ENGINE_RESERVE_S)로 끊는다. 그래서 이해(최대 2초) 뒤 엔진 2초, STALE_VERSION 재시도로 두 번째 엔진을 불러도 남은
# 시간 안에서만 돈다(두 번째는 보통 2초보다 짧게 끊긴다). 문장(템플릿)과 반영은 그 여유(0.5초) 안에 끝난다.
# 넘기면 조건만 반영한다. 동기 함수는 끝날 때까지 끊을 수 없다(await 지점에서만 걸린다).
ENGINE_TIMEOUT_S = env_seconds("ENGINE_TIMEOUT_S", 2.0, 0.5, 5.5)  # 범위 0.5~5.5초(턴 6초 − 여유 0.5초)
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
NAME_NOT_IN_LIST = "clarify.name_not_in_list"  # 이름 선택인데 지금 목록에서 찾지 못한 이름이 있다: 아무 곳도 고르지 않는다
NAME_AMBIGUOUS = "clarify.name_ambiguous"      # 한 이름이 목록의 두 곳 이상에 맞는다: 번호로 되묻는다
CLARIFY_DECISION = "clarify.decision"        # 확신도 낮은 거절·보류: 어떻게 할지 확실하지 않다
# 세션 모드(계약 1.4). 모드 검사의 진짜 규칙은 core(_require_travel)에 있고, 여기서는 말만 고른다.
TRAVEL_ONLY = "error.travel_only"            # "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요."(refused)
ACK_START_TRAVEL = "ack.start_travel"        # 여행 모드로(여행이 없으면 새로 시작)
ACK_END_TRIP = "ack.end_trip"
ACK_MODE = {"care": "ack.mode_care", "daily": "ack.mode_daily",  # 여행 모드 밖으로
            "content": "ack.mode_content", "thinq": "ack.mode_thinq"}  # 1.5(전환만, 문장은 서버 ⑤에서 다듬는다)
ACK = {"approve": "ack.approved", "reject": "ack.rejected", "hold": "ack.held"}
ACK_APPROVED_COURSE = "ack.approved.course"  # 첫 코스 초안을 말로 승인: "코스를 확정했어요. 첫 목적지인 {first:으로} 안내할게요."
# 모드 확인 질문(mode_switch)·종료 안전장치(서버 ②-B). 안내 문장에 종료 문구("여행 끝내줘")를 넣지 않는다.
# ASK_MODE_SWITCH("진행 중인 여행은 그대로 둘까요?")·ACK_TRIP_KEPT("여행은 그대로 둘게요.")·RESUME_TRAVEL은 core에 있다
# (버튼 경로의 announce와 같은 문장).
LEAVE_ASK = {m: t + ".ask" for m, t in ACK_MODE.items()}    # "일상 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?"
LEAVE_KEPT = {m: t + ".kept" for m, t in ACK_MODE.items()}  # "일상 모드로 바꿀게요. 여행은 그대로 둘게요."
RESUME_IDS = (RESUME_TRAVEL, RESUME_TRAVEL + ".pending", RESUME_TRAVEL + ".pendings")
ASK_END_AGAIN = "ask.end_again"              # 끼어들기로 한 종료의 재확인(mode_switch 질문을 다시 묻는다)
CLARIFY_UNSUPPORTED = "clarify.unsupported_answer"  # 그 질문의 보기가 아닌 답
QUESTION_GONE = "clarify.question_gone"      # 답하려던 질문이 지나갔다(만료·교체·낡은 보기 버튼)
STALE_CLOSED = "error.proposal_stale"         # 답하려던 질문의 변경안이 조건 변경으로 stale: "조건이 바뀌어 그 안은 닫았어요."
# 조건 변경·추천. ".closed"는 앞에 "조건이 바뀌어 그 안은 닫았어요."를 붙인 문장(조건 변경으로 열린 변경안이 stale).
# 추천 응답은 모두 질문 없는 문장이다: "나머지도 들려 드릴까요?"·"조건을 바꿔 볼까요?"의 답을 처리할 곳이
# 아직 없다(나머지 읽어 주기를 구현하면 질문 있는 문장을 더한다). 숫자는 넣지 않는다.
ALREADY_SET = "ack.already_set"              # 바뀌는 것이 없는 변경: "이미 그렇게 되어 있어요."
# 같은 귀가 시각을 다시 말했는데 지금 코스(걸린 초안·열린 변경안·확정 일정)의 귀가 예정이 그 시각을 넘는다.
# "이미 그렇게 되어 있어요"는 틀린 말이라 원장 값과 코스 귀가 시각(M5 값)을 함께 말한다. 아무것도 바꾸지 않는다.
ALREADY_SET_LATE = "ack.already_set.late"
REC_MANY = "rec.many.noq"                    # 후보 2개 이상: 상위 2개(질문 없음)
REC_MANY_CLOSED = "rec.many.closed"
REC_ONE = "rec.one"                          # 후보 1개
REC_TOP = "rec.top"                          # 둘째 후보는 조건을 다 채우지 못함: 첫째만
REC_DOUBT = {"violated": "rec.violated", "unknown": "rec.unknown"}  # 첫 후보가 위반·확인 필요
REC_NONE = "rec.none"                        # 후보 0개: 안내 문장(질문 없음). 후보 목록은 새로 만들지 않는다
REC_THEME = "rec.theme"                      # 준비 질문의 마지막 답 뒤 둘러보기 추천: 맨 앞 주제 제목만(확정 시연 대본 04)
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
COURSE_TOO_MANY = "course.too_many"          # 고른 곳이 코스에 담을 수 있는 수(core.pick_limit)보다 많다(1.5.3)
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
# 시각 조건(LLM PR 3b). 시각은 app.times가 정하고, 문장의 시각은 그 값으로 만든 말만 쓴다(규칙 4).
ASK_TIME_CHOICE = "ask.time_choice"          # "{first}, {second}?"(값에 말끝까지: "오후 3시요", "자정이요". 보기 2개)
CLARIFY_TIME_CHOICE = "clarify.time_choice"  # 질문을 실을 수 없을 때: "오전인지 오후인지 붙여서 다시 말씀해 주세요."
CLARIFY_TIME_NOON = "clarify.time_choice.noon"  # 12시의 질문을 실을 수 없을 때: "낮인지 밤인지 붙여서 다시 말씀해 주세요."
COND_TIME_ORDER = "cond.time_order"          # 귀가를 바꿔 귀가 ≤ 도착: "도착 시각보다 이른 귀가 시각이에요."(저장하지 않음)
COND_TIME_ORDER_ARRIVE = "cond.time_order.arrive"  # 도착을 바꿔 귀가 ≤ 도착: "귀가 시각보다 늦은 도착 시각이에요."
TIME_APPLIED = ".applied"                    # 다른 조건은 반영하고 애매한 시각만 묻는다: 앞에 "조건을 반영했어요."
TIME_ASK_BASES = (ASK_TIME_CHOICE + TIME_APPLIED, CLARIFY_TIME_CHOICE + TIME_APPLIED, CLARIFY_TIME_NOON + TIME_APPLIED,
                  CLARIFY_TIME_CHOICE + TIME_APPLIED + CLOSED, CLARIFY_TIME_NOON + TIME_APPLIED + CLOSED)
# 되읽기: 조건을 바꾼 문장 앞에 "{readback}로 할게요."(예: "도착은 오후 3시까지"). 시각만 바꿨으면(".time")
# "조건을 반영했어요."·"조건은 반영했어요."를 되읽기로 갈음하고, 다른 조건도 바꿨으면(".time_all") 그대로 둔다.
# ".past"는 되읽기 뒤에 "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요."를 붙인다(저장은 한다).
TIME_READBACK = ".time"
TIME_READBACK_ALL = ".time_all"
TIME_PAST = ".past"
TIME_READBACK_BASES = tuple(t for t in (*CONDITION_TEMPLATE_IDS, DEST_SET, DEST_SET + CLOSED)
                            if t != ALREADY_SET and not t.startswith(REC_ENGINE_FAILED)) + TIME_ASK_BASES
TIME_TEMPLATE_IDS = (ASK_TIME_CHOICE, CLARIFY_TIME_CHOICE, CLARIFY_TIME_NOON, COND_TIME_ORDER, COND_TIME_ORDER_ARRIVE,
                     *TIME_ASK_BASES,
                     *(t + kind + past for t in TIME_READBACK_BASES
                       for kind in (TIME_READBACK, TIME_READBACK_ALL) for past in ("", TIME_PAST)))
TEMPLATE_IDS = ("rest.service_area_unavailable", CLARIFY_UNKNOWN, NEED_TRIP, NOT_READY, SORRY_RETRY, CLARIFY_REPEAT, CLARIFY_NO_QUESTION,
                CONFIRM_COURSE, CONFIRM_VIOLATION, *CONFIRM_WARNED.values(), ASK_WHICH, ALREADY_DONE, CANNOT_NOW,
                PRESS_CONFIRM, AFTER_QUESTION, REREAD_LIST, NAME_NOT_IN_LIST, NAME_AMBIGUOUS, CLARIFY_DECISION, STALE_CLOSED,
                COURSE_FAILED, COURSE_TOO_MANY,
                TRAVEL_ONLY, ACK_START_TRAVEL, ACK_END_TRIP, *ACK_MODE.values(),
                *DESTINATION_TEMPLATE_IDS, *ACK.values(), ACK_APPROVED_COURSE, REC_THEME, *CONDITION_TEMPLATE_IDS,
                ALREADY_SET_LATE,
                ASK_MODE_SWITCH, ACK_TRIP_KEPT,
                *RESUME_IDS, *LEAVE_ASK.values(), *LEAVE_KEPT.values(), ASK_END_AGAIN, CLARIFY_UNSUPPORTED,
                QUESTION_GONE, *TIME_TEMPLATE_IDS, *DRIVE_TEMPLATE_IDS, *SCREEN_TEMPLATE_IDS, *REST_TEMPLATE_IDS,
                *likely.TEMPLATE_IDS,
                *importlib.import_module("app.prep").TEMPLATE_IDS)  # 파이프라인이 쓰는 모든 템플릿 ID

# 규칙이 아닌 출처(LLM·폴백)의 의도가 고를 수 있는 되묻기 문장. 이 밖의 ID(ack.end_trip 등)는 clarify.unknown으로 바꾼다
# (되묻기 자리에 "여행을 마칠게요" 같은 문장이 나가지 않게).
ALLOWED_CLARIFY_IDS = frozenset(t for t in TEMPLATE_IDS if t.startswith("clarify."))

# 신뢰도 기준. 미달이면 되묻고 상태를 바꾸지 않는다. 규칙(source=rule)은 M2가 confidence 1.0으로 낸다.
MIN_CONFIDENCE_APPROVE = 0.9  # 승인
MIN_CONFIDENCE_CHANGE = 0.7   # 그 밖의 상태 변경(보류, 조건, 번호 선택, 되돌리기, 종료 등)
# 거절. LLM clear(0.8)의 거절이 확인 없이 변경안을 닫지 않게 한다(주인 결정 2026-12-20, 말 이해 ③).
# 규칙의 닫힌 말("아니", 1.0)은 지나가고, 미달이면 한 번 되묻는다(CLARIFY_DECISION, 질문은 그대로).
MIN_CONFIDENCE_REJECT = 0.9
MIN_CONFIDENCE_READ = 0.5     # 읽기(추천 요청, 자세히, 비슷한 곳, 쉬기, 상태 묻기)
MIN_CONFIDENCE_END = 0.9      # 여행 종료(말로 하는 end_trip, mode_switch의 end). 되돌릴 수 없어 승인과 같은 기준
# 말로 하는 end_trip을 종료 재확인 질문으로 받는 가장 낮은 확신도. 이보다 낮으면(LLM unsure 0.3) "잘 못 알아들었어요",
# 이상이고 MIN_CONFIDENCE_END 미만이면(LLM likely 0.6·clear 0.8) 종료 재확인 질문을 건다.
MIN_CONFIDENCE_END_ASK = 0.5
# 출발(depart). 주행을 시작하고 방문 표시를 남겨 되돌리기 어렵다: 승인·종료와 같은 기준. 규칙의 닫힌 말("출발해" 등, 1.0)과
# 버튼은 지나가고, LLM의 depart(clear 0.8 이하)는 실행하지 않고 되묻는다(주인 결정 2026-12-16, 출발 확인 질문은 시연 뒤).
MIN_CONFIDENCE_DEPART = 0.9
# ask_status(조건·찜·코스를 묻는 말)는 아무것도 바꾸지 않으므로 읽기 기준을 쓴다(2026-12-22, LLM likely도 받는다)
READ_INTENTS = (IntentType.RECOMMEND, IntentType.MORE_DETAILS, IntentType.FIND_SIMILAR, IntentType.REQUEST_REST,
                IntentType.ASK_STATUS)

# 반영(commit_turn) 중 오류를 말로 바꾸는 표. 아무것도 반영하지 않고 한 번 말한다. (템플릿, 직전 질문 유지)
SPOKEN_ERRORS = {
    ErrorCode.AMBIGUOUS_TARGET: (ASK_WHICH, True),
    ErrorCode.PROPOSAL_NOT_OPEN: (ALREADY_DONE, False),
    ErrorCode.INVALID_STATE: (CANNOT_NOW, False),
}

KEEP = "keep"  # Plan.pending_question: 직전 질문을 그대로 싣는다
PREP_CHOICE_KEYS = ("mood", "companions")  # 보기로 답하는 준비 질문의 조건 키(app/prep.py)


def min_confidence(intent_type: IntentType) -> float:
    if intent_type == IntentType.APPROVE:
        return MIN_CONFIDENCE_APPROVE
    if intent_type == IntentType.DEPART:
        return MIN_CONFIDENCE_DEPART
    if intent_type == IntentType.REJECT:
        return MIN_CONFIDENCE_REJECT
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
    ui_action: Optional[Any] = None  # ⑥ 화면이 실행할 화면 동작(UiActionSlots). 응답 TurnReply.ui_action으로 간다
    # 이 턴의 반영이 닫는 변경안 ID(거절과 함께 새 질문을 묻는 경로: 명세 카페 거절 뒤 "바로 돌아갈까요?").
    # question_blocked는 이 변경안을 열린 것으로 세지 않는다. 반영이 실패하면 응답 전체가 바뀌므로 어긋나지 않는다.
    closes: Optional[str] = None

    def __post_init__(self) -> None:
        asks = self.pending_question
        if (isinstance(asks, PendingQuestion) and asks.kind != "approve_proposal"
                and self.template_without_question is None):
            raise ValueError("승인이 아닌 질문을 묻는 Plan에는 template_without_question이 필요합니다: "
                             + self.template_id)


def question_for(planned: Any, ctx: TurnContext, closes: Optional[str] = None) -> Optional[PendingQuestion]:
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
    if question_blocked(planned, ctx, closes):
        return None
    return planned


def question_blocked(planned: Any, ctx: TurnContext, closes: Optional[str] = None) -> bool:
    """새 질문을 실을 수 없는가(열린 변경안이 있는데 승인 질문이 아닌 질문).
    mode_switch는 예외다: "응"이 keep(아무것도 바꾸지 않음)이고, 여행 모드 밖에서는 승인이 막혀 있어(게이트)
    변경안 승인과 엇갈릴 일이 없다. 여행 모드를 나갈 때 열린 변경안이 있어도 묻는다.
    rating(회고)도 예외다: 여행 종료가 열린 변경안을 모두 닫으므로(cancelled) 반영 뒤에는 엇갈릴 안이 없다.
    closes(Plan.closes)는 이 턴의 반영이 닫는 변경안이라 세지 않는다."""
    return (isinstance(planned, PendingQuestion) and planned.kind not in ("approve_proposal", "mode_switch", "rating")
            and any(p.id != closes for p in ctx.open_proposals))


def route(intent: Intent, ctx: TurnContext) -> Plan:
    """순수 함수. 상태를 읽거나 바꾸지 않는다(바꾸는 일은 Plan.apply가 commit_turn 안에서 한다)."""
    # 다만 지금 열린 상황 변경안 1개를 보고 하는 규칙 "아니"는 닫힌 질문의 답이 아니라 그 안의 거절이다
    # (판정은 approval.seen_situation_no 한 곳)
    seen_no = seen_situation_no(intent, ctx.observed, ctx.open_proposals) is not None
    # "우산 챙겼어. 이대로 가자."(명세 S8)도 닫힌 날씨 재확인 질문의 답이다([그래도 확정]이 먼저 처리된 뒤)
    answers = _answers_question(intent) or says_this_way(ctx.turn.text or "")
    # 같은 까닭으로, 상황(대기 주입 등)이 질문의 변경안을 닫고 새 안을 질문 없이 연 뒤 그 새 안을 보고 하는 "응"도 닫힌
    # 질문의 답이 아니다. 열린 안 1개의 재확인으로 간다(PR #116 검토 1번 주인 결정: 한 번 더 확인)
    seen_yes = intent.type == IntentType.APPROVE and seen_situation(ctx.observed, ctx.open_proposals)
    if ctx.dropped_question == "proposal_closed" and answers and not seen_no and not seen_yes:
        # 질문의 변경안이 그사이 닫혔다: "모르겠어요"가 아니라 닫힌 까닭에 맞게 말한다(질문은 지운다).
        # 조건 변경으로 닫혔으면(까닭은 turn_context가 버전으로 판정) "조건이 바뀌어 그 안은 닫았어요",
        # 그 밖(다른 변경안 승인으로 stale, 화면에서 결정 등)은 "이미 처리됐어요".
        template_id = STALE_CLOSED if ctx.dropped_reason == "conditions_changed" else ALREADY_DONE
        return Plan(template_id, pending_question=None, outcome="refused",
                    spoken_error=ErrorCode.PROPOSAL_NOT_OPEN.value)
    if _expired_mode_switch(ctx) and _answers_question(intent):
        # 만료로 지나간 mode_switch 질문에 대한 짧은 답("응"·"아니"): 여행은 그대로 두고 다시 묻지 않는다.
        # 모드 변경으로 버려졌으면 쓰지 않는다(여행으로 돌아온 뒤 "변경안이 하나 있어요" 다음의 "응"은 승인 흐름).
        return Plan(_gone_template(True, ctx), pending_question=None, outcome="refused",
                    spoken_error=ErrorCode.INVALID_STATE.value)
    if intent.clarify_question_id == rest.REST_VISIT:  # "그럼 카페에 들르자": 승인 재확인
        # 말 규칙은 스위치와 상관없이 켜져 있다. 스위치가 꺼져 있으면 질문을 싣지 않는 되묻기로 보낸다
        # ("카페에 들를까요?"만 말하고 질문이 없으면 들리는 문장과 실린 질문이 어긋난다).
        if rest.on():
            return rest.visit(ctx)
        return Plan(CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.UNKNOWN or intent.needs_clarification:
        if intent.clarify_question_id in (None, CLARIFY_UNKNOWN):
            # 코스 비교 화면 등 초안이 없을 때의 "첨성대 빼 줘": 모르는 말이 아니라 "먼저 코스를 확인해 주세요."(app/revise.py)
            told = importlib.import_module("app.revise").unheard_edit(ctx.turn.text or "", ctx)
            if told is not None:
                return told
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.ANSWER:
        return _answer(intent, ctx)
    if intent.type == IntentType.UI_ACTION:  # ⑥ 화면 동작: 서버 상태는 그대로, 화면에만 넘긴다(모드·여행과 무관)
        return screen_plan(intent, ctx, KEEP, CLARIFY_UNKNOWN, min_confidence(intent.type))
    if ctx.mode != "travel" and not _allowed_outside_travel(intent):
        # 여행 모드 밖: 조건 변경·추천·코스·변경안 결정(승인·거절·보류)·되돌리기는 하지 않는다(core 연산도 같은 규칙).
        return Plan(TRAVEL_ONLY, pending_question=None, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if ctx.trip is None and intent.type not in (IntentType.START_TRAVEL, IntentType.SET_MODE):
        return Plan(NEED_TRIP, pending_question=KEEP, outcome="clarified")
    if intent.type in DECISION_INTENTS:
        return _decision(intent, ctx)
    if intent.confidence < min_confidence(intent.type) and not _end_to_confirm(intent):
        if likely.revivable(intent, ctx, min_confidence(intent.type)):  # 말 이해 ④: 그럴듯한 추측은 확인 질문으로
            return likely.ask(intent, ctx)
        if intent.type in READ_INTENTS:
            return Plan(CLARIFY_REPEAT, pending_question=KEEP, outcome="clarified")
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.SELECT_CANDIDATE and not _saw_current_list(ctx):
        # 번호는 사용자가 본 목록에 묶는다. 본 목록 버전이 지금과 다르거나 비면 받지 않고 목록을 다시 보게 한다.
        # 목록이 지금 조건 원장으로 계산한 것이 아니어도(조건만 바뀐 뒤) 받지 않는다.
        return Plan(REREAD_LIST, pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.REQUEST_REST and intent.slots.get("place") == "휴게소":
        # 현재 시연 데이터에는 이동 방향별 휴게소가 없다. 카페로 임의 대체하지 않는다.
        return Plan("rest.service_area_unavailable", pending_question=KEEP, outcome="clarified")
    if intent.type == IntentType.REQUEST_REST and rest.on():  # 명세 카페(app/rest.py). 꺼져 있으면 예전처럼 NOT_READY
        return rest.request_rest(intent, ctx)
    if intent.type == IntentType.MORE_DETAILS and rest.on() and rest.detour_proposal(ctx) is not None:
        return rest.compare(ctx)
    if intent.type in (IntentType.SET_CONDITION, IntentType.RECOMMEND):
        return _conditions(intent, ctx)
    if intent.type == IntentType.SELECT_CANDIDATE:
        return _course(intent, ctx)
    if intent.type == IntentType.EDIT_PLAN:  # 코스 초안 고치기(서버 ⑦). app/revise.py가 pipeline을 가져오므로 부를 때 읽는다
        return importlib.import_module("app.revise").edit_plan(intent, ctx)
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
        ending = _end(intent, ctx, lambda ops, _computed: ops.end_trip(summarize_trip))
        return rest.end_with_rating(ctx, ending) if rest.on() else ending
    if intent.type == IntentType.DEPART:
        return drive_plan(intent, ctx)  # ⑧ 주행
    return Plan(NOT_READY, pending_question=KEEP)  # 의도별 처리는 다음 단위에서 더한다


OUTSIDE_TRAVEL_OK = (IntentType.SET_MODE, IntentType.START_TRAVEL, IntentType.ANSWER, IntentType.END_TRIP)


def _allowed_outside_travel(intent: Intent) -> bool:
    """여행 모드 밖에서 받는 의도: 모드 변경, 여행 시작, 걸린 질문에 대한 답, 여행 종료, 모드 조회."""
    return intent.type in OUTSIDE_TRAVEL_OK or (
        intent.type == IntentType.ASK_STATUS and intent.slots.get("what") == "mode")


def _set_mode(ctx: TurnContext, mode: str) -> Plan:
    """set_mode와 start_travel은 같은 연산이다(travel로 가는데 여행이 없으면 새로 시작). 같은 모드면 바꾸지 않는다.

    여행 모드를 나가는데 진행 중 여행이 있으면 mode_switch 질문을 응답에 싣는다(버튼과 같은 판정
    core.leave_travel_step. 질문은 반영 때 오른 모드 버전으로 찍힌다). 유지로 정한 여행이면 묻지 않고 한 줄만.
    유지된 여행으로 돌아올 때는 묻지 않고 "하던 여행을 이어서 할게요"(열린 변경안이 있으면 한 줄 더)."""
    if mode == ctx.mode and (mode != "travel" or ctx.trip is not None):
        return Plan(ALREADY_SET, pending_question=KEEP)
    apply = lambda ops, _computed: ops.set_mode(mode)  # noqa: E731
    if mode == "travel":
        if ctx.trip is not None:
            return Plan(resume_template(len(ctx.open_proposals)), pending_question=None, apply=apply)
        trip_id = new_trip_id()  # 목적지 질문(prep:<여행ID>:destination)이 가리킬 여행 ID를 반영 전에 정한다
        return importlib.import_module("app.prep").start_travel(
            trip_id, lambda ops, _computed: ops.set_mode(mode, trip_id=trip_id))
    step = leave_travel_step(ctx.mode, mode, ctx.trip is not None, ctx.trip_kept)
    if step == "ask":
        return Plan(LEAVE_ASK[mode], pending_question=mode_switch_question(ctx.trip.id),
                    template_without_question=LEAVE_KEPT[mode], apply=apply)
    if step == "kept":
        return Plan(LEAVE_KEPT[mode], pending_question=None, apply=apply)
    return Plan(ACK_MODE[mode], pending_question=None, apply=apply)


def _end(intent: Intent, ctx: TurnContext, apply: Callable[[TurnOps, Any], Any]) -> Plan:
    """여행 종료(말로 하는 end_trip, mode_switch의 end) 안전장치. 되돌릴 수 없으므로 말 턴의 끼어들기(barge_in)나
    확신도 MIN_CONFIDENCE_END 미만이면 실행하지 않고 종료 재확인 질문을 건다(mode_switch 종류, question_id
    end_confirm:<여행ID>. "응"은 유지, 끝내려면 "아니"·"끝내줘"). 승인의 낮은 확신 처리와 같은 모양이다.
    보기 버튼 터치 턴(choice)에는 끼어들기 재확인을 적용하지 않는다(버튼은 확신도 1.0, 누른 것이 곧 뜻이다).
    본 질문 일치는 답 연산(core._op_answer)이 반영 잠금 안에서 본다."""
    if (ctx.barge_in and ctx.choice is None) or intent.confidence < MIN_CONFIDENCE_END:
        return Plan(ASK_END_AGAIN, pending_question=mode_switch_question(ctx.trip.id, end_confirm=True),
                    template_without_question=ACK_TRIP_KEPT, outcome="clarified")
    return Plan(ACK_END_TRIP, pending_question=None, apply=apply)


def _end_to_confirm(intent: Intent) -> bool:
    """확신도가 변경 기준(0.7)에 못 미쳐도 종료 재확인으로 보낼 end_trip인가(LLM likely). _end가 재확인을 건다."""
    return intent.type == IntentType.END_TRIP and intent.confidence >= MIN_CONFIDENCE_END_ASK


def _expired_mode_switch(ctx: TurnContext) -> bool:
    """직전 질문이 유효 시간이 지나 버려진 mode_switch였는가(모드 변경·여행 종료로 버려진 것은 아니다)."""
    return ctx.dropped_kind == "mode_switch" and ctx.dropped_question == "expired"


def _gone_template(was_mode_switch: bool, ctx: TurnContext) -> str:
    """지나간 질문에 대한 답의 문장. mode_switch였고 진행 중 여행이 있으면 "여행은 그대로 둘게요",
    그 밖(여행이 이미 끝난 뒤의 옛 [유지] 등)은 "그 질문은 이미 지나갔어요"."""
    return ACK_TRIP_KEPT if was_mode_switch and ctx.trip is not None else QUESTION_GONE


def _answer(intent: Intent, ctx: TurnContext) -> Plan:
    """걸린 질문에 대한 답(음성 answer, 보기 버튼 choice). mode_switch 답은 답 연산(ops.answer)이 반영 때 상태를
    바꾼다. 시각 보기(condition_value)의 답은 조건 변경 연산(ops.patch_conditions)이 이 턴이 읽은 조건 버전(basis)
    위에 반영하고(그사이 조건이 바뀌었으면 STALE_VERSION으로 아무것도 반영하지 않는다), 질문은 그 턴의 응답이 질문
    없음으로 실리며 지워진다(commit_turn은 이 턴이 본 질문 인스턴스(seen.asked_by)만 지운다).

    보기 버튼은 화면에 보이던 질문(observed.question_id)이 지금 걸린 질문과 같을 때만 받는다. 걸린 질문이
    없거나(만료·교체) 낡은 버튼이면 받지 않는다(mode_switch였으면 "여행은 그대로 둘게요")."""
    try:
        value = AnswerSlots.model_validate(intent.slots).value
    except ValueError:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if intent.confidence < MIN_CONFIDENCE_END_ASK:
        # 확신도가 너무 낮은 답(LLM unsure): 유지·종료 어느 쪽도 하지 않고 되묻는다(질문은 그대로).
        return Plan(CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    question = ctx.pending_question
    touch = ctx.choice is not None
    if question is None or (touch and ctx.observed.question_id != question.question_id):
        was_mode_switch = (_expired_mode_switch(ctx) if question is None and not touch
                           else (ctx.observed.question_id or "").startswith((LEAVE_PREFIX, END_CONFIRM_PREFIX)))
        return Plan(_gone_template(was_mode_switch, ctx), pending_question=KEEP, outcome="refused",
                    spoken_error=ErrorCode.INVALID_STATE.value)
    if question.kind == "condition_value" and question.condition_key in PREP_CHOICE_KEYS:  # 준비 질문 분위기·동행(app/prep.py)
        return importlib.import_module("app.prep").answer(intent, ctx, question, value, _conditions)
    if value not in [c.value for c in question.choices]:
        return Plan(CLARIFY_UNSUPPORTED, pending_question=KEEP, outcome="clarified")
    seen = ctx.seen_question
    if question.kind == "mode_switch":
        if value == "keep":
            return Plan(ACK_TRIP_KEPT, pending_question=None,
                        apply=lambda ops, _computed: ops.answer(seen, "keep"))
        # 종료 재확인(끼어들기·낮은 확신)과 모드 나가기 질문의 [종료]도 말 종료와 같이 회고 질문을 싣는다
        ending = _end(intent, ctx, lambda ops, _computed: ops.answer(seen, "end", summarize_trip))
        return rest.end_with_rating(ctx, ending) if rest.on() else ending
    if question.kind == "condition_value" and question.condition_key in TIME_CONDITION_KEYS:
        # 시각 보기(값은 이미 24시간 "HH:MM"): 말로 한 시각과 같은 조건 변경 길을 탄다(같은 변환·검사·되읽기).
        # 질문은 이 턴의 응답이 질문 없음으로 반영되며 지워진다.
        item = ({"key": question.condition_key, "unlimited": True} if value == "unlimited"  # [상관없어요]: 말 답과 같은 모양
                else {"key": question.condition_key, "value": value, "meridiem": meridiem_of(value)})
        return _conditions(intent.model_copy(update={"type": IntentType.SET_CONDITION,
                                                     "slots": {"conditions": [item]}}), ctx)
    if question.kind == "destination":  # 준비 질문 "어디로 가세요?"의 "정해진 곳 없어요"(app/prep.py)
        return importlib.import_module("app.prep").no_destination(ctx)
    if question.kind == "other" and question.question_id.startswith(DIRECT_PREFIX):  # 직행 확인(명세 S12)
        return rest.answer_direct(ctx, seen, value)
    if question.kind == "rating" and question.question_id.startswith(RATING_PREFIX):  # 회고(명세 S13)
        return rest.answer_rating(seen, value)
    if question.kind == "other" and question.question_id.startswith(likely.LIKELY_PREFIX):  # 말 이해 ④ 확인 질문
        return likely.answer(question, value, ctx)
    return Plan(NOT_READY, pending_question=KEEP)  # 다른 종류의 답은 서버 ③


def first_draft(proposal: Optional[ChangeProposal]) -> bool:
    """확정본이 없는 첫 코스 초안(사용자 초안, base_version 0)인가."""
    return proposal is not None and proposal.trigger == "user" and proposal.base_version == 0


def first_stop_name(proposal: Optional[ChangeProposal]) -> Optional[str]:
    """첫 코스 초안(사용자 초안, 확정본 없음)이면 첫 방문지의 부르는 이름, 아니면 None(확정 시연 대본 07).
    확정한 뒤의 고친 안·되돌리기·상황 변경안은 "알겠어요, 그렇게 진행할게요."로 둔다."""
    if not first_draft(proposal):
        return None
    left = [x for x in proposal.proposed.stops if not x.visited]
    if not left or left[0].place is None or not left[0].place.name:
        return None
    return spoken_place_name(left[0].place.name)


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


def go_phrase_needs_asking(text: str, target: Optional[ChangeProposal], open_proposals: Sequence[ChangeProposal],
                           pending: Optional[PendingQuestion]) -> bool:
    """승인으로 읽힌 출발 말을 승인하지 않고 되물어야 하는가(질문은 그대로 남고, 다음 "응"은 승인된다).
    - "이 코스로 출발해줘"(대본 07, nlu/rules.py APPROVE_COURSE): 확정본이 없는 첫 초안에만 승인이다. 확정본이 있으면(비
      변경안, 확정 뒤 고친 안 등) "이 코스"가 지금 일정일 수 있다.
    - "이대로 출발하자"(nlu/rules.py APPROVE_AS_IS, 주인 결정 2026-12-21): 더 좁다. 첫 초안이고 열린 변경안이 그 하나뿐일
      때만 승인이다. 다른 변경안이 같이 열려 있으면 "이대로"가 어느 쪽인지 갈린다.
    - "우산 챙겼어 이대로 가자"(명세 S8, nlu/spec_phrases.py): 첫 초안의 날씨 재확인 질문에만 승인이다."""
    if not first_draft(target) and (goes_with_this_course(text) or goes_as_is(text)):
        return True
    if goes_as_is(text) and [p.id for p in open_proposals] != [target.id if target else None]:
        return True
    return says_this_way(text) and not (first_draft(target) and rest.asked_advisory(pending))


def _decision(intent: Intent, ctx: TurnContext) -> Plan:
    """승인·거절·보류. 대상은 approval.resolve_decision_target이 정하고, 게이트(ops.decide)는 반영 때 부른다."""
    decision = {IntentType.APPROVE: "approve", IntentType.REJECT: "reject", IntentType.HOLD: "hold"}[intent.type]
    kind, value = resolve_decision_target(intent, ctx.observed, ctx.open_proposals, ctx.pending_question,
                                          ctx.barge_in, min_confidence(intent.type))
    if kind == "approve":
        template_id, values = ACK[decision], {}
        if decision == "approve":
            target = next((p for p in ctx.open_proposals if p.id == value), None)
            if go_phrase_needs_asking(ctx.turn.text or "", target, ctx.open_proposals, ctx.pending_question):
                return Plan(CLARIFY_DECISION, pending_question=KEEP, outcome="clarified")
            advisory = rest.advisory_question(target, ctx.pending_question)
            if advisory is not None:  # 승인 전 안내가 있는 안의 말 승인: 안내를 읽고 같은 안을 다시 묻는다(명세 S8)
                return Plan(rest.ADVISORY_CONFIRM, pending_question=advisory, outcome="clarified")
            first = first_stop_name(target)
            if first is not None:
                template_id, values = ACK_APPROVED_COURSE, {"first": first}
        # 카페 변경안 거절: 다음에 갈 곳으로 남기고 직행을 확인한다(명세 S12). 버튼과 같은 결정 계획(core.later_plan)
        later = later_plan(next((p for p in ctx.open_proposals if p.id == value), None), decision)
        if later is not None:
            return rest.later(later)
        return Plan(template_id, values=values, pending_question=None,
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
        # 같은 변경안의 날씨 재확인 질문(advisory:)이 걸려 있으면 재확인 때도 그 질문을 그대로 둔다. 확정 질문으로
        # 바꾸면 다음 "우산 챙겼어. 이대로 가자."가 승인되지 않는다(명세 S8).
        advisory = rest.asked_advisory(current) and current.proposal_id == question.proposal_id
        if advisory and value not in ("barge_in", "observed_mismatch"):  # 확신도 낮음: 안내 질문을 다시 읽는다
            return Plan(rest.ADVISORY_CONFIRM, pending_question=current, outcome="clarified")
        if (current is not None and (current.question_id == CONFIRM_COURSE or advisory)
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
    advisories: Optional[Tuple[Any, ...]] = None  # course의 승인 전 안내(core.advise_outside, 잠금 밖에서 만든다)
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
    # 엔진이 낸 목록은 core가 저장하기 전에 쓰는 것과 같은 규칙(shape_candidates: 상한·중복·주제 없는 후보·번호)을
    # 먼저 거친다. 그래야 "가장 잘 맞는 곳" 문장이 저장되는 1번 카드와 같다(두 번 거쳐도 결과가 같다).
    return _engine_compute(recommend, (ledger,), lambda found: Chained(candidates=tuple(shape_candidates(found)[0])),
                           timeout_s)


def course_compute(stops: Sequence[str], ledger: ConditionLedger) -> Callable[[TurnContext], Any]:
    """Plan.compute용. 고른 곳(stops)으로 M5 plan 1번. 규칙은 recommend_compute와 같다. 초안이 나오면 같은 계산 단계
    (잠금 밖)에서 승인 전 안내를 만든다(core.advise_outside, 턴에 남은 엔진 시간 안). 반영은 그 값을 싣기만 한다."""
    planned = _engine_compute(m5_plan, (list(stops), ledger), lambda course: Chained(course=course), None)

    async def compute(ctx: TurnContext) -> Chained:
        chained = await planned(ctx)
        if chained.course is None:
            return chained
        advice = await advise_outside(chained.course, ledger, engine_limit(None))
        return replace(chained, advisories=None if advice is None else tuple(advice))

    return compute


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
    """말한 목적지와 함께 말한 조건을 한 번에 저장한다(REST 목적지 확정과 같은 core 연산).
    함께 말한 시각은 조건 변경과 같은 변환을 탄다(_resolve_times). 애매하면 목적지까지 아무것도 저장하지 않고
    오전·오후를 붙여 다시 말해 달라고 한다."""
    place, area = intent.slots.get("place"), intent.slots.get("area") or "both"
    items, said, asking, refused = _resolve_times(intent, ctx)
    if refused is not None:
        return refused
    if asking is not None:
        return Plan(_again_with_meridiem(asking), pending_question=KEEP, outcome="clarified")
    parsed = condition_patch(items)
    if not isinstance(place, str) or not place.strip() or area not in ("both", "on_route", "near_destination") \
            or parsed is None:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    late = _order_broken(ctx, ctx.basis.project(*parsed, now=ctx.now, due_now=ctx.trip_now),
                         {c.key for c in parsed[0]})
    if late is not None:
        return late
    compute = _engine_compute(m5_resolve, (ctx.basis.trip_id, place),
                              lambda found: Chained(destinations=tuple(found)), None)
    return Plan(NOT_READY, compute=compute,
                respond=lambda chained: _destination_reply(chained, ctx, place, area, *parsed, said))


def _destination_reply(chained: Chained, ctx: TurnContext, place: str, area: str,
                       sets: List[TripConditionInput], removes: List[str], said: List[Tuple[str, str]]) -> Plan:
    if chained.error is not None:
        return Plan(DEST_FAILED, pending_question=KEEP, outcome="engine_failed")
    found = pick_destination(chained.destinations or (), place)
    if found is None:  # 여럿이면 어느 곳인지 되묻는다(app/prep.py)
        return (importlib.import_module("app.prep").which_destination(chained.destinations or ())
                or Plan(DEST_NOT_FOUND, pending_question=KEEP, outcome="clarified"))
    destination = found.model_copy(update={"area": area})
    stored = TripConditionInput(key="destination", value=destination.model_dump(mode="json", exclude_none=True),
                                scope="trip", source="utterance")
    changed, removed = effective_change(ctx.basis.ledger, [*sets, stored], removes)
    if not changed and not removed:
        return Plan(ALREADY_SET)
    told = [(k, v) for k, v in said if k in {c.key for c in changed}]  # 바뀐 시각만 되읽는다
    plan = _read_back(Plan(_closed(DEST_SET, bool(ctx.open_proposals)), values={"name": destination.name},
                           apply=lambda ops, _computed: ops.set_destination(destination, sets, removes)),
                      readback(told), past=any(already_passed(v, ctx.trip_now) for _, v in told))
    return importlib.import_module("app.prep").after_destination(plan, ctx, sets)  # 이어서 도착 시각 묻기


# --- 번호 선택 → 코스 초안 ------------------------------------------------------


def ranks_from_names(names: Any, ranked: Sequence[Any]) -> Tuple[Optional[List[int]], Optional[str]]:
    """말한 장소 이름(names)을 지금 목록(rank 순서)의 번호로 바꾼다. (번호들, 되묻기 문장 ID) 중 하나만 채운다.
    이름은 띄어쓰기·문장부호를 빼고 정확히 같을 때만 맞는다(별칭 표: nlu/place_names.py). "1번"처럼 번호로 말한 것은
    번호 그대로 둔다(범위 검사는 번호 경로가 한다). 하나라도 못 찾으면 아무 곳도 고르지 않고, 한 이름이 목록의 두 곳에
    맞으면 어느 곳인지 번호로 되묻는다."""
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        return None, NAME_NOT_IN_LIST
    keys = [(i, place_names.match_keys(c.place.name)) for i, c in enumerate(ranked, 1) if c.place is not None]
    ranks: List[int] = []
    for name in names:
        rank = place_names.spoken_rank(name)
        if rank is None:
            forms = place_names.spoken_forms(name)
            found = next((hits for hits in ([i for i, k in keys if form in k] for form in forms) if hits), [])
            if len(found) > 1:
                return None, NAME_AMBIGUOUS
            if not found:
                return None, NAME_NOT_IN_LIST
            rank = found[0]
        ranks.append(rank)
    return ranks, None


def _course(intent: Intent, ctx: TurnContext) -> Plan:
    """말한 번호(1부터)나 장소 이름을 지금 목록의 장소로 바꿔 코스 초안을 만든다. 초안일 뿐이고 확정은 승인 관문이 한다.
    본 목록 검사는 route가 끝냈다. 이름은 번호로 바꾼 뒤 번호 경로를 그대로 탄다(버튼 경로와 같은 core 연산)."""
    ranked = sorted(ctx.candidates, key=lambda c: c.rank)
    ranks = intent.slots.get("ranks")
    if ranks is None and "names" in intent.slots:
        ranks, asking = ranks_from_names(intent.slots.get("names"), ranked)
        if asking is not None:
            return Plan(asking, pending_question=KEEP, outcome="clarified")
    if not isinstance(ranks, list) or not ranks or not all(type(r) is int and 1 <= r <= len(ranked) for r in ranks):
        return Plan(REREAD_LIST, pending_question=KEEP, outcome="clarified")
    picked = [ranked[r - 1] for r in dict.fromkeys(ranks)]  # 말한 순서, 같은 번호는 한 번
    if len(picked) > pick_limit(ctx.basis.ledger):
        # 상한 규칙은 core.pick_limit 한 곳이다(버튼 POST /v1/itineraries도 같은 함수로 VALIDATION_ERROR). 계산 전에 거절한다.
        return Plan(COURSE_TOO_MANY, pending_question=KEEP, outcome="refused",
                    spoken_error=ErrorCode.VALIDATION_ERROR.value)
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
                apply=lambda ops, _computed: ops.open_itinerary(candidate_ids, chained.course, proposal_id,
                                                                advisories=chained.advisories))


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


def _resolve_times(intent: Intent, ctx: TurnContext
                   ) -> Tuple[Any, List[Tuple[str, str]], Optional[TimeIssue], Optional[Plan]]:
    """(시각을 원장 값으로 바꾼 항목, 되읽을 시각, 물어야 할 애매한 시각 하나, 받을 수 없으면 되묻는 Plan).
    시각 값은 여기서만 정한다(app.times). "지금"은 이 여행을 판단하는 시각(ctx.trip_now)이다.
    원장 시각의 날짜(due_at, 1.5.1)도 함께 넘긴다: 지난 도착 시각을 내일로 읽지 않는다."""
    items = intent.slots.get("conditions")
    unclear = Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    if ctx.trip_now is None and isinstance(items, list) and any(
            isinstance(i, dict) and i.get("key") in TIME_CONDITION_KEYS and not (i.get("remove") or i.get("unlimited"))
            for i in items):
        return items, [], None, unclear  # 시각을 읽지 못했다: 짐작하지 않는다
    ledger_now = ctx.basis.ledger.conditions if ctx.basis is not None else []
    current = {c.key: c.value for c in ledger_now}
    current_due = {c.key: c.due_at for c in ledger_now}
    items, said, issues = resolve_items(items, ctx.trip_now, current, current_due)
    hard = next((i for i in issues if not i.choices), None)
    if hard is not None and hard.reason == ORDER:
        return items, said, None, _time_order(hard.key)
    if hard is not None and hard.reason != AFTER_ASKED:
        return items, said, None, unclear
    if hard is not None or len(issues) > 1:  # 애매한 시각이 둘(도착에 따라 달라지는 귀가 포함)
        return items, said, None, Plan(CLARIFY_TIME_CHOICE, pending_question=KEEP, outcome="clarified")
    asking = issues[0] if issues else None
    if asking is not None and intent.confidence < MIN_CONFIDENCE_CHANGE:
        return items, said, None, unclear
    return items, said, asking, None


def _order_broken(ctx: TurnContext, projection: Projection, set_keys: set) -> Optional[Plan]:
    """이번에 바꾼 시각으로 귀가 시각이 도착 시각보다 이르거나 같아지면: 저장하지 않고 되묻는다
    (버튼은 core가 VALIDATION_ERROR)."""
    if not set_keys & set(TIME_CONDITION_KEYS) or not ledger_order_violation(
            projection.ledger.conditions, ctx.trip_now or ctx.now):  # 원장 날짜(due_at)로 비교(1.5.1)
        return None
    return _time_order("return_by" if "return_by" in set_keys else "arrive_by")


def _conditions(intent: Intent, ctx: TurnContext) -> Plan:
    """조건 변경과 추천. 임시 정책: 조건 변경은 후보 목록이 있고 확정 일정이 없을 때만 다시 추천하고,
    그 밖에는 조건만 반영한다. 추천 요청(recommend)은 늘 추천한다.

    시각(app.times): 받을 수 없는 시각·순서를 지킬 수 없는 시각이 있으면 아무것도 반영하지 않는다. 애매한 시각이
    하나면 나머지 조건(확정된 다른 시각 포함)은 먼저 반영하고 그 시각만 묻는다(이 턴은 다시 추천하지 않는다. 답한
    턴이 정책대로 추천한다). 애매한 시각이 둘이면 아무것도 반영하지 않고 오전·오후를 붙여 다시 말해 달라고 한다."""
    items, said, asking, refused = _resolve_times(intent, ctx)
    if refused is not None:
        return refused
    parsed = condition_patch(items)
    if parsed is None:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    sets, removes = effective_change(ctx.basis.ledger, *parsed)
    changed = bool(sets or removes)
    if asking is not None and not changed:
        return _ask_time(asking, ctx)  # 함께 바뀌는 조건이 없다: 시각만 묻는다
    prep = importlib.import_module("app.prep")
    said_keys = {c.key for c in parsed[0]} | set(parsed[1])  # 이번 말이 값을 준 키(같은 값 다시 말함 포함)
    if intent.type == IntentType.SET_CONDITION and not changed:
        # 버전·변경안·후보 모두 그대로. 준비 질문에 같은 값으로 답했으면 다음 질문을 잇거나(마지막이면) 추천한다.
        following = prep.step(ctx, said_keys, prep.known_keys(ctx.basis.ledger.conditions))
        if following == prep.END:
            return recommend_after_prep(ctx)
        if following is not None:
            return prep.chain(Plan(prep.PREP_SET), ctx.trip.id, following, prep.flow_of(ctx.pending_question).again)
        late = _course_runs_late(ctx, said_keys)
        return late if late is not None else Plan(ALREADY_SET)
    if changed and intent.confidence < MIN_CONFIDENCE_CHANGE:
        # 조건이 실린 추천 요청은 읽기 기준(0.5)이 아니라 상태 변경 기준(0.7)을 넘어야 조건을 바꾼다.
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    projection = ctx.basis.project(sets, removes, now=ctx.now, due_now=ctx.trip_now) if changed else None
    set_keys = {c.key for c in sets}
    late = _order_broken(ctx, projection, set_keys) if projection is not None else None
    if late is not None:
        return late
    told_pairs = [(k, v) for k, v in said if k in set_keys]  # 바뀐 시각만 되읽는다
    told = readback(told_pairs)
    others = bool(removes) or bool(set_keys - {k for k, _ in told_pairs})  # 되읽지 않는 변경도 있다
    past = any(already_passed(v, ctx.trip_now) for _, v in told_pairs)
    closed = changed and bool(ctx.open_proposals)  # 이 변경으로 열린 변경안이 stale이 된다
    if asking is not None:
        plan = _ask_time(asking, ctx, applied=True, closed=closed, apply=conditions_only_apply(projection))
        return _read_back(plan, told, others, past)
    # 걸린 시각 질문의 키를 이 턴이 바꿨으면(보기 버튼이든 말이든) 그 질문은 답을 받았다: 계산이 실패해도 다시 싣지 않는다.
    question = ctx.pending_question
    answered = (question is not None and question.kind == "condition_value"
                and question.condition_key in TIME_CONDITION_KEYS
                and (question.condition_key in set_keys or question.condition_key in removes))
    # 준비 질문(app/prep.py)에 답했으면: 다음 질문이 남았으면 조건만 반영하고 묻는다(추천은 마지막 답 뒤로 미룬다),
    # 더 물을 것이 없으면 이 턴에 바로 추천한다.
    after = projection.ledger if projection is not None else ctx.basis.ledger  # 반영 뒤 원장(아는 키를 건너뛴다)
    following = prep.step(ctx, said_keys, prep.known_keys(after.conditions))
    if following is not None and following != prep.END:
        choice_only = set_keys <= {prep.flow_of(question).key} and not removes and not told
        base = Plan(prep.PREP_SET if choice_only else COND_APPLIED, apply=conditions_only_apply(projection))
        if not choice_only:
            base = _read_back(base, told, others, past)
        return prep.chain(base, ctx.trip.id, following, prep.flow_of(question).again)
    # 준비 질문의 마지막 답: 둘러보기 추천이면 맨 앞 주제 제목만 말한다. 다만 오늘 이미 지난 시각을 저장했으면(past)
    # 주제 제목 대신 기존 되읽기 문장("…로 할게요. 이미 지난 시각이라 다음에 오는 그 시각으로 볼게요. …")을 쓴다.
    lead_theme = following == prep.END
    if lead_theme:
        answered = True  # 답한 준비 질문은 계산이 실패해도 다시 싣지 않는다
    recompute = (intent.type == IntentType.RECOMMEND or following == prep.END
                 or (bool(ctx.candidates) and ctx.itinerary_version == 0))
    if not recompute:
        template_id = COND_KEPT_ITINERARY if ctx.itinerary_version else COND_APPLIED
        plan = _read_back(Plan(_closed(template_id, closed), apply=conditions_only_apply(projection)),
                          told, others, past)
        resumed = _resume_prep(plan, ctx, following, template_id == COND_APPLIED and not closed)
        return resumed if resumed is not None else plan
    if projection is not None:
        compute, apply = chain_compute(projection, m4_recommend), chain_apply(projection)
    else:
        compute = recommend_compute(ctx.basis.ledger, m4_recommend)
        apply = candidates_apply(ctx.basis.condition_version)
    return Plan(NOT_READY, compute=compute, apply=apply,
                respond=lambda chained: _read_back(
                    _recommend_reply(chained, changed, closed, apply, answered, lead_theme and not past),
                    told, others, past))


def _shown_course(ctx: TurnContext) -> Any:
    """지금 보고 있는 코스: 걸린 승인 질문의 변경안, 없으면 가장 나중에 열린 변경안, 없으면 확정 일정(없으면 None)."""
    asked = ctx.pending_question
    if asked is not None and asked.proposal_id:
        for p in ctx.open_proposals:
            if p.id == asked.proposal_id:
                return p.proposed
    if ctx.open_proposals:
        return ctx.open_proposals[-1].proposed
    return ctx.itinerary


def _course_runs_late(ctx: TurnContext, said_keys: set) -> Optional[Plan]:
    """귀가 시각을 같은 값으로 다시 말했는데 지금 코스의 귀가 예정(return_eta)이 원장 시각(due_at)을 넘으면
    ALREADY_SET 대신 그 사실을 말하는 Plan. 아니면 None(기존 "이미 그렇게 되어 있어요"). 상태는 바꾸지 않는다.
    due_at이 없는 옛 원장은 그 코스의 귀가 검사(checks)가 violated인지로 본다. 시각은 원장 값과 M5 값만 쓴다."""
    if "return_by" not in said_keys or ctx.basis is None:
        return None
    limit = next((c for c in ctx.basis.ledger.conditions if c.key == "return_by"), None)
    course = _shown_course(ctx)
    if (limit is None or course is None or course.return_eta is None or not isinstance(limit.value, str)
            or not re.fullmatch(r"\d{2}:\d{2}", limit.value)):
        return None
    if limit.due_at is not None:
        late = course.return_eta > limit.due_at
    else:
        late = any(c.key == "return_by" and c.state == "violated" for c in course.checks)
    if not late:
        return None
    return Plan(ALREADY_SET_LATE, values={"limit": time_label(limit.value), "eta": clock_label(course.return_eta)})


def _resume_prep(plan: Plan, ctx: TurnContext, following: Optional[str], plain: bool) -> Optional[Plan]:
    """준비 질문(3질문 흐름)이 걸린 채 그 질문과 다른 조건만 말했으면("비 오면 실내로") 조건을 반영한 뒤 같은 질문을
    다시 잇는다("조건을 반영했어요. 누구와 함께 가세요?"). 걸린 질문이 그 흐름의 준비 질문 그대로일 때만(오전·오후
    되묻기 질문은 아니다), 열린 변경안이 없을 때만. 같은 질문이라 처음 물은 시각(60초)은 이어받는다. 아니면 None."""
    prep = importlib.import_module("app.prep")
    flow = prep.flow_of(ctx.pending_question)
    if (not plain or following is not None or flow is None or flow.key not in prep.ORDER or ctx.trip is None
            or ctx.open_proposals):
        return None
    if ctx.pending_question.question_id != prep.question(ctx.trip.id, flow.key, flow.again).question_id:
        return None
    return prep.chain(plan, ctx.trip.id, flow.key, flow.again)


def recommend_after_prep(ctx: TurnContext) -> Plan:
    """준비 질문의 마지막 답이 조건을 바꾸지 않았을 때(건너뛰기, 같은 값, 목적지 없음) 바로 추천한다(app/prep.py).
    조건 변경 없는 추천 요청과 같은 계산·반영이다. 답한 질문은 계산이 실패해도 다시 싣지 않는다."""
    compute = recommend_compute(ctx.basis.ledger, m4_recommend)
    apply = candidates_apply(ctx.basis.condition_version)
    return Plan(NOT_READY, compute=compute, apply=apply,
                respond=lambda chained: _recommend_reply(chained, False, False, apply, answered=True, lead_theme=True))


def _again_with_meridiem(issue: TimeIssue) -> str:
    """애매한 시각을 질문 없이 다시 말해 달라는 문장. 12시는 "낮인지 밤인지", 그 밖은 "오전인지 오후인지"."""
    return CLARIFY_TIME_NOON if issue.reason == "noon_or_midnight" else CLARIFY_TIME_CHOICE


def _time_order(key: str) -> Plan:
    """귀가 ≤ 도착이 되는 시각: 저장하지 않고 되묻는다. 문장은 바꾸려던 키에 맞춘다."""
    template_id = COND_TIME_ORDER if key == "return_by" else COND_TIME_ORDER_ARRIVE
    return Plan(template_id, pending_question=KEEP, outcome="clarified")


def _read_back(plan: Plan, told: str, others: bool = False, past: bool = False) -> Plan:
    """시각을 바꿨으면 문장 앞에 되읽기를 붙인다("도착은 오후 3시까지로 할게요."). 값은 app.times가 만든 말.
    others: 시각 말고 다른 조건도 바꿨다("조건을 반영했어요."를 남긴다). past: 오늘 이미 지난 시각을 저장했다."""
    if not told:
        return plan
    suffix = (TIME_READBACK_ALL if others else TIME_READBACK) + (TIME_PAST if past else "")

    def read(template_id: Optional[str]) -> Optional[str]:
        return template_id + suffix if template_id in TIME_READBACK_BASES else template_id
    if plan.template_id not in TIME_READBACK_BASES:
        return plan
    return replace(plan, template_id=read(plan.template_id),
                   template_without_question=read(plan.template_without_question),
                   values={**plan.values, "readback": told})


def _ask_time(issue: TimeIssue, ctx: TurnContext, applied: bool = False, closed: bool = False,
              apply: Optional[Callable[[TurnOps, Any], Any]] = None) -> Plan:
    """오전·오후가 애매하다: condition_value 질문(보기는 24시간 값 2개, 라벨은 app.times가 만든 말).
    applied면 함께 말한 다른 조건을 apply로 먼저 반영하고("조건을 반영했어요.") 묻는다. 열린 변경안이 있으면
    질문은 실리지 않고(question_blocked) 질문 없는 문장을 쓴다. 12시는 "낮인지 밤인지", 그 밖은 "오전인지 오후인지"."""
    first, second = issue.choices[0], issue.choices[1]
    question = PendingQuestion(
        # 준비 질문에 답하다 되묻는 것이면 흐름 표시를 잇는다(그 답 뒤에도 다음 준비 질문·추천, app/prep.py)
        question_id=importlib.import_module("app.prep").time_question_id(
            ctx, issue.key, "condition_value:%s:%s" % (ctx.trip.id, issue.key)), kind="condition_value",
        target_id=ctx.trip.id, condition_key=issue.key,
        choices=[QuestionChoice(value=c.value, label=c.label) for c in issue.choices])
    ask = ASK_TIME_CHOICE + (TIME_APPLIED if applied else "")
    without = _again_with_meridiem(issue)
    if applied:
        without = _closed(without + TIME_APPLIED, closed)
    return Plan(ask, values={"first": with_yo(first.label), "second": with_yo(second.label)},
                pending_question=question, template_without_question=without, outcome="clarified", apply=apply)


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
                     apply: Callable[[TurnOps, Any], Any], answered: bool = False, lead_theme: bool = False) -> Plan:
    """계산 결과로 문장을 정한다. 숫자는 넣지 않는다(후보의 거리·시간은 M4 결과 필드가 생기면 그 값만).
    lead_theme: 준비 질문의 마지막 답 뒤의 추천이다. 목록이 주제 묶음(둘러보기)이면 맨 앞 주제 제목만 말한다(확정 시연
    대본 04 "당일치기 여행으로 경주는 어때요?"). 시각 되읽기도 붙이지 않는다(rec.theme은 되읽기 문장이 아니다)."""
    if chained.error is not None:
        # 직전 질문은 유지한다(되묻기·사과와 같다). 다만 이 변경으로 열린 변경안을 닫았으면 그 승인 질문은 지우고,
        # 이 턴이 답한 시각 질문(answered)도 지운다(남기면 다른 보기를 눌러 값이 또 바뀐다).
        return Plan(_engine_failed_template(chained.error, changed, closed), apply=apply if changed else None,
                    pending_question=None if closed or answered else KEEP, outcome="engine_failed")
    ranked = sorted(chained.candidates or (), key=lambda c: c.rank)
    if not ranked:
        return Plan(_closed(REC_NONE, closed), apply=apply)
    if lead_theme and not closed and ranked[0].theme:
        return Plan(REC_THEME, values={"theme": ranked[0].theme}, apply=apply)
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
    llm: Optional[Dict[str, Any]] = None            # M2가 돌려준 LLM 사용량(모델·지연·토큰·실패 이유·추정 비용)
    invalid_slots: Optional[Dict[str, Any]] = None  # 슬롯 검사 실패: 의도와 칸 이름(값·발화 원문은 싣지 않는다)
    spoken_error: Optional[str] = None  # 말로 바꾼 반영 오류 코드
    engine_error: Optional[str] = None  # 엔진 계산 실패 사유(ErrorCode 값 또는 timeout)
    t_first_response: Any = None
    # 가장 최근 문맥(turn_context)에서 본 질문. 응답 문장은 늘 이 문맥으로 만들므로 반영 때 그대로 넘긴다
    # (STALE 재시도는 문맥을 다시 읽으므로 새로 본 질문으로 바뀐다).
    seen_question: Any = None
    # 마지막으로 만든 응답이 질문을 어떻게 다루는가(core.KEEP_QUESTION·ASK_QUESTION·NO_QUESTION). Plan.pending_question이
    # KEEP이면 유지, 질문이면 묻기(같은 대상 재확인도 묻기), None이면 없음. 반영 때 그대로 넘긴다.
    question_action: Optional[str] = None
    ui_actions_dropped: int = 0  # observed.ui_actions에서 카탈로그에 없어 버린 이름 수(1.5, 이름은 싣지 않는다)
    # 서버 TTS: 마지막 응답의 template_id와 문장 수·캐시 적중·누락, speech_id를 줬는지(글 없음). TTS가 꺼졌으면 None
    tts: Optional[Dict[str, Any]] = None

    def add(self, stage: str, start: float) -> None:
        self.stage_ms[stage] = (self.stage_ms[stage] or 0) + clock.elapsed_ms(start)


def _rule_only_slots(intent: Intent) -> List[str]:
    """의도에 실린 규칙 전용 슬롯 이름(계약 1.6): RULE_ONLY의 값(edit_plan op move·fastest)과 to_rank."""
    model = SLOT_MODELS[intent.type].__name__
    slots = intent.slots or {}
    names = {name for (owner, name), values in RULE_ONLY.items() if owner == model and slots.get(name) in values}
    if model == "EditPlanSlots" and slots.get("to_rank") is not None:
        names.add("to_rank")
    return sorted(names)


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
        if ctx.choice is not None:
            # 보기 버튼: M2를 거치지 않고 answer 의도로 음성 답과 같은 길을 탄다(route → ops.answer).
            intent = Intent(type=IntentType.ANSWER, slots={"value": ctx.choice}, confidence=1.0, source="rule")
        else:
            try:
                intent = await self._understand(m2, ctx, run)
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
                if isinstance(error, QuestionGone) or error.code in SPOKEN_ERRORS:
                    # 반영 중 오류를 말로 바꾼다. apply가 쓴 것은 버려졌고, 말만 한 번 반영한다.
                    # 답하려던 질문이 반영 때 사라졌거나 조건이 어긋났으면(QuestionGone) 다시 묻지 않는다.
                    if isinstance(error, QuestionGone):
                        template_id, keep = _gone_template(error.kind == "mode_switch", ctx), False
                    else:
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
        run.seen_question = ctx.seen_question
        run.ui_actions_dropped = ctx.ui_actions_dropped
        return ctx

    def _check_cancel(self, run: _Run) -> None:
        turn = self.core.turn(run.turn_id)
        if turn is None or turn.state != "processing":
            raise _Stop

    def _m2_limit(self) -> Optional[float]:
        """M2 한 번의 제한 시간: m2_timeout_s와 (턴에 남은 시간 − M2_RESERVE_S) 중 작은 값.
        남은 시간 쪽이 더 작은데 그 값이 M2_MIN_S보다 작으면 None(따로 끊지 않고 턴 제한 시간이 끊는다)."""
        left = remaining_s()
        if left is None or left - M2_RESERVE_S >= self.m2_timeout_s:
            return self.m2_timeout_s
        limit = left - M2_RESERVE_S
        return limit if limit >= M2_MIN_S else None

    async def _m2_call(self, name: str, fn: Callable[..., Any], *args: Any) -> Any:
        """M2 호출 하나. 예외·시간 초과를 _M2Failed로 바꾼다(작업 취소는 그대로 올린다).
        async 함수는 그대로 기다리고, 동기 함수는 LLM 전용 풀에서 돌린다(core.call_llm: 이벤트 루프를 멈추지 않는다)."""
        limit = self._m2_limit()
        token = M2_LIMIT_S.set(limit)  # LLM 호출(nlu.llm)이 SDK 제한 시간을 이보다 조금 짧게 정한다
        try:
            if name == "render":  # 문장은 템플릿 순수 함수다: LLM 풀을 거치지 않고 바로 부른다(풀이 차도 말할 수 있게)
                return await asyncio.wait_for(_call(fn, *args), limit)
            return await call_llm(fn, *args, timeout_s=limit)
        except asyncio.TimeoutError:
            raise _M2Failed(name + "_timeout")
        except Exception:
            log.exception("m2.%s failed", name)
            raise _M2Failed(name + "_error")
        finally:
            M2_LIMIT_S.reset(token)

    async def _understand(self, m2: Any, ctx: TurnContext, run: _Run) -> Intent:
        """M2 결과를 받는 한 곳(규칙 경로·LLM 경로 공통).
        1) Understood면 LLM 사용량을 지표로 떼어 둔다(실패 이유가 있으면 fallback_reason으로 되묻는다. 꺼짐은 제외).
        LlmIntent(certainty 3단계)면 서버 표로 확신도를 매긴다.
        2) source="llm"이면 확신도를 0.8 이하로 묶는다(승인·종료 0.9가 LLM 경로에서 바로 실행되지 않게).
        3) 모든 의도를 validate_slots로 검사한다. 실패하면 의도를 쓰지 않고 되묻는다(<source>_invalid_slots).
        규칙이 아닌 출처(llm 등)가 규칙 전용 값(llm_schema.RULE_ONLY: move·fastest)이나 to_rank를 실어도 같다(계약 1.6)."""
        raw = await self._m2_call("understand", m2.understand, ctx.turn.text or "", ctx.understand_context())
        if isinstance(raw, Understood):
            run.llm = llm_metrics(raw.llm)
            failure = (raw.llm or {}).get("failure")
            unknown = getattr(raw.intent, "type", None) == IntentType.UNKNOWN
            if failure and failure != "llm_disabled" and unknown:
                # LLM 실패로 되묻는다: 일반 되묻기와 구분되게 fallback_reason에 llm_<이유>를 싣는다.
                # 꺼짐(llm_disabled)은 실패가 아니다: 규칙만으로 도는 정상 상태라 지금처럼 되묻기(clarified)로 둔다.
                raise _M2Failed((run.llm or {}).get("failure", "other"))  # 거른 값만(LLM_FAILURES 밖은 other)
            raw = raw.intent
        try:
            if isinstance(raw, dict) and "certainty" in raw:
                raw = LlmIntent.model_validate(raw)
            intent = to_intent(raw) if isinstance(raw, LlmIntent) else Intent.model_validate(raw)
        except Exception:
            raise _M2Failed("understand_invalid")
        capped = cap_llm_confidence(intent)
        if capped is not intent:  # 묶였다는 표시를 지표에 남긴다
            run.llm = {**(run.llm or {}), "confidence_capped": True}
            intent = capped
        if intent.source != "rule" and intent.clarify_question_id not in (None, *ALLOWED_CLARIFY_IDS):
            intent = intent.model_copy(update={"clarify_question_id": CLARIFY_UNKNOWN})
        try:
            validate_slots(intent)
        except ValueError as error:  # pydantic ValidationError
            known = SLOT_MODELS[intent.type].model_fields
            names = {str(e["loc"][0]) for e in error.errors() if e.get("loc")} if hasattr(error, "errors") else set()
            # 슬롯 모델에 있는 칸 이름만 싣는다. 모르는 이름(발화 글자일 수 있다)은 "extra" 한 단어로.
            run.invalid_slots = {"intent": intent.type.value,
                                 "fields": sorted({n if n in known else "extra" for n in names})}
            raise _M2Failed(intent.source + "_invalid_slots")
        rule_only = _rule_only_slots(intent)
        if intent.source != "rule" and rule_only:  # LLM 모양에서 막히지만, 다른 길로 와도 여기서 한 번 더 막는다
            run.invalid_slots = {"intent": intent.type.value, "fields": rule_only}
            raise _M2Failed(intent.source + "_invalid_slots")
        return intent

    async def _render(self, run: _Run, m2: Any, plan: Plan, ctx: TurnContext) -> TurnReply:
        """문장은 M2가 만들고(문자열 또는 TurnReply), 직전 질문은 파이프라인이 정한다(Plan.pending_question)."""
        t = clock.monotonic()
        # 질문을 실을 수 없으면 질문 없는 문장을 쓴다(들리는 문장과 실린 질문을 맞춘다).
        template_id = plan.template_without_question if question_blocked(plan.pending_question, ctx, plan.closes) \
            else plan.template_id
        try:
            rendered = await self._m2_call("render", m2.render, template_id, plan.values)
            text = rendered.text if isinstance(rendered, TurnReply) else rendered
            if not isinstance(text, str) or not text:
                raise _M2Failed("render_invalid")
        finally:
            run.add("render", t)
        question = question_for(plan.pending_question, ctx, plan.closes)
        run.question_action = (NO_QUESTION if question is None
                               else KEEP_QUESTION if plan.pending_question == KEEP else ASK_QUESTION)
        # 서버 TTS: 캐시에 없는 문장은 만들기를 시작만 하고 기다리지 않는다(소리는 GET이 기다린다). 소리는 상태가
        # 아니라서 반영(commit_turn·승인 게이트) 전에 시작해도 된다. 턴이 취소되면 그 소리는 하루 한도만 쓴다.
        tts_report: Dict[str, Any] = {}
        speech_id = await self.core.speech_for(text, remaining_s(), tts_report) if self.core.speech_for else None
        run.tts = {"template_id": template_id, **tts_report, "speech": speech_id is not None} if tts_report else None
        return TurnReply(template_id=template_id, values=plan.values, text=text, pending_question=question,
                         ui_action=plan.ui_action, speech_id=speech_id)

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
                                  session_level=ctx is not None and ctx.basis is None, seen=run.seen_question,
                                  question=run.question_action)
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
        payload = {
            "turn_id": turn.id,
            "intent_type": run.intent.type.value if run.intent else None,
            "understand_source": run.intent.source if run.intent else None,
            "stage_ms": dict(run.stage_ms),
            "llm_timeout": run.llm_timeout,  # M2 understand 시간 초과(LLM은 단위 5에서 연결)
            "llm": run.llm,  # LLM 사용량(nlu.llm_types.LLM_METRIC_KEYS 칸만, 발화 원문 없음). LLM을 안 불렀으면 None
            "invalid_slots": run.invalid_slots,
            "retried": run.retried,
            "outcome": run.outcome,
            "fallback_reason": run.fallback_reason,
            "spoken_error": run.spoken_error,
            "engine_error": run.engine_error,
        }
        if run.ui_actions_dropped:  # 버린 화면 동작 이름이 있을 때만 수를 싣는다(1.5)
            payload["ui_actions_dropped"] = run.ui_actions_dropped
        if run.tts is not None:  # 서버 TTS가 켜졌을 때만: template_id, 문장 수·캐시 적중·누락, speech_id 여부
            payload["tts"] = dict(run.tts)
        self.core.metrics.add(MetricEvent(
            session_id=turn.session_id, request_id=turn.request_id, type="turn_completed",
            input_mode=turn.input_mode, simulated=False, result=result,
            t_utterance_end=record.t_utterance_end, t_first_response=run.t_first_response,
            t_result=clock.now(), payload=payload,
        ))
