"""턴 취소, 버전 검사·멱등, 승인 게이트(절대 규칙 7·8, 승인 규칙).

구조
- 내부 연산(_op_*): 멱등 없이 검사하고 Work에 쓴다. 만든 이벤트·변경안에는 origin(요청 ID)을 싣는다.
- REST 래퍼(Core의 공개 메서드): request_id 멱등과 지문을 맡고 내부 연산을 부른다.
- 턴 결과(commit_turn): 턴의 request_id를 origin으로 내부 연산을 부른다. 별도 request_id가 없다.

동시성
- 서버는 워커 1개로 띄운다. 잠금은 프로세스 하나 안에서만 통한다.
- 계산(M4·M5 콜백)은 잠금 밖에서 한다: 잠금 안에서 버전을 읽고 → 잠금 밖에서 계산 → 잠금 안에서
  버전·턴 상태를 다시 확인하고 반영한다.
- 쓰기와 이벤트는 Work에 모았다가 모든 검사가 끝난 뒤 저장소에 옮기고, 그다음 이벤트를 발행한다.
  중간에 실패하면 아무것도 남지 않는다. 반영과 발행은 이벤트 루프 쪽에서 한다(EventBus는 스레드 안전하지 않은 큐를 쓴다).

멱등 판정은 버전 검사보다 먼저 한다(schemas.py의 판정 순서 주석). 성공한 결과만 기록하고,
실패 경로는 상태를 바꾸지 않는다.
"""

import asyncio
import contextvars
import functools
import math
import os
import copy
import inspect
import itertools
import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import stubs
from app import clock, course_speech, drive, scenario
from app.errors import ApiError
from app.events import EventBus, ws_event
from app.metrics import MetricStore
from app.store import Idempotent, SessionQuestion, SessionRecord, Store, TripRecord, TurnRecord
from app.times import due_at, is_hhmm, ledger_order_violation
from nlu import templates
from travel import demo_env  # 통합 시연: 요청의 쪽(세션·여행 주인)
from schemas import (MAX_CANDIDATES, MAX_CANDIDATES_PER_THEME, MAX_COURSE_PICK, MAX_THEMED_CANDIDATES, MOOD_VALUES,
                     TIME_CONDITION_KEYS, UI_ACTIONS)
from schemas import (
    DEFAULT_MODE,
    Candidate,
    ChangeProposal,
    ConditionCheck,
    ConditionLedger,
    ConditionPatch,
    DecisionResult,
    DemoClock,
    DemoInject,
    DemoInjectResult,
    DepartRequest,
    Destination,
    DestinationResult,
    DestinationSet,
    ErrorCode,
    MAX_STOPS,
    Itinerary,
    ItineraryCreate,
    MetricEvent,
    ModeChange,
    ModeChangeResult,
    Observed,
    PendingQuestion,
    ProposalSummary,
    QuestionChoice,
    ProposalResult,
    ProposalRevise,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    SessionSnapshot,
    SessionState,
    Trip,
    TripCondition,
    TripConditionInput,
    TripCreate,
    TripEnd,
    TripProgress,
    TripSummary,
    Turn,
    TurnCancel,
    TurnCreate,
    TurnReply,
    AskResult,
    Advisory,
    UnderstandContext,
    ViaOption,
    VisitSummary,
)

log = logging.getLogger(__name__)

LIVE_TURN_STATES = ("processing", "speaking")
DECISION_STATUS = {"approve": "approved", "reject": "rejected"}
# 주행 중 상황 변경안도 방문지 더하기·빼기는 받는다(고친 새 초안은 trigger user). 순서 고치기는 사용자 초안만, 휴식은 전용 흐름(카페 안)이다
EDITABLE_TRIGGERS = ("user", "delay", "rain", "hours", "nearby")


def editable(trigger: str, op: str) -> bool:
    return trigger == "user" or (trigger in EDITABLE_TRIGGERS and op in ("add_stop", "remove_stop"))


NO_PROPOSAL_REASONS = ("no_violation", "no_solution")  # M5 NoProposal.reason: 상황은 봤고 낼 변경안이 없다

Maybe = Union[Any, Awaitable[Any]]
# 계산 콜백. 모양은 server/stubs의 M4·M5 시그니처를 따른다.
RecommendFn = Callable[[ConditionLedger], Maybe]           # m4.recommend(snapshot, saved, prefs) -> List[Candidate]
PlanFn = Callable[[List[str], ConditionLedger], Maybe]     # m5.plan(stops, snapshot) -> Itinerary
ReplanFn = Callable[[Dict[str, Any], Itinerary, ConditionLedger], Maybe]  # m5.replan(...) -> ProposalDraft
ResolveFn = Callable[[str, Optional[str], Optional[str]], List[dict]]  # m5.resolve_destination(trip_id, query, place_id)
SummaryFn = Callable[[Trip], TripSummary]
ReviseFn = Callable[..., Maybe]  # m5.revise_draft(op, 초안, snapshot, place_id, *, to_rank=None). to_rank(1.6)는 move에만 넘긴다
ViaFn = Callable[[Itinerary, ConditionLedger], Maybe]  # m5.via_options(초안, snapshot) -> [ViaOption 모양]


def fingerprint(kind: str, body: Any, **path: Any) -> str:
    payload = body.model_dump(mode="json") if hasattr(body, "model_dump") else body
    return json.dumps({"kind": kind, "path": path, "body": payload}, sort_keys=True, ensure_ascii=False)


async def _call(fn: Callable[..., Maybe], *args: Any) -> Any:
    result = fn(*args)
    if inspect.isawaitable(result):
        result = await result
    return result


# --- 엔진 호출(M4·M5) -----------------------------------------------------------
# 엔진 전용 스레드 풀. 기본 스레드 풀(asyncio.to_thread)을 쓰면 끊고 버린 느린 호출이 다른 스레드 작업까지 막는다.
# 풀이 차면 새 호출은 줄을 서고, 부르는 쪽의 제한 시간이 지나면 시간 초과로 끝난다(따로 빨리 실패하지 않는다).
ENGINE_POOL_SIZE = 8
ENGINE_THREAD_PREFIX = "engine"
def env_seconds(name: str, default: float, low: float, high: float,
                env: Optional[Mapping[str, str]] = None) -> float:
    """환경 변수의 초 값. 없으면 default. 수가 아니거나 low~high 밖이면 default를 쓰고 경고 로그를 한 줄 남긴다
    (서버가 켜질 때 한 번 읽는다)."""
    raw = (os.environ if env is None else env).get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and low <= value <= high):
        log.warning("%s 값이 %s~%s초 밖이라 기본값 %s초를 쓴다", name, low, high, default)
        return default
    return value


# REST 추천·코스 초안·되돌리기 계산 한 번의 제한 시간(Core.engine_timeout_s 기본값). 음성은 pipeline.ENGINE_TIMEOUT_S.
# 1.5.1: 실제 장소 API(카카오)를 붙이기 전에 3초로 올렸다(개발 C C-3). 환경 변수 REST_ENGINE_TIMEOUT_S로 바꾼다.
REST_ENGINE_TIMEOUT_S = env_seconds("REST_ENGINE_TIMEOUT_S", 3.0, 0.5, 10.0)  # 범위 0.5~10초

_engine_pool: Optional[ThreadPoolExecutor] = None
_engine_lock = threading.Lock()
# 끊고 버린 호출: total은 누적, running은 버렸지만 아직 스레드에서 도는 수(풀을 차지하고 있다).
# rest_timeouts는 REST 계산이 제한 시간을 넘겨 500으로 답한 횟수(누적). GET /v1/metrics/summary가 싣는다.
_engine_stats = {"abandoned_total": 0, "abandoned_running": 0, "rest_timeouts": 0}


def engine_pool() -> ThreadPoolExecutor:
    global _engine_pool
    with _engine_lock:
        if _engine_pool is None:
            _engine_pool = ThreadPoolExecutor(max_workers=ENGINE_POOL_SIZE, thread_name_prefix=ENGINE_THREAD_PREFIX)
        return _engine_pool


def shutdown_engine_pool() -> None:
    """서버 종료 때 부른다. 줄 선 호출은 취소하고, 도는 스레드는 기다리지 않는다(결과는 이미 버려졌다).
    LLM 전용 풀도 같이 닫는다."""
    global _engine_pool, _llm_pool
    with _engine_lock:
        pools = (_engine_pool, _llm_pool)
        _engine_pool = _llm_pool = None
    for pool in pools:
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)


def engine_stats() -> Dict[str, int]:
    """끊고 버린 엔진 호출 수(로그와 같은 값). abandoned_running이 ENGINE_POOL_SIZE에 가까우면 풀이 곧 찬다.
    pool_size는 풀 크기, rest_timeouts는 REST 계산 시간 초과 누적 횟수."""
    with _engine_lock:
        return {**_engine_stats, "pool_size": ENGINE_POOL_SIZE}


def _abandoned(name: str, future: Any, reason: str, stats: Optional[Dict[str, int]] = None,
               pool_size: int = ENGINE_POOL_SIZE, what: str = "엔진") -> None:
    """제한 시간 초과·취소로 결과를 버린 호출을 센다. 아직 줄에 있으면 취소되어 스레드를 차지하지 않는다.
    stats는 센 값을 담을 표(엔진 _engine_stats, LLM _llm_stats)."""
    stats = _engine_stats if stats is None else stats
    queued = future.cancel()
    with _engine_lock:
        stats["abandoned_total"] += 1
        if not queued:
            stats["abandoned_running"] += 1
        running, total = stats["abandoned_running"], stats["abandoned_total"]
    if not queued:
        future.add_done_callback(lambda _f: _abandoned_finished(stats))
    log.warning("%s 호출 %s를 %s로 버렸습니다(줄에서 취소=%s). 버리고 아직 도는 호출 %d/%d, 누적 %d",
                what, name, reason, queued, running, pool_size, total)


def _abandoned_finished(stats: Dict[str, int]) -> None:
    with _engine_lock:
        stats["abandoned_running"] -= 1


# --- LLM 호출(M2 이해·문장) ------------------------------------------------------
# LLM 전용 스레드 풀. 엔진 풀과 나눈다: 느린 LLM이 엔진 계산 자리를 차지하지 않고, 그 반대도 없다.
# 동기 M2(동기 SDK 등)는 여기서 돌고, async M2는 그대로 await한다. 이벤트 루프는 어느 쪽에서도 멈추지 않는다.
LLM_POOL_SIZE = 4
LLM_THREAD_PREFIX = "llm"
_llm_pool: Optional[ThreadPoolExecutor] = None
_llm_stats = {"abandoned_total": 0, "abandoned_running": 0}


def llm_pool() -> ThreadPoolExecutor:
    global _llm_pool
    with _engine_lock:
        if _llm_pool is None:
            _llm_pool = ThreadPoolExecutor(max_workers=LLM_POOL_SIZE, thread_name_prefix=LLM_THREAD_PREFIX)
        return _llm_pool


def llm_stats() -> Dict[str, int]:
    """끊고 버린 M2(LLM) 호출 수. abandoned_running이 LLM_POOL_SIZE에 가까우면 풀이 곧 찬다."""
    with _engine_lock:
        return {**_llm_stats, "pool_size": LLM_POOL_SIZE}


async def call_llm(fn: Callable[..., Maybe], *args: Any, timeout_s: Optional[float] = None) -> Any:
    """M2 호출(understand·render). call_engine과 같은 규칙이지만 LLM 전용 풀을 쓴다.
    async 함수는 그대로 기다리고, 동기 함수는 LLM 풀에서 돌린다. 시간 초과·취소면 결과를 버리고 센다(llm_stats).
    인자는 복사하지 않는다(문맥 값은 잠금 안에서 만든 읽기 전용 복사본이다)."""
    name = getattr(fn, "__name__", type(fn).__name__)
    if inspect.iscoroutinefunction(fn):
        return await asyncio.wait_for(fn(*args), timeout_s)
    context = contextvars.copy_context()
    future = llm_pool().submit(context.run, fn, *args)
    try:
        result = await asyncio.wait_for(asyncio.wrap_future(future), timeout_s)
    except asyncio.TimeoutError:
        _abandoned(name, future, "시간 초과", _llm_stats, LLM_POOL_SIZE, "M2")
        raise
    except asyncio.CancelledError:
        _abandoned(name, future, "취소", _llm_stats, LLM_POOL_SIZE, "M2")
        raise
    if inspect.isawaitable(result):  # 동기 함수가 코루틴을 돌려준 경우
        result = await asyncio.wait_for(result, timeout_s)
    return result


async def call_engine(fn: Callable[..., Maybe], *args: Any, timeout_s: Optional[float] = None) -> Any:
    """M4·M5 계산(recommend·plan·replan) 호출. 동기 함수는 엔진 전용 스레드 풀에서 돌려
    그동안 이벤트 루프가 다른 요청(취소·접수·WS)을 계속 처리하게 한다. async 함수는 그대로 기다린다.

    - 인자는 깊은 복사본을 넘긴다: 스레드에서 저장소의 객체를 만지지 않는다(계산 입력은 잠금 안에서 읽은 값).
    - timeout_s가 있으면 그 시간 안에 끝나지 않을 때 asyncio.TimeoutError를 낸다.
    - 스레드는 중간에 멈출 수 없다. 시간 초과·취소면 결과를 버리고 그 수를 세어 로그에 남긴다(engine_stats).
    """
    detached = tuple(copy.deepcopy(arg) for arg in args)
    name = getattr(fn, "__name__", type(fn).__name__)
    if inspect.iscoroutinefunction(fn):
        return await asyncio.wait_for(fn(*detached), timeout_s)
    context = contextvars.copy_context()  # asyncio.to_thread처럼 contextvars를 스레드에 넘긴다
    future = engine_pool().submit(context.run, fn, *detached)
    try:
        result = await asyncio.wait_for(asyncio.wrap_future(future), timeout_s)
    except asyncio.TimeoutError:
        _abandoned(name, future, "시간 초과")
        raise
    except asyncio.CancelledError:
        _abandoned(name, future, "취소")
        raise
    if inspect.isawaitable(result):  # 동기 함수가 코루틴을 돌려준 경우(예: lambda로 감싼 async 함수)
        result = await asyncio.wait_for(result, timeout_s)
    return result


async def _rest_engine(fn: Callable[..., Maybe], *args: Any, timeout_s: float, request_id: str) -> Any:
    """REST 계산. 제한 시간을 넘기면 INTERNAL(엔진 시간 초과)로 실패한다. 계산 전에 아무것도 쓰지 않았으므로
    상태는 그대로다(실패는 멱등 기록도 남기지 않는다)."""
    try:
        return await call_engine(fn, *args, timeout_s=timeout_s)
    except asyncio.TimeoutError:
        with _engine_lock:
            _engine_stats["rest_timeouts"] += 1
        log.warning("REST 엔진 계산이 %.2f초를 넘겨 500으로 답합니다(누적 %d)", timeout_s, _engine_stats["rest_timeouts"])
        raise ApiError(ErrorCode.INTERNAL, "엔진 계산 시간이 초과됐습니다", request_id)


class _NotAdvised:
    """_open_proposal의 advisories 기본값: 엔진 단계에서 안내를 만들지 않은 호출."""

    def __repr__(self) -> str:
        return "NOT_ADVISED"


NOT_ADVISED: Any = _NotAdvised()


def _stale(request_id: Optional[str], current: int, what: str) -> ApiError:
    return ApiError(ErrorCode.STALE_VERSION, what + " 버전이 바뀌었습니다", request_id, current_version=current)


# ---------------------------------------------------------------------------
# Work: 한 번의 반영에서 생기는 쓰기·이벤트를 모은다
# ---------------------------------------------------------------------------


def _mine(store: Store, kind: str, key: str) -> bool:
    """통합 시연: 이 요청의 쪽이 만든 것(또는 주인 기록이 없는 것)인가. 다른 쪽이 만든 것은 없는 것으로 본다(두 서버와 같다)."""
    owner = getattr(store, "owner", None)
    found = owner(kind, key) if owner is not None else None
    return found is None or found == demo_env.side()


def _claim(store: Store, kind: str, key: str) -> None:
    claim = getattr(store, "claim", None)
    if claim is not None:
        claim(kind, key, demo_env.side())


class Work:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._trips: Dict[str, TripRecord] = {}
        self._proposals: Dict[str, ChangeProposal] = {}
        self._turns: Dict[str, TurnRecord] = {}
        self._sessions: Dict[str, SessionRecord] = {}
        self._tombstones: Dict[str, str] = {}
        self._idempotent: Dict[str, Idempotent] = {}
        self._events: List[Tuple[str, str, Any, Optional[str]]] = []
        self._metrics: List[MetricEvent] = []

    # 읽기는 Work에 쓴 값을 먼저 본다. 돌려주는 기록은 사본이라 고쳐도 저장소에 바로 닿지 않는다.
    def trip(self, trip_id: str) -> Optional[TripRecord]:
        if trip_id in self._trips:
            return self._trips[trip_id].copy()
        record = self.store.get_trip(trip_id)
        return record.copy() if record and _mine(self.store, "trip", trip_id) else None

    def put_trip(self, record: TripRecord) -> None:
        _claim(self.store, "trip", record.trip.id)
        self._trips[record.trip.id] = record.copy()

    def trips_for_session(self, session_id: str) -> List[TripRecord]:
        merged = {r.trip.id: r.copy() for r in self.store.trips_for_session(session_id)
                  if _mine(self.store, "trip", r.trip.id)}
        merged.update({k: r.copy() for k, r in self._trips.items() if r.trip.session_id == session_id})
        return list(merged.values())

    def session(self, session_id: str) -> SessionRecord:
        """세션 상태. 처음 보는 세션이면 DEFAULT_MODE(daily)로 등록한다(이 Work를 반영할 때 저장된다)."""
        if session_id in self._sessions:
            return self._sessions[session_id].copy()
        if not _mine(self.store, "session", session_id):  # 통합 시연: 다른 쪽이 만든 세션은 없는 것(404)
            raise ApiError(ErrorCode.NOT_FOUND, "세션이 없습니다")
        record = self.store.get_session(session_id)
        if record is None:
            record = SessionRecord(session_id, DEFAULT_MODE, 1, clock.now())
            _claim(self.store, "session", session_id)
            self._sessions[session_id] = record.copy()
        return record.copy()

    def put_session(self, record: SessionRecord) -> None:
        _claim(self.store, "session", record.session_id)
        self._sessions[record.session_id] = record.copy()

    def proposal(self, proposal_id: str) -> Optional[ChangeProposal]:
        if proposal_id in self._proposals:
            return self._proposals[proposal_id]
        return self.store.get_proposal(proposal_id) if _mine(self.store, "proposal", proposal_id) else None

    def put_proposal(self, proposal: ChangeProposal) -> None:
        _claim(self.store, "proposal", proposal.id)
        self._proposals[proposal.id] = proposal

    def proposals_for_trip(self, trip_id: str) -> List[ChangeProposal]:
        merged = {p.id: p for p in self.store.proposals_for_trip(trip_id) if _mine(self.store, "proposal", p.id)}
        merged.update({k: p for k, p in self._proposals.items() if p.trip_id == trip_id})
        return list(merged.values())

    def turn(self, turn_id: str) -> Optional[TurnRecord]:
        if turn_id in self._turns:
            return self._turns[turn_id].copy()
        record = self.store.get_turn(turn_id)
        return record.copy() if record and _mine(self.store, "turn", turn_id) else None

    def put_turn(self, record: TurnRecord) -> None:
        _claim(self.store, "turn", record.turn.id)
        self._turns[record.turn.id] = record.copy()

    def turns_for_session(self, session_id: str) -> List[TurnRecord]:
        merged = {r.turn.id: r.copy() for r in self.store.turns_for_session(session_id)
                  if _mine(self.store, "turn", r.turn.id)}
        merged.update({k: r.copy() for k, r in self._turns.items() if r.turn.session_id == session_id})
        return list(merged.values())

    def tombstone(self, turn_id: str) -> Optional[str]:
        return self._tombstones.get(turn_id) or self.store.turn_tombstone(turn_id)

    def put_tombstone(self, turn_id: str, reason: str) -> None:
        if self.tombstone(turn_id) is None:
            self._tombstones[turn_id] = reason

    def idempotent(self, key: str) -> Optional[Idempotent]:
        key = demo_env.side() + key  # 통합 시연: 쪽마다 따로(기본 쪽과 다른 서버는 "" 그대로)
        return self._idempotent.get(key) or self.store.get_idempotent(key)

    def put_idempotent(self, key: str, record: Idempotent) -> None:
        self._idempotent[demo_env.side() + key] = record

    def publish(self, session_id: str, type_: str, data: Any, request_id: Optional[str]) -> None:
        # 모양을 지금 검증한다. 반영 전에 실패해야 일부만 남지 않는다.
        ws_event.validate_python({"type": type_, "data": data, "request_id": request_id,
                                  "session_id": session_id, "seq": 0})
        self._events.append((session_id, type_, data, request_id))

    def _refresh_session_events(self) -> None:
        """쌓인 이벤트의 session(SessionState)에 반영이 끝난 뒤의 걸린 질문을 싣는다. 턴 경로는 모드를 바꾼 뒤
        (mode.changed를 쌓은 뒤) 질문을 걸기 때문이다. 그 이벤트의 모드 버전이 지금과 다르면(같은 반영에서 모드가
        또 바뀜) 그 질문은 그 모드 것이 아니므로 null. GET·PUT 응답과 같은 값이 된다."""
        refreshed = []
        for session_id, type_, data, request_id in self._events:
            state = data.get("session") if isinstance(data, dict) else None
            if isinstance(state, SessionState):
                now = _session_state(self, session_id)
                pending = now.pending_question if now.mode_version == state.mode_version else None
                data = {**data, "session": state.model_copy(update={"pending_question": pending})}
            refreshed.append((session_id, type_, data, request_id))
        self._events = refreshed

    def metric(self, event: MetricEvent) -> None:
        self._metrics.append(event)

    def commit(self, bus: EventBus, metrics: MetricStore) -> None:
        """검사가 모두 끝난 뒤에만 부른다. 저장소에 옮긴 다음 이벤트를 발행한다."""
        self._refresh_session_events()
        for record in self._trips.values():
            self.store.put_trip(record)
        for record in self._sessions.values():
            self.store.put_session(record)
        for proposal in self._proposals.values():
            self.store.put_proposal(proposal)
        for record in self._turns.values():
            self.store.put_turn(record)
        for turn_id, reason in self._tombstones.items():
            self.store.tombstone_turn(turn_id, reason)
        for key, record in self._idempotent.items():
            self.store.put_idempotent(key, record)
        for event in self._metrics:
            metrics.add(event)
        for session_id, type_, data, request_id in self._events:
            bus.publish(session_id, type_, data, request_id)


# ---------------------------------------------------------------------------
# 내부 연산. 멱등 없음. origin은 이 변경을 일으킨 요청(REST 요청 또는 턴)의 request_id
# ---------------------------------------------------------------------------


def _require_trip(w: Work, trip_id: str, request_id: Optional[str], active: bool = True) -> TripRecord:
    record = w.trip(trip_id)
    if record is None:
        raise ApiError(ErrorCode.NOT_FOUND, "여행이 없습니다", request_id)
    if active and record.trip.status != "active":
        raise ApiError(ErrorCode.INVALID_STATE, "끝난 여행입니다", request_id)
    return record


def _active_trip(w: Work, session_id: str) -> Optional[TripRecord]:
    """세션의 진행 중 여행. 세션당 1개 규칙이라 많아야 하나다."""
    active = [r for r in w.trips_for_session(session_id) if r.trip.status == "active"]
    return active[0] if active else None


MODE_ERROR_MESSAGE = "여행 모드에서만 할 수 있습니다"


def _require_travel(w: Work, session_id: str, origin: Optional[str]) -> None:
    """모드 검사(버튼·음성 공통). 조건 변경·추천·코스·변경안 결정·되돌리기는 세션이 여행 모드일 때만 한다.
    상태를 바꾸기 전에 부른다. 어기면 INVALID_STATE이고 아무것도 쓰지 않는다."""
    if w.session(session_id).mode != "travel":
        raise ApiError(ErrorCode.INVALID_STATE, MODE_ERROR_MESSAGE, origin)


def _session_state(w: Work, session_id: str) -> SessionState:
    """세션 상태. 지금 유효한 걸린 질문(밖에 보여도 되는 PendingQuestion 그대로)을 싣는다. GET 세션·PUT 모드 응답·
    mode.changed가 모두 이 값이다(이벤트는 반영 끝에 Work._refresh_session_events가 다시 채운다).
    물은 시각·버전·물은 턴 같은 내부 칸(SessionQuestion)은 싣지 않는다."""
    record = w.session(session_id)
    trip = _active_trip(w, session_id)
    pending = _valid_question(w, record.question, trip, False, record.mode_version)[0]
    return SessionState(session_id=session_id, mode=record.mode, mode_version=record.mode_version,
                        active_trip_id=trip.trip.id if trip else None, updated_at=record.updated_at,
                        pending_question=pending)


# 서버 TTS(tts.service.TtsService.cached). main이 바꾼다. 기본은 늘 None(TTS 꺼짐과 같음).
speech_cached: Callable[[str], Optional[str]] = lambda text: None
# 서버 TTS(tts.service.TtsService.start_for). 캐시에 없으면 만들기를 시작만 하고 ID를 준다(기다리지 않는다). main이 바꾼다.
# 턴 없이 서버가 읽는 안내(mode.changed·proposal.open의 announce, 버튼 reply)는 모두 이것을 쓴다. 이벤트 루프 밖에서
# 불리면 speech_cached와 같다(만들 수 없다). 쉬는 중·하루 한도·꺼짐이면 None(단말 TTS).
speech_start: Callable[[str], Optional[str]] = lambda text: None


def _speech_or_none(text: str) -> Optional[str]:
    """speech_start의 얇은 덮개: 소리 시작이 예외를 내도 버튼 요청은 죽지 않는다(speech_id None, 단말 TTS로 읽는다).
    소리는 상태가 아니므로 삼켜도 반영·승인에는 영향이 없다. 로그에는 예외 종류만 남긴다(글·키 없음)."""
    try:
        return speech_start(text)
    except Exception as error:  # noqa: BLE001 (어떤 실패든 소리만 포기한다)
        log.warning("TTS 소리 시작 실패(%s): 단말 TTS로 읽는다", type(error).__name__)
        return None


def _set_mode(w: Work, session_id: str, mode: str, origin: Optional[str],
              announce: Optional[Callable[[str], Optional[TurnReply]]] = None) -> bool:
    """모드를 바꾼다. 같은 모드면 아무것도 하지 않는다(버전·이벤트 없음). 바꿨으면 True.
    announce(이전 모드)는 모드 버전을 올린 뒤에 불러 mode.changed의 announce로 싣는다(턴 없는 경로만:
    그 안에서 거는 질문은 오른 모드 버전으로 찍힌다)."""
    record = w.session(session_id)
    if record.mode == mode:
        return False
    previous = record.mode
    record.mode, record.mode_version, record.updated_at = mode, record.mode_version + 1, clock.now()
    w.put_session(record)
    said = announce(previous) if announce else None
    if said is not None:  # 서버 TTS: 캐시에 없으면 만들기를 시작만 한다(GET이 최대 3.5초 기다림, 못 받으면 단말 TTS)
        said.speech_id = _speech_or_none(said.text)
    w.publish(session_id, "mode.changed",
              {"session": _session_state(w, session_id), "previous_mode": previous, "announce": said}, origin)
    return True


def _op_create_trip(w: Work, session_id: str, origin: str, trip_id: Optional[str] = None) -> Trip:
    # 세션당 진행 중 여행 1개. 턴은 세션으로 여행을 찾는다(turn_context).
    if _active_trip(w, session_id) is not None:
        raise ApiError(ErrorCode.INVALID_STATE, "이 세션에 이미 진행 중인 여행이 있습니다", origin)
    trip_id = trip_id or new_trip_id()  # 음성 시작은 질문이 가리킬 ID를 미리 정해 넘긴다(app/prep.py)
    trip = Trip(id=trip_id, session_id=session_id, status="active", condition_version=1,
                itinerary_id="itinerary-" + trip_id[5:], itinerary_version=0, started_at=clock.now())
    w.put_trip(TripRecord(trip=trip, ledger=ConditionLedger(trip_id=trip_id, version=1, conditions=[])))
    return trip


def _op_start_trip(w: Work, session_id: str, origin: str) -> Trip:
    """여행 시작(POST /v1/trips): 여행을 만들고 모드도 travel로 바꾼다(옛 화면 흐름 유지)."""
    trip = _op_create_trip(w, session_id, origin)
    _set_mode(w, session_id, "travel", origin)
    return trip


def _op_set_mode(w: Work, session_id: str, mode: str, origin: str, turnless: bool = False,
                 trip_id: Optional[str] = None) -> ModeChangeResult:
    """모드 변경(PUT mode, 음성 set_mode·start_travel). 즉시 바꾼다. travel로 가는데 진행 중 여행이 없으면
    새로 만든다. travel에서 나가도 진행 중 여행은 그대로 둔다.

    여행 모드를 나가는데 진행 중 여행이 있으면 mode_switch 질문("진행 중인 여행은 그대로 둘까요?")을 건다
    (그 여행에 한 번 물었으면(무응답 포함) 묻지 않고 "여행은 그대로 둘게요"만, leave_travel_step). 턴 없는 경로(turnless, 버튼
    PUT)는 여기서 _ask_question으로 걸고 mode.changed의 announce로 읽어 준다(asked_by=요청 ID, spoken_by 없음).
    턴 경로(음성)는 같은 판정(leave_travel_step)으로 route가 질문을 응답에 싣고, commit_turn이 같은
    _ask_question 갈래(_stamp)로 건다. 여행 모드로 돌아올 때는 묻지 않고 "하던 여행을 이어서 할게요"."""
    resumed = mode == "travel" and _active_trip(w, session_id) is not None
    if mode == "travel" and not resumed:
        _op_create_trip(w, session_id, origin, trip_id)
    asked: List[PendingQuestion] = []

    def announce(previous: str) -> Optional[TurnReply]:
        trip = _active_trip(w, session_id)
        step = leave_travel_step(previous, mode, trip is not None, _asked_once(trip))
        if step == "ask":
            question = mode_switch_question(trip.trip.id)
            _ask_question(w, session_id, question, asked_by=origin, spoken_by=None)
            asked.append(question)
            return TurnReply(template_id=ASK_MODE_SWITCH, text=ANNOUNCE_TEXT[ASK_MODE_SWITCH],
                             pending_question=question)
        if step == "kept":
            return TurnReply(template_id=ACK_TRIP_KEPT, text=ANNOUNCE_TEXT[ACK_TRIP_KEPT])
        if resumed:
            template_id = resume_template(len([p for p in w.proposals_for_trip(trip.trip.id) if p.status == "open"]))
            return TurnReply(template_id=template_id, text=ANNOUNCE_TEXT[template_id])
        return None

    _set_mode(w, session_id, mode, origin, announce if turnless else None)
    active = _active_trip(w, session_id)
    return ModeChangeResult(session=_session_state(w, session_id), trip=active.trip if active else None,
                            question=asked[0] if asked else None)


# --- 모드 확인 질문(mode_switch)과 질문에 답하기 -------------------------------------------------

# 문장 템플릿 ID. 턴 경로의 문장은 M2(nlu·stub)가 같은 ID로 만든다. 턴 없는 경로(버튼 PUT의 announce)는 core가
# 아래 문장을 그대로 싣는다(nlu.templates·stubs.m2와 같은 문장이어야 한다: 테스트가 본다).
ASK_MODE_SWITCH = "ask.mode_switch"
ACK_TRIP_KEPT = "ack.trip_kept"
RESUME_TRAVEL = "ack.resume_travel"
ANNOUNCE_TEXT = {
    ASK_MODE_SWITCH: "진행 중인 여행은 그대로 둘까요?",
    ACK_TRIP_KEPT: "여행은 그대로 둘게요.",  # 종료 문구("여행 끝내줘")는 안내 문장에 넣지 않는다
    RESUME_TRAVEL: "하던 여행을 이어서 할게요.",
    RESUME_TRAVEL + ".pending": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 하나 있어요.",
    RESUME_TRAVEL + ".pendings": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 있어요.",
}
MODE_SWITCH_KEEP, MODE_SWITCH_END = "keep", "end"


def resume_template(open_proposals: int) -> str:
    """유지된 여행으로 돌아올 때의 문장(열린 변경안 수에 따라). 숫자는 문장에 넣지 않는다."""
    if open_proposals == 0:
        return RESUME_TRAVEL
    return RESUME_TRAVEL + (".pending" if open_proposals == 1 else ".pendings")


LEAVE_PREFIX, END_CONFIRM_PREFIX = "mode_switch:", "end_confirm:"


def mode_switch_question(trip_id: str, end_confirm: bool = False) -> PendingQuestion:
    """"진행 중인 여행은 그대로 둘까요?" 보기 keep·end. "응"은 keep(안전한 쪽)이다.
    end_confirm=True는 종료 재확인(끼어들기·낮은 확신도의 종료): 종류는 같은 mode_switch, question_id만
    "end_confirm:<여행ID>"로 모드를 나갈 때의 질문("mode_switch:<여행ID>")과 다르다(유지 표시·옛 버튼 구분)."""
    prefix = END_CONFIRM_PREFIX if end_confirm else LEAVE_PREFIX
    return PendingQuestion(question_id=prefix + trip_id, kind="mode_switch", target_id=trip_id,
                           choices=[QuestionChoice(value=MODE_SWITCH_KEEP, label="유지"),
                                    QuestionChoice(value=MODE_SWITCH_END, label="종료")])


def is_leave_question(question: Optional[PendingQuestion]) -> bool:
    """모드를 나갈 때 건 mode_switch 질문인가(종료 재확인이 아니라)."""
    return question is not None and question.kind == "mode_switch" and question.question_id.startswith(LEAVE_PREFIX)


def _known_ui_actions(observed: Observed) -> Tuple[Observed, int]:
    """observed.ui_actions에서 카탈로그(UI_ACTIONS)에 있는 이름만 남긴다(1.5). (걸러낸 observed, 버린 수).
    화면이 서버보다 먼저 새 이름을 보내도 턴은 거절하지 않는다. 버린 이름의 글자는 어디에도 남기지 않는다."""
    names = observed.ui_actions
    if not names:
        return observed, 0
    known = [name for name in names if name in UI_ACTIONS]
    if len(known) == len(names):
        return observed, 0
    return observed.model_copy(update={"ui_actions": known}), len(names) - len(known)


def _asked_once(trip: Optional[TripRecord]) -> bool:
    """이 여행에 모드를 나갈 때의 질문을 이미 했는가(무응답 포함 여행당 한 번, 유지 답 포함)."""
    return bool(trip and (trip.asked_on_leave or trip.kept_on_leave))


def _mark_asked_on_leave(w: "Work", question: Optional[PendingQuestion]) -> None:
    """모드를 나갈 때의 질문을 건 순간 여행에 표시한다(턴 없는 경로·턴 경로 공통)."""
    if is_leave_question(question):
        record = w.trip(question.target_id)
        if record is not None and not record.asked_on_leave:
            record.asked_on_leave = True
            w.put_trip(record)


def leave_travel_step(previous_mode: str, mode: str, trip_active: bool, kept: bool) -> Optional[str]:
    """모드를 바꿀 때 여행에 대해 할 일. "ask": mode_switch 질문, "kept": "여행은 그대로 둘게요" 한 줄
    (kept는 그 여행에 이미 한 번 물었음: 무응답 포함),
    None: 해당 없음(여행 모드를 나가는 것이 아니거나 진행 중 여행이 없음). 버튼(_op_set_mode)과 음성(route)이
    같이 쓴다. 일상↔케어는 묻지 않는다."""
    if previous_mode != "travel" or mode == "travel" or not trip_active:
        return None
    return "kept" if kept else "ask"


class QuestionGone(ApiError):
    """답하려던 질문이 반영 때 더는 걸려 있지 않거나(교체·삭제), 버전·모드 조건이 어긋났다. 아무것도 바꾸지 않는다.
    kind는 그 턴이 본 질문의 종류(파이프라인이 알맞은 문장을 고를 때 쓴다)."""

    def __init__(self, kind: Optional[str], origin: Optional[str]) -> None:
        super().__init__(ErrorCode.INVALID_STATE, "답하려던 질문이 더는 걸려 있지 않습니다", origin)
        self.kind = kind


def _op_answer(w: Work, session_id: str, seen: Optional["SeenQuestion"], value: str, origin: str, barge_in: bool,
               summarize: Optional[SummaryFn], touch: bool = False) -> Optional[TripSummary]:
    """질문에 답한다(음성 answer 의도와 보기 버튼 choice가 같이 부른다. 반영 잠금 안에서만).

    이 턴이 본 그 질문(asked_by 일치)이 아직 걸려 있고, 여행·목록·조건·모드 버전 조건이 지금도 맞을 때만
    받는다. 유효 시간은 다시 보지 않는다(문맥을 읽을 때, 곧 말한 시점에 이미 봤다). 맞으면 종류별로 처리하고
    같은 연산에서 질문을 지운다. 어긋나면 QuestionGone이고 아무것도 바꾸지 않는다."""
    session = w.session(session_id)
    asked = session.question
    kind = seen.question.kind if seen is not None and seen.question is not None else None
    if (asked is None or kind is None or asked.asked_by != seen.asked_by
            or _valid_question(w, asked, _active_trip(w, session_id), barge_in, session.mode_version,
                               check_time=False)[0] is None
            or value not in [c.value for c in asked.question.choices]):
        raise QuestionGone(kind, origin)
    question = asked.question
    handler = _answer_handler(question)
    if handler is None:  # 표에 없는 질문(목적지 보기 등)의 답은 받지 않는다
        raise ApiError(ErrorCode.INVALID_STATE, "이 질문 종류의 답은 아직 처리하지 않습니다", origin)
    result = handler(w, question, value, origin, barge_in and not touch, summarize)
    session = w.session(session_id)  # 종료가 모드를 바꿨을 수 있다
    session.question = None
    w.put_session(session)
    return result


def _answer_mode_switch(w: Work, question: PendingQuestion, value: str, origin: str, spoken_barge_in: bool,
                        summarize: Optional[SummaryFn]) -> Optional[TripSummary]:
    """모드를 나갈 때의 질문(mode_switch:)과 종료 재확인(end_confirm:). keep은 여행을 그대로, end는 종료."""
    record = _require_trip(w, question.target_id, origin)
    if value == MODE_SWITCH_KEEP:
        if is_leave_question(question):  # 종료 재확인(end_confirm)의 유지는 유지 표시를 켜지 않는다
            record.kept_on_leave = True
            w.put_trip(record)
        return None
    if spoken_barge_in:  # route가 말 턴의 끼어들기 종료를 재확인으로 바꾼다. 여기는 마지막 방어선
        raise QuestionGone(question.kind, origin)
    return _op_end_trip(w, record.trip.id, origin, summarize)


def _answer_direct(w: Work, question: PendingQuestion, value: str, origin: str, spoken_barge_in: bool,
                   summarize: Optional[SummaryFn]) -> None:
    """직행 확인(direct:, 명세 S12 "바로 돌아갈까요?"). direct·cancel 모두 아무것도 바꾸지 않는다: 확정 코스가 이미
    바로 귀가다(카페 변경안은 거절됐다). 일정·조건·승인 게이트를 부르지 않는다."""
    _require_trip(w, question.target_id, origin)
    return None


def _answer_rating(w: Work, question: PendingQuestion, value: str, origin: str, spoken_barge_in: bool,
                   summarize: Optional[SummaryFn]) -> None:
    """회고(rating:, 명세 S13). 끝난 여행에만 받고 답을 그 여행 기록에 저장만 한다(추천 가중은 하지 않는다).
    보기 값: again:<place_id>(또 가고 싶어요), good:<place_id>(좋았어요), skip(나중에 할게요)."""
    record = w.trip(question.target_id) if question.target_id else None
    if record is None or record.trip.status != "ended":
        raise QuestionGone(question.kind, origin)
    if value != RATING_SKIP:
        mark, _, place_id = value.partition(":")
        if mark not in RATING_MARKS or not place_id:  # 보기 값은 서버가 만들지만 저장 앞에서 한 번 더 막는다(again·good만 저장)
            raise QuestionGone(question.kind, origin)
        record.ratings[place_id] = mark
        w.put_trip(record)
    return None


AnswerHandler = Callable[[Work, PendingQuestion, str, str, bool, Optional[SummaryFn]], Optional[TripSummary]]
DIRECT_PREFIX, RATING_PREFIX = "direct:", "rating:"
END_RATING = "ack.end_trip.rating"  # "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"(app/rest.py와 같은 ID)
RATING_SKIP = "skip"
RATING_MARKS = ("again", "good")  # TripSummary.ratings 값(schemas.RatingMark와 같다: 시험이 맞춰 본다)
# 답 처리기 표(question_id 접두사, 질문 종류, 처리기). 닫힌 목록이다: 표에 없는 질문의 답은 INVALID_STATE.
# 처리기는 _op_decide·확정 일정을 부르지 않는다(확정 일정을 바꾸는 길은 승인 게이트 하나).
ANSWER_HANDLERS: Tuple[Tuple[str, str, AnswerHandler], ...] = (
    (LEAVE_PREFIX, "mode_switch", _answer_mode_switch),
    (END_CONFIRM_PREFIX, "mode_switch", _answer_mode_switch),
    (DIRECT_PREFIX, "other", _answer_direct),
    (RATING_PREFIX, "rating", _answer_rating),
)


def _answer_handler(question: PendingQuestion) -> Optional[AnswerHandler]:
    return next((h for prefix, kind, h in ANSWER_HANDLERS
                 if question.kind == kind and question.question_id.startswith(prefix)), None)


def direct_question(trip_id: str) -> PendingQuestion:
    """"바로 돌아갈까요?"(명세 S12). "응"은 direct(아무것도 바꾸지 않음)."""
    return PendingQuestion(question_id=DIRECT_PREFIX + trip_id, kind="other", target_id=trip_id,
                           options=["direct", "cancel"],
                           choices=[QuestionChoice(value="direct", label="직행 경로 확정"),
                                    QuestionChoice(value="cancel", label="취소")])


def rating_question(trip_id: str, itinerary: Optional[Itinerary]) -> Optional[PendingQuestion]:
    """여행 종료 뒤 회고 질문(명세 S13, TRAVEL_DEMO_FLOW=spec일 때만). 확정 코스에서 들른 곳마다 again·good 보기와
    skip. 들른 곳이 없거나 스위치가 꺼져 있으면 None(묻지 않는다: 확정 대본 흐름은 예전 그대로)."""
    if not scenario.spec_flow() or itinerary is None:
        return None
    seen = [s for s in itinerary.stops if s.visited]
    if not seen:
        return None
    choices = []
    for stop in seen:
        name = (course_speech.spoken_place_name(stop.place.name) if stop.place is not None and stop.place.name
                else stop.place_id)  # 부르는 이름("여미온 황리단길점" → "여미온"): 말 답 규칙이 이 이름을 읽는다
        choices += [QuestionChoice(value="again:" + stop.place_id, label=name + " 또 가고 싶어요"),
                    QuestionChoice(value="good:" + stop.place_id, label=name + " 좋았어요")]
    choices.append(QuestionChoice(value=RATING_SKIP, label="나중에 할게요"))
    return PendingQuestion(question_id=RATING_PREFIX + trip_id, kind="rating", target_id=trip_id,
                           options=[c.value for c in choices], choices=choices)


def _op_save_later(w: Work, trip_id: str, place_id: str, origin: str, name: Optional[str] = None) -> None:
    """"다음에 갈 곳"으로 남긴다(명세 S12). 같은 곳은 한 번만(재전송 멱등). 일정·조건은 바꾸지 않는다.
    name은 그때 문장에서 읽어 준 이름이다(TripSummary.later_places로 돌려준다. 처음 저장한 이름을 지킨다)."""
    record = _require_trip(w, trip_id, origin)
    if place_id not in record.later_place_ids:
        record.later_place_ids.append(place_id)
        if name:
            record.later_place_names[place_id] = name
        w.put_trip(record)


REST_LATER = "rest.later"            # 거절 + 다음에 갈 곳 저장 + "바로 돌아갈까요?"(app/rest.py와 같은 ID)
REST_LATER_NOQ = "rest.later.noq"    # 위 문장에서 질문을 실을 수 없을 때(다른 변경안이 열려 있음. 말·버튼 같은 규칙)


@dataclass(frozen=True)
class LaterPlan:
    """카페 변경안 거절의 결정 계획(명세 S12 "호숫가는 다음에 가자"·버튼 [다음에 갈게요]). 말과 버튼이 같은 계획을 쓴다:
    거절(승인 게이트) + 다음에 갈 곳 저장(_op_reject_later), 그리고 직행 확인 질문과 그 문장."""
    proposal_id: str
    trip_id: str
    place_id: str
    values: Dict[str, str]
    question: PendingQuestion
    template_id: str = REST_LATER
    template_without_question: str = REST_LATER_NOQ


def later_plan(proposal: Optional[ChangeProposal], decision: str) -> Optional[LaterPlan]:
    """이 결정이 "다음에 갈게요"인가: 명세 흐름(TRAVEL_DEMO_FLOW=spec)에서 열린 카페 변경안(detour가 있는 rest)을
    거절할 때만 계획을 낸다. 아니면 None(보통 결정 그대로). 말(pipeline._decision)과 버튼(Core.decide)이 이 함수 하나로
    정한다. 확정 일정은 바꾸지 않는다(거절은 확정 버전을 그대로 둔다)."""
    if (decision != "reject" or proposal is None or proposal.status != "open" or proposal.trigger != "rest"
            or proposal.detour is None or not scenario.spec_flow()):
        return None
    return LaterPlan(proposal_id=proposal.id, trip_id=proposal.trip_id, place_id=proposal.detour.place_id,
                     values={"place": proposal.detour.name or "카페"}, question=direct_question(proposal.trip_id))


def _op_reject_later(w: Work, plan: LaterPlan, request_id: str, base_version: int,
                     input_mode: str) -> DecisionResult:
    """거절(승인 게이트 _op_decide)과 다음에 갈 곳 저장을 한 반영에서 한다. 게이트가 거절하면(낡은 버전·닫힌 안 등)
    아무것도 저장하지 않는다(예외가 반영 전체를 되돌린다). 질문은 부르는 쪽이 건다(말: 턴 응답, 버튼: _ask_question)."""
    result = _op_decide(w, plan.proposal_id, request_id, base_version, "reject", input_mode)
    if not result.replayed:
        _op_save_later(w, plan.trip_id, plan.place_id, request_id, plan.values.get("place"))
    return result


def _set_trip(w: Work, record: TripRecord, **update: Any) -> None:
    record.trip = record.trip.model_copy(update=update)
    w.put_trip(record)


def _resolve(w: Work, proposal: ChangeProposal, status: str, origin: Optional[str],
             itinerary_version: Optional[int] = None, input_mode: Optional[str] = None,
             replaced_by: Optional[str] = None) -> ChangeProposal:
    proposal = proposal.model_copy(update={"status": status})
    w.put_proposal(proposal)
    record = w.trip(proposal.trip_id)
    data = {"trip_id": proposal.trip_id, "proposal_id": proposal.id, "status": status,
            "itinerary_version": itinerary_version, "input_mode": input_mode}
    if replaced_by is not None:  # 초안 고치기(서버 ⑦)로 닫혔다
        data["replaced_by"] = replaced_by
    w.publish(record.trip.session_id, "proposal.resolved", data, origin)
    return proposal


def _close_open_proposals(w: Work, trip_id: str, status: str, origin: Optional[str],
                          keep: Optional[str] = None) -> None:
    for proposal in w.proposals_for_trip(trip_id):
        if proposal.status == "open" and proposal.id != keep:
            _resolve(w, proposal, status, origin)


def changed_keys(sets: Sequence[TripConditionInput], removes: Sequence[str]) -> List[str]:
    return sorted({c.key for c in sets} | set(removes))


def apply_patch(ledger: ConditionLedger, sets: Sequence[TripConditionInput], removes: Sequence[str],
                now: datetime, due_now: Optional[datetime] = None) -> ConditionLedger:
    """조건 변경을 적용한 다음 원장(순수 함수). 입력을 바꾸지 않고, 같은 입력이면 같은 결과를 낸다.

    set·remove한 키는 지우고 set한 조건을 version = ledger.version + 1, updated_at = now로 뒤에 붙인다.
    시각 키(return_by·arrive_by)의 "HH:MM" 값은 due_now(없으면 now) 이후 처음 오는 그 시각을 due_at에 담는다(1.5.1.
    순서 검사는 이 값). due_now는 그 여행을 판단하는 시각(clock.trip_now: 시연 시계가 있으면 시연 시각)이고, now는
    기록 시각(updated_at)이다.
    날짜는 시각 값이 바뀔 때만 다시 정한다: 바꾸지 않은 조건, 그리고 같은 "HH:MM"으로 다시 쓴 조건(여유 margin_min·
    scope만 바꿈)은 이전 due_at을 그대로 옮긴다(정한 때의 날짜를 지킨다. 지난 도착 시각이 내일로 밀리지 않는다).
    버전 검사·저장·이벤트는 하지 않는다(_op_patch_conditions·TurnOps.patch_conditions 몫).
    """
    version = ledger.version + 1
    changed = set(changed_keys(sets, removes))
    kept = [c.model_copy(deep=True) for c in ledger.conditions if c.key not in changed]
    previous = {c.key: c for c in ledger.conditions}

    def due(c: TripConditionInput) -> Optional[datetime]:
        if c.key not in TIME_CONDITION_KEYS:
            return None
        old = previous.get(c.key)
        if old is not None and old.due_at is not None and old.value == c.value:
            return old.due_at  # 시각 값이 그대로면 날짜도 그대로
        return due_at(c.value, now if due_now is None else due_now)
    added = [TripCondition(**c.model_dump(), updated_at=now, version=version, due_at=due(c)) for c in sets]
    return ConditionLedger(trip_id=ledger.trip_id, version=version, conditions=kept + added)


def _store_ledger(w: Work, record: TripRecord, ledger: ConditionLedger, changed: Sequence[str],
                  origin: str) -> ConditionLedger:
    """다음 원장을 저장한다(다시 만들지 않는다. 깊은 복사본을 저장해 Projection의 원장과 저장소의 원장이
    같은 객체가 되지 않게 한다). 버전 검사는 부르는 쪽이 끝냈다."""
    record.ledger = ledger.model_copy(deep=True)
    _set_trip(w, record, condition_version=ledger.version)
    # 조건이 바뀌면 열린 변경안은 모두 stale(승인 규칙). 그래서 열린 변경안은 늘 현재 조건 버전과 같다.
    _close_open_proposals(w, record.trip.id, "stale", origin)
    w.publish(record.trip.session_id, "condition.updated",
              {"ledger": record.ledger, "changed_keys": list(changed)}, origin)
    return record.ledger


def _check_values(sets: Sequence[TripConditionInput], origin: Optional[str]) -> None:
    """값의 뜻을 아는 M4가 조건 값을 거른다(분위기 목록 등. 틀리면 VALIDATION_ERROR). 음성과 버튼이 같이 부른다.
    M4의 선택 함수라 없으면(stub) 검사하지 않는다."""
    check = getattr(stubs.load("m4"), "check_conditions", None)
    if check is not None:
        check(sets, origin)


def _check_times(ledger: ConditionLedger, sets: Sequence[TripConditionInput], origin: Optional[str],
                 trip_now: Optional[datetime] = None) -> None:
    """시각 키(return_by·arrive_by) 검사. 음성(TurnOps.patch_conditions)과 버튼(REST PATCH)이 같이 부른다.
    - 원장에는 두 자리 24시간 "HH:MM"만 들어간다("3:00"·"오후 3시"는 VALIDATION_ERROR). 음성은 파이프라인이
      app.times.resolve로 먼저 바꾼다. "제한 없음"(value 없음 + stated_unlimited)은 받는다.
    - 이번 변경에 시각 키가 있고 다음 원장에 둘 다 있으면 귀가 시각이 도착 시각 이후에 와야 한다(VALIDATION_ERROR).
      날짜 없는 시각은 정한 때 이후 처음 오는 그 시각이고, 그 날짜(due_at)로 비교한다(app.times.ledger_order_violation):
      도착 22:00, 귀가 01:00은 자정을 넘긴 정상 순서. 도착 시각이 지난 뒤에도 귀가 시각을 바꿀 수 있다.
      "정한 때"와 "지금"은 그 여행을 판단하는 시각이다(clock.trip_now: 시연 시계가 있으면 시연 시각).
      시각 키를 바꾸지 않는 변경은 순서를 보지 않는다(시간이 흘러 기존 두 값의 순서가 뒤집혀도 다른 조건 변경은 막지 않는다)."""
    for condition in sets:
        unlimited = condition.value is None and condition.stated_unlimited
        if condition.key in TIME_CONDITION_KEYS and not unlimited and not is_hhmm(condition.value):
            raise ApiError(ErrorCode.VALIDATION_ERROR,
                           condition.key + ' 값은 두 자리 24시간 "HH:MM"이어야 합니다(예: "15:00")', origin)
    touched = any(condition.key in TIME_CONDITION_KEYS for condition in sets)
    if touched and ledger_order_violation(ledger.conditions,
                                          clock.trip_now(ledger.trip_id) if trip_now is None else trip_now):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "귀가 시각(return_by)은 도착 시각(arrive_by)보다 늦어야 합니다",
                       origin)


def _same(current: Any, new: TripConditionInput) -> bool:
    return (current is not None and current.value == new.value and current.scope == new.scope
            and current.stated_unlimited == new.stated_unlimited and current.margin_min == new.margin_min)


def stored_value(key: str, value: Any) -> Any:
    """원장에 저장할 모양(1.5.3). mood 목록은 중복을 빼고 MOOD_VALUES 순서로(모르는 값은 뒤에, 검사는 M4가 한다),
    1개짜리 목록은 문자열로 둔다. 그래서 버튼 1개 선택(["food"])과 말한 답("food")이 같은 원장이 되고, 순서만 다른
    재전송은 같은 값이라 버전을 올리지 않는다. 빈 목록은 VALIDATION_ERROR(부르는 쪽이 origin을 붙인다)."""
    if key != "mood" or not isinstance(value, list):
        return value
    if not value or not all(isinstance(v, str) for v in value):
        raise ValueError("mood 목록은 문자열 1개 이상이어야 합니다")
    order = {v: i for i, v in enumerate(MOOD_VALUES)}
    unique = sorted(dict.fromkeys(value), key=lambda v: order.get(v, len(order)))
    return unique[0] if len(unique) == 1 else unique


def canonical_sets(sets: Sequence[TripConditionInput], origin: Optional[str]) -> List[TripConditionInput]:
    """음성과 버튼이 같이 쓰는 저장 모양(stored_value). 값이 그대로면 같은 객체를 돌려준다."""
    out = []
    for c in sets:
        try:
            value = stored_value(c.key, c.value)
        except ValueError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc), origin) from exc
        out.append(c if value is c.value else c.model_copy(update={"value": value}))
    return out


def effective_change(ledger: ConditionLedger, sets: Sequence[TripConditionInput],
                     removes: Sequence[str], origin: Optional[str] = None
                     ) -> Tuple[List[TripConditionInput], List[str]]:
    """실제로 바뀌는 것만 남긴다: 같은 값을 다시 설정, 없는 키 삭제는 뺀다. 값은 저장 모양(canonical_sets)으로 비교한다."""
    sets = canonical_sets(sets, origin)
    current = {c.key: c for c in ledger.conditions}
    set_keys = {c.key for c in sets}
    return ([c for c in sets if not _same(current.get(c.key), c)],
            [k for k in removes if k in current and k not in set_keys])


def _op_patch_conditions(w: Work, trip_id: str, base_version: int, sets: Sequence[TripConditionInput],
                         removes: Sequence[str], origin: str) -> ConditionLedger:
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    if base_version != record.ledger.version:
        raise _stale(origin, record.ledger.version, "조건 원장")
    sets, removes = effective_change(record.ledger, sets, removes, origin)
    if not sets and not removes:
        return record.ledger  # 바뀌는 것이 없다: 버전·변경안·후보 목록·이벤트 모두 그대로(음성 경로와 같은 기준)
    _check_values(sets, origin)
    trip_now = clock.trip_now(record.trip.id)  # 날짜를 정하는 "지금"과 순서 검사의 "지금"을 같게(시연 시계)
    ledger = apply_patch(record.ledger, sets, removes, clock.now(), trip_now)
    _check_times(ledger, sets, origin, trip_now)
    return _store_ledger(w, record, ledger, changed_keys(sets, removes), origin)


def pick_destination(found: Sequence[dict], query: Optional[str]) -> Optional[Destination]:
    """후보에서 저장할 1곳. 1곳이면 그곳, 여러 곳이면 이름이 정확히 같은(공백 무시) 1곳. 정할 수 없으면 None."""
    if len(found) > 1:
        said = "".join((query or "").split()).lower()
        found = [d for d in found if "".join(d["name"].split()).lower() == said]
    return Destination.model_validate(found[0]) if len(found) == 1 else None


def _op_set_destination(w: Work, trip_id: str, base_version: int, destination: Destination,
                        sets: Sequence[TripConditionInput], origin: str, removes: Sequence[str] = (),
                        source: str = "touch") -> ConditionLedger:
    """목적지와 함께 말한(보낸) 조건을 원장에 한 번에 반영한다. 조건 PATCH와 같은 연산이라 버전 검사,
    열린 변경안 닫기, 후보 목록 무효화가 같다. sets에 destination 키가 있으면 확정한 목적지가 대신한다."""
    stored = TripConditionInput(key="destination", value=destination.model_dump(mode="json", exclude_none=True),
                                scope="trip", source=source)
    others = [c for c in sets if c.key != "destination"]
    return _op_patch_conditions(w, trip_id, base_version, [*others, stored],
                                [k for k in removes if k != "destination"], origin)


def shape_candidates(candidates: Sequence[Candidate]) -> Tuple[List[Candidate], Optional[List[str]], bool]:
    """(남길 후보, 주제 제목 목록, shortage). 계산이 낸 목록에 상한을 걸고 rank를 목록 전체 1..n으로 다시 매기는
    곳은 여기 한 곳이다(카드 번호 약속: 번호 선택·코스 만들기가 쓰는 번호 = 목록에 놓인 순서). 지어내거나 순서를 바꾸지 않는다.

    - 주제 없는 목록(theme가 모두 비어 있음, 목적지 흐름): 앞에서 MAX_CANDIDATES(5)곳. themes는 None, 모자라면 shortage.
    - 주제 목록(theme가 하나라도 있음): 주제는 처음 나온 순서로 MAX_THEMED_CANDIDATES // MAX_CANDIDATES_PER_THEME(4)개까지,
      주제마다 MAX_CANDIDATES_PER_THEME(4)곳까지. 같은 장소는 처음 한 번만 남기고 theme가 빈 후보는 뺀다.
      같은 주제끼리 모아(주제 순서 → 주제 안 순서) 번호를 매긴다. shortage는 주제가 4개보다 적거나 덜 찬 주제가 있을 때다.
    """
    if not any(c.theme for c in candidates):
        kept = list(candidates[:MAX_CANDIDATES])
        return _renumbered(kept), None, len(kept) < MAX_CANDIDATES
    max_themes = MAX_THEMED_CANDIDATES // MAX_CANDIDATES_PER_THEME
    themes: List[str] = []
    counts: Dict[str, int] = {}
    seen: set = set()
    kept = []
    for c in candidates:
        if not c.theme or c.place_id in seen:
            continue
        if c.theme not in themes:
            if len(themes) >= max_themes:
                continue
            themes.append(c.theme)
        if counts.get(c.theme, 0) >= MAX_CANDIDATES_PER_THEME:
            continue
        counts[c.theme] = counts.get(c.theme, 0) + 1
        seen.add(c.place_id)
        kept.append(c)
    kept.sort(key=lambda c: themes.index(c.theme))  # 같은 주제끼리 모은다(안정 정렬이라 주제 안 순서는 그대로)
    shortage = len(themes) < max_themes or any(n < MAX_CANDIDATES_PER_THEME for n in counts.values())
    return _renumbered(kept), themes, shortage


def _renumbered(candidates: Sequence[Candidate]) -> List[Candidate]:
    return [c.model_copy(update={"rank": rank}) for rank, c in enumerate(candidates, start=1)]


def _op_set_candidates(w: Work, trip_id: str, condition_version: int, candidates: Sequence[Candidate],
                       origin: str, publish: bool) -> RecommendResponse:
    """condition_version은 계산이 읽은 원장 버전. 그사이 원장이 바뀌었으면 반영하지 않는다."""
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    if condition_version != record.ledger.version:
        raise _stale(origin, record.ledger.version, "조건 원장")
    list_version = (record.trip.list_version or 0) + 1
    kept, themes, shortage = shape_candidates(candidates)
    ranked = [c.model_copy(update={"list_version": list_version}) for c in kept]
    response = RecommendResponse(list_version=list_version, condition_version=condition_version,
                                 candidates=ranked, shortage=shortage, themes=themes,
                                 course_pick=course_pick(ranked))
    record.candidates = ranked
    record.candidates_condition_version = condition_version  # 이 목록을 계산한 조건 원장 버전
    _set_trip(w, record, list_version=list_version)
    if publish:  # 음성 턴으로 만든 목록은 WS로 알린다. REST는 응답으로 받는다
        w.publish(record.trip.session_id, "candidates.ready",
                  {**response.model_dump(), "trip_id": trip_id}, origin)
    return response


def course_pick(candidates: Sequence[Candidate]) -> List[str]:
    """서버가 골라 두는 코스 후보(1.5.3, RecommendResponse.course_pick). 정하는 곳은 여기 한 곳이다(추천 응답과
    "코스 만들어 줘" 규칙의 문맥이 같이 쓴다). 조건 위반(violated)이 하나라도 있는 후보는 빼고, 취향 점수가 높은
    순(같으면 rank 순)으로 MAX_COURSE_PICK곳까지. 모자라면 있는 만큼, 없으면 빈 목록이다. 무작위로 채우지 않는다."""
    fit = [c for c in candidates if not any(check.state == "violated" for check in c.checks)]
    return [c.id for c in sorted(fit, key=lambda c: (-c.taste.score, c.rank))[:MAX_COURSE_PICK]]


def list_matches_ledger(record: TripRecord) -> bool:
    """지금 후보 목록이 지금 조건 원장으로 계산한 것인가. 조건만 바뀐 뒤(REST 조건 변경, 계산 실패,
    확정 일정이 있어 다시 추천하지 않은 경우)의 옛 목록은 번호 선택·코스 초안에 쓰지 않는다."""
    return record.candidates_condition_version == record.ledger.version


def _require_list_matches_ledger(record: TripRecord, origin: Optional[str]) -> None:
    """current_version은 목록 버전 검사의 STALE_VERSION과 같은 종류(지금 후보 목록 버전)로 싣는다.
    조건 원장 버전을 실으면 화면이 그 값을 list_version으로 다시 보내 목록 검사에 걸리고, 그 응답의 목록 버전으로
    다시 보내 이 검사에 걸려 두 값 사이를 오가며 계속 거절된다. 같은 값이 돌아오면 추천을 다시 받아야 한다는 뜻이다."""
    if not list_matches_ledger(record):
        raise ApiError(ErrorCode.STALE_VERSION, "후보 목록이 지금 조건과 다릅니다. 추천을 다시 받아 주세요",
                       origin, current_version=record.trip.list_version or 0)


def _violations(proposed: Itinerary, extra: Sequence[ConditionCheck]) -> List[ConditionCheck]:
    """M6가 proposed.checks의 violated를 직접 뽑는다. 계산 쪽이 빠뜨려도 위반이 숨지 않는다."""
    found = [c for c in proposed.checks if c.state == "violated"]
    keys = {c.key for c in found}
    return found + [c for c in extra if c.key not in keys]


def new_trip_id() -> str:
    return "trip-" + uuid.uuid4().hex


def new_proposal_id() -> str:
    return "proposal-" + uuid.uuid4().hex


def _open_proposal(w: Work, record: TripRecord, origin: str, trigger: str, reason: str,
                   proposed: Itinerary, diff: Any = None, violations: Sequence[ConditionCheck] = (),
                   proposal_id: Optional[str] = None, situation_version: Optional[int] = None,
                   via_options: Optional[Sequence[Any]] = None,
                   announce: Optional[Callable[[ChangeProposal, TripRecord], Optional[TurnReply]]] = None,
                   detour: Optional[Any] = None, advisories: Any = NOT_ADVISED) -> ChangeProposal:
    """situation_version은 계산을 시작할 때 읽은 값. 그 뒤에 상황이 들어왔으면 낡은 판정이라 열지 않는다.
    announce가 있으면 연 변경안을 읽어 주는 한 줄을 proposal.open의 announce로 싣는다(턴 없는 경로만).
    via_options는 사용자 초안의 경유 후보(서버 ⑦). None이면 계산하지 않은 것이다.
    detour는 이 변경안이 더한 경유지의 시간 내역(1.6, M5 값). 사용자 초안(trigger user)에는 승인 전 안내
    (advisories, 1.6)를 싣는다(안내는 게이트 조건이 아니다). 안내는 날씨를 읽으므로 잠금 밖 엔진 단계에서
    advise_outside로 만들어 넘긴다. 넘기지 않은 옛 호출만 여기서 _advise를 부른다(잠금 안, 경고 로그)."""
    trip = record.trip
    if record.situation_pending or (situation_version is not None and situation_version != record.situation_version):
        raise ApiError(ErrorCode.STALE_VERSION, "상황이 바뀌었습니다. 다시 만들어 주세요", origin,
                       current_version=trip.itinerary_version)
    # condition_version은 계산이 읽은 버전 그대로 싣고 현재와 비교한다(덮어쓰지 않는다).
    if proposed.condition_version != record.ledger.version:
        raise _stale(origin, record.ledger.version, "조건 원장")
    proposed = proposed.model_copy(update={
        "id": trip.itinerary_id, "version": trip.itinerary_version + 1, "status": "draft",
    })
    proposal = ChangeProposal(
        id=proposal_id or new_proposal_id(),
        trip_id=trip.id,
        itinerary_id=trip.itinerary_id,
        created_by_request_id=origin,
        base_version=trip.itinerary_version,
        condition_version=proposed.condition_version,
        trigger=trigger,
        reason=reason,
        diff={} if diff is None else diff,
        violations=_violations(proposed, violations),
        proposed=proposed,
        status="open",
        via_options=None if via_options is None else list(via_options),
        detour=None if detour is None else ViaOption.model_validate(detour),
        advisories=_advisories_for(trigger, proposed, record.ledger, advisories),
    )
    w.put_proposal(proposal)
    said = announce(proposal, record) if announce is not None else None
    if said is not None:  # 서버 TTS: 캐시에 없으면 만들기를 시작만 한다(GET이 최대 3.5초 기다림, 못 받으면 단말 TTS)
        said.speech_id = _speech_or_none(said.text)
    w.publish(trip.session_id, "proposal.open", {"trip_id": trip.id, "proposal": proposal, "announce": said}, origin)
    return proposal


def _advise(proposed: Itinerary, ledger: ConditionLedger) -> Optional[List[Advisory]]:
    """승인 전 안내(계약 1.6 advisories). M5에 안내 함수가 있으면(진짜 M5: planner/demo_advice.py) 부르고, 없거나
    실패하면 안내 없음이다(변경안은 그대로 연다). 비 자료가 없는 지역 파일이면 빈 목록 → None."""
    advise = getattr(stubs.load("m5"), "advisories", None)
    if advise is None:
        return None
    try:
        found = [Advisory.model_validate(a) for a in advise(proposed, ledger)]
    except Exception:  # 안내는 덧붙이는 값이다: 실패해도 변경안을 막지 않는다
        log.warning("승인 전 안내를 만들지 못했습니다", exc_info=True)
        return None
    return found or None


def _has_advice() -> bool:
    return getattr(stubs.load("m5"), "advisories", None) is not None


def _advisories_for(trigger: str, proposed: Itinerary, ledger: ConditionLedger, given: Any) -> Optional[List[Advisory]]:
    """반영(잠금 안)에서 싣는 안내. 사용자 초안만 싣는다. 엔진 단계에서 만든 값(given)을 그대로 쓰고, 만들지 않은
    호출이면(NOT_ADVISED) 예전처럼 여기서 만든다(안내 함수가 있으면 잠금 안에서 날씨를 읽으므로 경고를 남긴다)."""
    if trigger != "user":
        return None
    if given is not NOT_ADVISED:
        return None if given is None else list(given)
    if _has_advice():
        log.warning("승인 전 안내를 반영 잠금 안에서 만듭니다(엔진 단계에서 advise_outside로 넘겨야 합니다)")
    return _advise(proposed, ledger)


ADVISE_MIN_S = 0.05  # 남은 시간이 이보다 적으면 안내를 부르지 않는다(안내 없음, 변경안은 연다)


async def advise_outside(proposed: Itinerary, ledger: ConditionLedger, timeout_s: float) -> Optional[List[Advisory]]:
    """승인 전 안내(1.6 advisories)를 잠금 밖 엔진 단계에서 만든다(엔진 전용 풀, 제한 시간 timeout_s). 안내는 날씨를
    읽으므로(실제 날씨 API를 붙이면 외부 호출) 반영 잠금 안에서 부르지 않는다. ledger는 계산에 쓴 원장이다: 반영은
    proposed.condition_version이 지금 원장 버전과 같을 때만 열므로 잠금 안에서 부르던 때와 같은 원장이다.
    안내 함수가 없으면(stub) 부르지 않고 None. 실패는 _advise가 None으로 바꾸고, 시간 초과·시간 부족도 None이다
    (안내는 덧붙이는 값이라 변경안을 막지 않는다)."""
    if not _has_advice():
        return None
    if timeout_s < ADVISE_MIN_S:
        log.warning("남은 시간이 모자라 승인 전 안내를 만들지 않았습니다(%.2f초)", timeout_s)
        return None
    try:
        return await call_engine(_advise, proposed, ledger, timeout_s=timeout_s)
    except asyncio.TimeoutError:
        log.warning("승인 전 안내 계산 시간 초과(%.2f초): 안내 없이 엽니다", timeout_s)
        return None


def _op_open_itinerary(w: Work, trip_id: str, list_version: Optional[int], candidate_ids: Sequence[str],
                       proposed: Itinerary, origin: str, proposal_id: Optional[str] = None,
                       situation_version: Optional[int] = None, via_options: Optional[Sequence[Any]] = None,
                       announce: Optional[Callable[[ChangeProposal, TripRecord], Optional[TurnReply]]] = None,
                       advisories: Any = NOT_ADVISED) -> ChangeProposal:
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    current = record.trip.list_version
    if current is None or list_version != current:
        raise _stale(origin, current or 0, "후보 목록")
    _require_list_matches_ledger(record, origin)
    _stops(record, candidate_ids, origin)
    return _open_proposal(w, record, origin, "user", "코스 초안", proposed, proposal_id=proposal_id,
                          situation_version=situation_version, via_options=via_options, announce=announce,
                          advisories=advisories)


def course_preview_announce(proposal: ChangeProposal, record: TripRecord) -> Optional[TurnReply]:
    """화면의 코스 미리보기(POST /v1/itineraries)로 연 초안을 읽어 주는 한 줄(확정 시연 대본 05, app/course_speech.py).
    문장 값은 초안(M5 값)과 지금 후보 목록의 찜 표시로만 만든다. 들어갈 것이 없으면 None."""
    found = course_speech.preview(proposal, course_speech.saved_place_ids(record.candidates))
    if found is None:
        return None
    template_id, values = found
    text = " ".join([templates.render(template_id, values)] + [a.text for a in proposal.advisories or ()])
    return TurnReply(template_id=template_id, values=values, text=text)


def pick_limit(ledger: ConditionLedger) -> int:
    """코스 초안에 고를 수 있는 곳 수(1.5.3). 방문지는 MAX_STOPS곳 이하이다(출발지·귀가는 세지 않는다).
    목적지가 있으면 한 자리를 비워 3곳까지 고른다. 서버가 목적지를 붙이지는 않는다."""
    has_destination = any(c.key == "destination" for c in ledger.conditions)
    return MAX_STOPS - (1 if has_destination else 0)


def _stops(record: TripRecord, candidate_ids: Sequence[str], origin: Optional[str]) -> List[str]:
    """고른 후보 → 방문지 place_id. 버튼(POST /v1/itineraries)과 음성 번호 선택이 같이 쓴다."""
    by_id = {c.id: c for c in record.candidates}
    unknown = [c for c in candidate_ids if c not in by_id]
    if unknown or not candidate_ids:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "현재 후보 목록에 없는 후보: " + ", ".join(unknown), origin)
    limit = pick_limit(record.ledger)
    if len(candidate_ids) > limit:
        why = "목적지를 빼고 %d곳까지" % limit if limit < MAX_STOPS else "%d곳까지" % limit
        raise ApiError(ErrorCode.VALIDATION_ERROR,
                       "고른 곳이 너무 많아요. 코스에는 %s 담을 수 있어요." % why, origin)
    return [by_id[c].place_id for c in candidate_ids]


def _revert_target(record: TripRecord, base_version: int, target_version: Optional[int],
                   origin: Optional[str]) -> Itinerary:
    current = record.trip.itinerary_version
    if base_version != current:
        raise _stale(origin, current, "일정")
    target = target_version if target_version is not None else current - 1
    if current == 0 or target == current or target not in record.itineraries:
        raise ApiError(ErrorCode.INVALID_STATE, "되돌릴 확정 일정이 없습니다", origin)
    return record.itineraries[target]


def _op_open_revert(w: Work, trip_id: str, base_version: int, target_version: Optional[int],
                    draft: Dict[str, Any], origin: str,
                    situation_version: Optional[int] = None) -> ChangeProposal:
    """draft는 M5 replan의 ProposalDraft(proposed, reason, diff, violations)."""
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    _revert_target(record, base_version, target_version, origin)
    proposed = Itinerary.model_validate(draft["proposed"])
    return _open_proposal(w, record, origin, "revert", draft.get("reason") or "되돌리기", proposed,
                          draft.get("diff"), [ConditionCheck.model_validate(v) for v in draft.get("violations", [])],
                          situation_version=situation_version)


# --- 코스 초안 고치기(서버 ⑦, 계약 1.5) ---------------------------------------------------------
# 변경안은 고치지 않는다: 옛 초안을 stale로 닫고(replaced_by = 새 초안) 새 초안을 연다. 새 초안도 만든 그대로만
# 승인된다(승인 게이트는 그대로). 계산은 planner/revise.py(M5)가 하고, 버튼과 음성이 아래 같은 연산을 쓴다.
REVISE_REASON = "코스 초안 고치기"
CONFIRM_COURSE_QUESTION = "ask.confirm_course"  # app/pipeline.py CONFIRM_COURSE와 같은 값(core는 pipeline을 부르지 않는다)
VIA_MAX = 2  # 사용자 초안에 싣는 경유 후보 수(⑦ 지시. 계약 설명은 최대 3곳)
ENGINE_MIN_VIA_S = 0.1  # 남은 시간이 이보다 적으면 경유 후보를 부르지 않는다


def _revise_target(w: Work, proposal_id: str, base_version: int, op: str,
                   origin: Optional[str]) -> Tuple[ChangeProposal, TripRecord]:
    """고칠 수 있는 초안인가. 열린 사용자 초안(상황 변경안은 더하기·빼기만, editable)이고, 확정 버전이 다르면 다른 연산과 같은 STALE_VERSION."""
    old = w.proposal(proposal_id)
    if old is None:
        raise ApiError(ErrorCode.NOT_FOUND, "변경안이 없습니다", origin)
    record = _require_trip(w, old.trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    if old.status != "open":
        raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "열려 있지 않은 변경안입니다", origin)
    if not editable(old.trigger, op):
        raise ApiError(ErrorCode.INVALID_STATE, "코스 초안만 고칠 수 있습니다", origin)
    current = record.trip.itinerary_version
    if base_version != current:
        raise _stale(origin, current, "일정")
    if old.base_version != current or old.condition_version != record.ledger.version:
        raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "무효가 된 변경안입니다", origin)  # 방어 분기(열린 초안은 늘 같다)
    if op == "add_stop" and len(old.proposed.stops) >= MAX_STOPS:
        raise ApiError(ErrorCode.INVALID_STATE, "방문지는 %d곳까지입니다" % MAX_STOPS, origin)
    return old, record


def _op_open_revise(w: Work, proposal_id: str, base_version: int, op: str, draft: Dict[str, Any],
                    via_options: Sequence[Any], origin: str, ask: bool, new_id: Optional[str] = None,
                    situation_version: Optional[int] = None, advisories: Any = NOT_ADVISED) -> ChangeProposal:
    """draft는 m5.revise_draft의 ProposalDraft. 새 초안을 열고 옛 초안을 stale(replaced_by)로 닫는다. 옛 초안의 승인 질문은
    치운다. ask면(버튼) 새 초안의 승인 질문을 건다. 음성은 응답의 질문(Plan)이 건다."""
    old, record = _revise_target(w, proposal_id, base_version, op, origin)
    new = _open_proposal(w, record, origin, "user", draft.get("reason") or REVISE_REASON,
                         Itinerary.model_validate(draft["proposed"]), draft.get("diff"),
                         [ConditionCheck.model_validate(v) for v in draft.get("violations", [])],
                         proposal_id=new_id, situation_version=situation_version, via_options=via_options,
                         advisories=advisories)
    _resolve(w, old, "stale", origin, replaced_by=new.id)
    session_id = record.trip.session_id
    _dismiss_question(w, session_id, old.id)
    if ask:
        _ask_question(w, session_id, PendingQuestion(question_id=CONFIRM_COURSE_QUESTION, kind="approve_proposal",
                                                     proposal_id=new.id), asked_by=origin, spoken_by=None)
    return new


async def _via_options(via: Optional[ViaFn], proposed: Itinerary, snapshot: ConditionLedger,
                       deadline: float) -> List[ViaOption]:
    """초안의 경유 후보(최대 2곳). 남은 시간 안에서만 부르고, 실패·시간 초과면 빈 목록이다(초안은 그대로 연다)."""
    left = deadline - time.monotonic()
    if via is None or left < ENGINE_MIN_VIA_S:
        return []
    try:
        found = await call_engine(via, proposed, snapshot, timeout_s=left)
        return [ViaOption.model_validate(o) for o in found][:VIA_MAX]
    except asyncio.TimeoutError:
        log.warning("경유 후보 계산 시간 초과(%.2f초): 경유 후보 없이 엽니다", left)
    except ApiError as error:
        log.warning("경유 후보 계산 실패(%s): 경유 후보 없이 엽니다", error.code.value)
    return []


def _order_target(proposed: Itinerary, op: str, place_id: Optional[str], rank: Optional[int], name: Optional[str],
                  to_rank: Optional[int], origin: Optional[str]) -> Optional[str]:
    """move·fastest(1.6) 계산 전 검사. move면 옮길 곳의 place_id(place_id, rank = 남은 방문지 순번, 말한 이름 중 하나),
    fastest면 None. 남은 방문지가 둘 미만이면 INVALID_STATE, 곳·자리가 남은 방문지에 없으면 VALIDATION_ERROR."""
    left = [s for s in proposed.stops if not s.visited]
    if len(left) < 2:
        raise ApiError(ErrorCode.INVALID_STATE, "순서를 바꿀 방문지가 둘 이상 있어야 합니다", origin)
    if op != "move":
        return None
    if to_rank is None or not 1 <= to_rank <= len(left):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "옮길 자리가 남은 방문지 범위 밖입니다", origin)
    if place_id is not None:
        if place_id not in [s.place_id for s in left]:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "남은 방문지에 없는 곳입니다", origin)
        return place_id
    if rank is not None:
        if rank > len(left):
            raise ApiError(ErrorCode.VALIDATION_ERROR, "그 번호의 방문지는 없습니다", origin)
        return left[rank - 1].place_id
    said = "".join((name or "").split())
    found = [s for s in left if said and s.place is not None and s.place.name
             and (said in "".join(s.place.name.split()) or "".join(s.place.name.split()) in said)]
    if len(found) != 1:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "옮길 곳을 정할 수 없습니다", origin)
    return found[0].place_id


def _remove_target(proposed: Itinerary, place_id: Optional[str], rank: Optional[int], name: Optional[str],
                   origin: Optional[str]) -> str:
    """remove_stop(계약 1.5) 계산 전 검사: 뺄 곳의 place_id. place_id, rank(초안 stops 순번, 1부터), 말한 이름 중 하나로
    남은 방문지(들르지 않은 곳)에서 찾는다. 셋 다 없으면 INVALID_STATE(계약: 409), 남은 방문지가 하나뿐이어도 INVALID_STATE,
    찾지 못하거나 이름이 여러 곳에 맞거나 이미 들른 곳이면 VALIDATION_ERROR."""
    left = [s for s in proposed.stops if not s.visited]
    if place_id is None and rank is None and not (name or "").strip():
        raise ApiError(ErrorCode.INVALID_STATE, "뺄 곳을 정해 주세요", origin)
    if len(left) < 2:
        raise ApiError(ErrorCode.INVALID_STATE, "남은 방문지가 하나뿐이라 뺄 수 없습니다", origin)
    if place_id is not None:
        found = [s for s in left if s.place_id == place_id]
    elif rank is not None:
        found = [proposed.stops[rank - 1]] if rank <= len(proposed.stops) else []
        found = [s for s in found if not s.visited]
    else:
        said = "".join(name.split())
        found = [s for s in left if s.place is not None and s.place.name
                 and (said in "".join(s.place.name.split()) or "".join(s.place.name.split()) in said)]
    if len(found) != 1:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "뺄 곳을 정할 수 없습니다", origin)
    return found[0].place_id


def _pick_via(options: Sequence[ViaOption], place_id: Optional[str], rank: Optional[int], name: Optional[str],
              origin: Optional[str]) -> ViaOption:
    """더할 곳. place_id 또는 rank(경유 후보 순번, 1부터), 말한 이름. 없으면 첫 후보."""
    if place_id is not None:
        found = [o for o in options if o.place_id == place_id]
        if found:
            return found[0]
        raise ApiError(ErrorCode.VALIDATION_ERROR, "경유 후보에 없는 곳입니다", origin)
    if rank is not None:
        if rank <= len(options):
            return options[rank - 1]
        raise ApiError(ErrorCode.VALIDATION_ERROR, "그 번호의 경유 후보는 없습니다", origin)
    if name:
        said = "".join(name.split())
        found = [o for o in options if o.name and (said in "".join(o.name.split()) or "".join(o.name.split()) in said)]
        if len(found) != 1:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "경유 후보에서 그 곳을 찾지 못했습니다", origin)
        return found[0]
    if not options:
        raise ApiError(ErrorCode.INVALID_STATE, "더할 경유 후보가 없습니다", origin)
    return options[0]


async def compute_revision(revise: ReviseFn, via: Optional[ViaFn], op: str, old: ChangeProposal,
                           snapshot: ConditionLedger, timeout_s: float, origin: str, place_id: Optional[str] = None,
                           rank: Optional[int] = None, name: Optional[str] = None, to_rank: Optional[int] = None
                           ) -> Tuple[Dict[str, Any], List[ViaOption], Optional[ViaOption], Optional[List[Advisory]]]:
    """(m5.revise_draft 결과, 새 초안의 경유 후보, 더한 곳, 새 초안의 승인 전 안내). 잠금 밖 계산(버튼·음성 공통).
    한 제한 시간 안에서 경유 후보 (add_stop인데 초안에 없거나 비었으면 다시 찾는다) → 고치기 → 새 초안의 안내
    (advise_outside) → 새 초안의 경유 후보 순서로 부른다.
    고치기가 실패하면 ApiError(시간 초과는 INTERNAL)이고 아무것도 쓰지 않았다.
    1.6 move·fastest는 남은 방문지가 둘 이상이어야 하고(INVALID_STATE), move는 옮길 곳(place_id·rank·이름)과 to_rank를
    남은 방문지에서 찾는다(없으면 VALIDATION_ERROR). to_rank는 move일 때만 M5에 키워드로 넘긴다(기존 호출 모양 그대로)."""
    deadline = time.monotonic() + timeout_s
    chosen = None
    target: Optional[str] = None
    if op == "add_stop":
        options = old.via_options or await _via_options(via, old.proposed, snapshot, deadline)
        chosen = _pick_via(options, place_id, rank, name, origin)
        target = chosen.place_id
    elif op in ("move", "fastest"):
        target = _order_target(old.proposed, op, place_id, rank, name, to_rank, origin)
    elif op == "remove_stop":
        target = _remove_target(old.proposed, place_id, rank, name, origin)
    fn = functools.partial(revise, to_rank=to_rank) if op == "move" else revise
    draft = await _rest_engine(fn, op, old.proposed, snapshot, target,
                               timeout_s=max(0.0, deadline - time.monotonic()), request_id=origin)
    proposed = Itinerary.model_validate(draft["proposed"])
    advice = await advise_outside(proposed, snapshot, deadline - time.monotonic())
    return draft, await _via_options(via, proposed, snapshot, deadline), chosen, advice


def _op_open_situation(w: Work, trip_id: str, base_version: int, kind: str, draft: Dict[str, Any],
                       origin: str, proposal_id: Optional[str] = None, situation_version: Optional[int] = None,
                       announce: Optional[Callable[[ChangeProposal, TripRecord], Optional[TurnReply]]] = None,
                       via_options: Optional[Sequence[Any]] = None) -> ChangeProposal:
    """상황(비·지연·영업시간·휴식) 변경안. draft는 M5 replan의 ProposalDraft이고, base_version은 계산이 읽은
    확정 버전이다. draft의 detour(명세 카페, planner/demo_rest.py)는 그대로 싣는다. 말로 연 휴식 변경안(명세 S10)은
    proposal_id(응답 질문이 가리킬 ID)와 읽은 situation_version을 넘긴다."""
    record = _require_trip(w, trip_id, origin)
    if base_version != record.trip.itinerary_version:
        raise _stale(origin, record.trip.itinerary_version, "일정")
    return _open_proposal(w, record, origin, kind, draft.get("reason") or "상황 변경",
                          Itinerary.model_validate(draft["proposed"]), draft.get("diff"),
                          [ConditionCheck.model_validate(v) for v in draft.get("violations", [])],
                          proposal_id=proposal_id, situation_version=situation_version, announce=announce,
                          via_options=via_options, detour=draft.get("detour"))


# 주입으로 연 카페 안의 announce. 주입은 질문을 걸지 않으므로 두 문장 모두 묻지 않는다(PR #116 후속 A)
REST_OFFER_ANNOUNCE = "rest.offer.announce"  # 대기 값 없는 주입(kind=rest): 들르면 귀가 예정만 말한다
REST_WAIT_CHANGED = "rest.wait_changed"  # 대기 분이 바뀐 새 안(명세 S11, 주입 rest wait_min): 대기 분과 귀가 예정


def rest_reply(proposal: ChangeProposal, wait_changed: bool) -> Optional[TurnReply]:
    """주입으로 연 카페 변경안(detour가 있는 rest)의 announce 한 줄. 값은 변경안의 M5 값(detour·귀가 예정)만 쓴다.
    주입은 세션 질문을 걸지 않으므로 문장도 묻지 않는다(말로 연 안의 질문 문장은 app/rest.py). detour가 없으면 None."""
    detour = proposal.detour
    if detour is None:
        return None
    template_id = REST_WAIT_CHANGED if wait_changed else REST_OFFER_ANNOUNCE
    values = {"place": detour.name or "카페", "wait": str(detour.wait_min or 0),
              "eta": course_speech.clock_label(proposal.proposed.return_eta)}
    return TurnReply(template_id=template_id, values=values, text=templates.render(template_id, values))


def _op_apply_situation(w: Work, record: TripRecord, origin: str) -> None:
    """상황이 반영됐다: 계산 중 표시를 풀고, 그 전에 계산한 변경안을 닫고 이후에 열리지 않게 한다."""
    record.situation_version += 1
    record.situation_pending = False
    w.put_trip(record)
    _close_open_proposals(w, record.trip.id, "stale", origin)


def _op_retime(w: Work, record: TripRecord, version: int, retimed: Optional[Dict[str, Any]], origin: str,
               keep_dwell_from_new: bool = False) -> None:
    """시연 시계를 옮긴 뒤(1.6 kind=clock) 확정본의 시각만 바꾼다: 같은 버전, 같은 방문지·순서, 방문 표시는 저장된 값
    그대로. 계획 변경이 아니라 ETA 갱신이라 승인 게이트를 거치지 않는다(버전을 올리지 않는다). 계산이 읽은 확정 버전이
    지금과 다르거나 방문지가 다르면 아무것도 하지 않는다.

    M5 결과는 통째로 받지 않는다: 저장된 확정본에 시각 칸(방문지별 arrive·depart, return_eta)과 checks,
    condition_version만 옮겨 담는다. 장소·순서·머무름·버전·상태·방문 표시·route_ref는 저장된 값 그대로다.
    예외: 방문지 대기 증가(keep_dwell_from_new)는 늘어난 머무는 시간을 새 값으로 받는다. 안 그러면 다음에 시각을 다시 매길 때
    저장된 옛 머무름으로 계산해 늘어난 대기가 귀가 예정에서 사라진다."""
    if retimed is None or record.trip.status != "active" or record.trip.itinerary_version != version:
        return
    stored = record.itineraries.get(version)
    new = Itinerary.model_validate(retimed)
    if stored is None or [s.place_id for s in new.stops] != [s.place_id for s in stored.stops]:
        return
    new = stored.model_copy(update={
        "stops": [old.model_copy(update={"arrive": stop.arrive, "depart": stop.depart,
                                         **({"dwell": stop.dwell} if keep_dwell_from_new else {})})
                  for stop, old in zip(new.stops, stored.stops)],
        "return_eta": new.return_eta, "checks": new.checks, "condition_version": new.condition_version})
    record.itineraries[version] = new
    w.put_trip(record)
    w.publish(record.trip.session_id, "itinerary.updated", {"trip_id": record.trip.id, "itinerary": new}, origin)


def _has_course(record: Optional[TripRecord]) -> bool:
    return record is not None and record.trip.status == "active" and record.trip.itinerary_version > 0


def _takes_situation(w: Work, record: Optional[TripRecord]) -> bool:
    """상황 주입을 받을 여행인가: 진행 중이고 확정 코스가 있으며 세션이 여행 모드다."""
    return _has_course(record) and w.session(record.trip.session_id).mode == "travel"


def _op_decide(w: Work, proposal_id: str, request_id: str, base_version: int, decision: str,
               input_mode: str, itinerary_id: Optional[str] = None) -> DecisionResult:
    """승인 게이트. 음성·터치 같은 검사. moving·input_mode로 분기하지 않는다(대상 정하기는 app/approval.py).
    멱등(같은 request_id)은 래퍼가 먼저 본다. 실패 경로는 쓰지 않는다."""
    proposal = w.proposal(proposal_id)
    if proposal is None or (itinerary_id is not None and proposal.itinerary_id != itinerary_id):
        raise ApiError(ErrorCode.NOT_FOUND, "변경안이 없습니다", request_id)

    # 다른 request_id, 이미 결정된 변경안: 같은 결정이면 같은 결과
    if proposal.status in ("approved", "rejected"):
        done = w.idempotent("decision:" + proposal_id)
        if done is not None and DECISION_STATUS.get(decision) == proposal.status:
            return done.result.model_copy(update={"replayed": True})
        raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "이미 처리된 변경안입니다", request_id)
    if proposal.status != "open":
        raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "열려 있지 않은 변경안입니다", request_id)

    record = _require_trip(w, proposal.trip_id, request_id)
    if decision == "approve" and record.situation_pending:
        raise ApiError(ErrorCode.INVALID_STATE, "상황을 반영하는 중입니다. 잠시 뒤 다시 확인해 주세요", request_id)
    # 승인 게이트가 세션 모드를 직접 본다: 여행 모드 밖에서는 승인·거절·보류 모두 받지 않는다(질문이 남아 있어도).
    _require_travel(w, record.trip.session_id, request_id)
    current = record.trip.itinerary_version
    # 열린 변경안은 늘 현재 버전과 같다(조건 변경·승인이 그 순간 stale로 돌린다). 다르면 방어 분기: 쓰지 않는다.
    if proposal.base_version != current or proposal.condition_version != record.ledger.version:
        raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "무효가 된 변경안입니다", request_id)
    # 요청이 본 버전이 낡았다(R-15: 승인 직전 다른 요청으로 확정 버전이 바뀜). 같은 변경안으로 다시 시도할 수 있다.
    if base_version != current:
        raise _stale(request_id, current, "일정")

    if decision == "hold":
        _dismiss_question(w, record.trip.session_id, proposal.id)
        result = DecisionResult(proposal=proposal)
    elif decision == "reject":
        result = DecisionResult(proposal=_resolve(w, proposal, "rejected", request_id, input_mode=input_mode))
    else:
        itinerary = proposal.proposed.model_copy(update={"status": "confirmed"})
        record.itineraries[itinerary.version] = itinerary
        _set_trip(w, record, itinerary_version=itinerary.version)
        # 같은 확정 버전을 기반으로 한 다른 변경안은 더 이상 승인될 수 없다.
        _close_open_proposals(w, record.trip.id, "stale", request_id, keep=proposal.id)
        w.publish(record.trip.session_id, "itinerary.updated",
                  {"trip_id": record.trip.id, "itinerary": itinerary}, request_id)
        approved = _resolve(w, proposal, "approved", request_id, itinerary.version, input_mode)
        result = DecisionResult(proposal=approved, itinerary=itinerary)
    if decision in DECISION_STATUS:
        w.put_idempotent("decision:" + proposal_id, Idempotent(decision, result))
    return result


def _drop_answered_question(w: Work, trip_id: str, keys: Sequence[str]) -> None:
    """화면이 조건을 저장해(REST PATCH·목적지 확정) 답한 음성 질문을 지운다(1.5.3). 걸린 질문이 저장한 키를 묻는
    condition_value(준비 질문 포함)이거나, 목적지를 저장했는데 목적지를 묻는 질문이면 지운다. 다른 질문은 그대로다.
    지운 뒤 그 질문에 늦게 온 말·버튼은 질문 없이 처리되고(clarify.question_gone 등), 화면은 추천을 다시 부른다."""
    record = w.trip(trip_id)
    if record is None:
        return
    session = w.session(record.trip.session_id)
    asked = session.question.question if session.question is not None else None
    if asked is None:
        return
    if (asked.kind == "condition_value" and asked.condition_key in keys) or \
            (asked.kind == "destination" and "destination" in keys):
        session.question = None
        w.put_session(session)


def _dismiss_question(w: Work, session_id: str, proposal_id: str) -> None:
    """보류한 변경안을 묻고 있던 질문을 지운다. 변경안은 열려 있어 열림 검사로는 걸러지지 않는다.
    (승인·거절·stale·cancelled는 변경안이 닫혀 _valid_question이 버린다.)"""
    session = w.session(session_id)
    if session.question is not None and session.question.question.proposal_id == proposal_id:
        session.question = None
        w.put_session(session)


def _op_end_trip(w: Work, trip_id: str, origin: str, summarize: SummaryFn) -> TripSummary:
    """종료 규칙(schemas.TripEnd). 이미 끝난 여행이면 처음 요약을 replayed=true로.
    trip 조건 만료·visit_record 생성은 아직 없다(요약은 summarize가 만든다)."""
    record = _require_trip(w, trip_id, origin, active=False)
    if record.trip.status != "active":
        done = w.idempotent("end:" + trip_id)
        # 이미 끝난 여행을 다른 요청으로 다시 끝내면 처음 요약에 지금의 다음에 갈 곳·회고 답을 싣는다(회고는 종료 뒤에 온다)
        return _with_choices(done.result.model_copy(update={"replayed": True}), record)
    _set_trip(w, record, status="ended", ended_at=clock.now())
    if w.session(record.trip.session_id).mode == "travel":
        _set_mode(w, record.trip.session_id, "daily", origin)  # 여행을 끝내면 일상으로(care는 그대로 둔다)
    _close_open_proposals(w, trip_id, "cancelled", origin)
    # 처리 중인 턴을 취소한다. 종료를 말한 턴(같은 request_id) 자신은 두고 결과를 반영하게 한다.
    for turn in w.turns_for_session(record.trip.session_id):
        if turn.turn.state == "processing" and turn.turn.request_id != origin:
            _cancel(w, turn.turn.id, "new_request", origin)
    summary = summarize(record.trip).model_copy(update={"trip": record.trip, "replayed": False})
    visits = _visits(record) if scenario.spec_flow() else None
    if visits is not None:  # 명세 시연: 고정 요약 대신 확정 코스에서 실제로 들른 곳(화면 "오늘 들른 곳")
        summary = summary.model_copy(update={"visits": visits})
    w.put_idempotent("end:" + trip_id, Idempotent(origin, summary))
    return _with_choices(summary, record)


def _with_choices(summary: TripSummary, record: TripRecord) -> TripSummary:
    """요약에 "다음에 갈 곳"(이름)과 회고 답을 지금 값으로 싣는다(계약 1.6.3, 화면 표시용. 추천·일정에는 쓰지 않는다).
    이름을 모르면(옛 저장) 장소 ID를 그대로 쓴다. 저장 기록이 바뀌지 않게 복사해서 싣는다."""
    return summary.model_copy(update={
        "later_places": [record.later_place_names.get(p) or p for p in record.later_place_ids],
        "ratings": dict(record.ratings)})


def _visits(record: TripRecord) -> List[VisitSummary]:
    """확정 코스에서 들른 곳(visited)을 코스 순서로. 시각은 확정 일정의 도착·출발 예정(실제 도착 기록은 없다).
    memory_id는 visit_record 기억이 아직 없어 이 방문을 가리키는 이름만 둔다("visit-<여행ID>-<순번>")."""
    itinerary = record.itineraries.get(record.trip.itinerary_version)
    if itinerary is None:
        return []
    return [VisitSummary(place_id=s.place_id, arrive=s.arrive, depart=s.depart,
                         memory_id="visit-%s-%d" % (record.trip.id, i))
            for i, s in enumerate(itinerary.stops, 1) if s.visited and s.arrive and s.depart]


def _op_depart(w: Work, trip_id: str, base_version: Optional[int], origin: str) -> Trip:
    """다음 목적지로 출발(버튼·음성 공통). 확정 일정의 progress.stop_index 방문지를 visited로 남기고 stop_index를 1 올린다
    (at_stop은 늘 false, 일정 버전은 올리지 않는다). 마지막 방문지 뒤는 stop_index == len(stops).
    확정 일정이 없거나 더 갈 곳이 없으면 INVALID_STATE, base_version을 넣었는데 다르면 STALE_VERSION.
    엔진 문맥(visited_ids·position)은 검사를 모두 마친 뒤 마지막에 갱신한다. 멱등(같은 request_id)은 래퍼가 먼저 본다."""
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    version = record.trip.itinerary_version
    if not _has_course(record):
        raise ApiError(ErrorCode.INVALID_STATE, "확정한 일정이 없어 출발할 수 없습니다", origin)
    if base_version is not None and base_version != version:
        raise _stale(origin, version, "일정")
    itinerary = record.itineraries[version]
    index = record.trip.progress.stop_index if record.trip.progress else 0
    if index >= len(itinerary.stops):
        raise ApiError(ErrorCode.INVALID_STATE, "더 갈 방문지가 없습니다", origin)
    place_id = itinerary.stops[index].place_id
    record.itineraries[version] = itinerary.model_copy(update={"stops": [
        stop.model_copy(update={"visited": True}) if i == index else stop for i, stop in enumerate(itinerary.stops)]})
    _set_trip(w, record, progress=TripProgress(stop_index=index + 1, at_stop=False))
    drive.record_visit(trip_id, place_id)
    return w.trip(trip_id).trip


def _cancel(w: Work, turn_id: str, reason: str, origin: Optional[str]) -> Optional[Turn]:
    record = w.turn(turn_id)
    if record is None:
        w.put_tombstone(turn_id, reason)  # 뒤늦은 생성 요청은 TURN_CANCELLED
        return None
    if record.turn.state not in LIVE_TURN_STATES:
        return record.turn  # 이미 cancelled·failed면 그대로(멱등)
    # 결과 반영 뒤(speaking)의 취소는 음성만 멈춘 것이다. 반영된 변경안 등은 건드리지 않는다(레이스 A).
    record.turn = record.turn.model_copy(update={"state": "cancelled"})
    record.cancel_reason = reason
    w.put_turn(record)
    _publish_turn(w, record.turn, origin or record.turn.request_id)
    return record.turn


def _publish_turn(w: Work, turn: Turn, request_id: Optional[str], **data: Any) -> None:
    w.publish(turn.session_id, "turn.state", {"turn_id": turn.id, "state": turn.state, **data}, request_id)


# ---------------------------------------------------------------------------
# 턴 결과
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Basis:
    """턴 처리를 시작할 때 읽은 버전(레이스 D). 반영 때 이 값을 base_version으로 쓴다."""

    trip_id: str
    condition_version: int
    list_version: Optional[int]
    itinerary_version: int
    ledger: ConditionLedger
    situation_version: int = 0  # 읽은 뒤 상황이 들어왔으면 계산한 변경안을 열지 않는다

    def project(self, sets: Sequence[TripConditionInput], removes: Sequence[str], *,
                now: datetime, due_now: Optional[datetime] = None) -> "Projection":
        """조건 변경을 반영했을 때의 원장(잠금 밖, 저장하지 않는다). 계산은 projection.ledger로 하고,
        반영은 commit_turn 안에서 ops.patch_conditions(projection)으로 이 원장을 그대로 저장한다.

        now는 부르는 쪽이 준다(파이프라인은 TurnContext.now: turn_context가 잠금 안에서 한 번 읽은 시각).
        그래서 route는 시계를 읽지 않는 순수 함수로 남는다. due_now는 시각 조건의 날짜(due_at)를 정하는 기준
        (TurnContext.trip_now, 시연 시계). 없으면 now."""
        if self.ledger.version != self.condition_version:
            raise ValueError("basis의 원장과 조건 버전이 다릅니다")
        ledger = apply_patch(self.ledger, sets, removes, now, due_now)
        return Projection(tuple(sets), tuple(removes), ledger)


@dataclass(frozen=True)
class Projection:
    """basis 원장에 조건 변경을 적용한 결과. ledger.version == basis.condition_version + 1.

    잠금 밖에서 만들고 저장하지 않는다. 계산(④)과 반영(⑥)이 같은 원장(updated_at까지)을 쓰게 한다.
    """

    sets: Tuple[TripConditionInput, ...]
    removes: Tuple[str, ...]
    ledger: ConditionLedger

    @property
    def base_version(self) -> int:
        return self.ledger.version - 1

    @property
    def changed_keys(self) -> List[str]:
        return changed_keys(self.sets, self.removes)


PENDING_QUESTION_TTL_S = 60.0  # 직전 질문의 유효 시간(처음 물은 때부터, 단조 시계). 되묻기는 연장하지 않는다

# 질문 종류별 유효 조건. proposal: proposal_id가 있고 그 변경안이 열려 있음,
# trip: 물은 때의 여행이 지금 진행 중 여행과 같음, list: 물은 때의 후보 목록 버전이 지금과 같음,
# conditions: 물은 때의 조건 원장 버전이 지금과 같음(보기 장소가 그 조건으로 찾은 것이라).
# 모든 질문 공통: 마지막으로 실은 턴이 취소되지 않았고(speaking 중 취소 포함) 처음 물은 지 TTL 이내.
# 질문은 세션 상태(SessionRecord.question)에 한 개만 있고, 물은 때의 값은 store.SessionQuestion이 가진다.
# 표에 없는 종류는 ("trip",)으로 본다.
# mode: 물은 때의 세션 모드(mode_version)가 지금과 같음(모드가 바뀌면 이전 질문은 버린다). 모든 종류에 붙는다.
QUESTION_RULES: Dict[str, Tuple[str, ...]] = {
    "approve_proposal": ("proposal", "trip", "mode"),
    "more_candidates": ("trip", "list", "mode"),
    "keep_attrs": ("trip", "list", "mode"),
    "destination_choice": ("trip", "conditions", "mode"),  # question_id는 "destination_choice:<turn_id>"(계약 1.4)
    "destination": ("trip", "mode"),
    "condition_value": ("trip", "mode"),
    "memory_scope": ("mode",),
    "other": ("trip", "mode"),
    "mode_switch": ("trip", "mode"),   # target_id = 여행 ID. 그 여행이 끝났거나 모드가 바뀌면(돌아와도) 버린다
    "place_confirm": ("trip", "mode"),
    "rating": ("mode",),  # 1.6: 회고는 여행 종료 뒤에 묻는다. target_id = 끝난 여행 ID(진행 중 여행과 비교하지 않는다)
}


# 보기 버튼(터치 턴: choice + 같은 observed.question_id)만 유효 시간을 보지 않는 질문(question_id 접두사, 종류).
# 답이 확정 일정·조건·승인 게이트를 건드리지 않는 질문만 둔다(처리기 _answer_direct·_answer_rating: 직행 확인은 아무것도
# 바꾸지 않고, 회고는 끝난 여행에 저장만 한다). 발표에서 설명하느라 1분이 넘어도 화면 버튼이 죽지 않게 한다.
# 승인 질문(approve_proposal)·mode_switch(나가기·종료 재확인)·준비 보기(조건을 바꾼다)는 넣지 않는다: 60초 그대로다.
# 말로 한 답과 세션 상태(GET 세션·mode.changed)의 질문은 60초 그대로다("응" 한마디를 늦게 다른 뜻으로 읽지 않게).
# 유효 시간 말고 다른 조건(이 턴이 본 그 질문, 끊김, 여행·모드 버전 등 QUESTION_RULES)은 그대로 본다.
TOUCH_UNTIMED: Tuple[Tuple[str, str], ...] = ((DIRECT_PREFIX, "other"), (RATING_PREFIX, "rating"))


def _touch_untimed(asked: Optional[SessionQuestion], record: TurnRecord) -> bool:
    """이 턴이 걸린 질문의 보기 버튼이고(choice가 있고 observed.question_id가 그 질문), 그 질문이 TOUCH_UNTIMED인가."""
    if asked is None or record.choice is None:
        return False
    question = asked.question
    return (record.observed.question_id == question.question_id
            and any(question.kind == kind and question.question_id.startswith(prefix)
                    for prefix, kind in TOUCH_UNTIMED))


def _same_question(a: Optional[PendingQuestion], b: Optional[PendingQuestion]) -> bool:
    """같은 질문을 다시 묻는가. question_id만으로는 부족하다(승인 질문은 변경안이 달라도 ID가 같다).
    승인 질문은 (종류, 변경안)이 같으면 같은 질문이다: "이대로 확정할까요?"(ask.approve_proposal)와
    "이 코스로 확정할까요?"(ask.confirm_course)는 문장만 다르고 같은 변경안의 승인을 묻는다."""
    if a is None or b is None:
        return False
    if a.kind == b.kind == "approve_proposal":
        return a.proposal_id == b.proposal_id
    key = ("question_id", "kind", "proposal_id", "target_id", "condition_key")
    return all(getattr(a, k) == getattr(b, k) for k in key)


def _valid_question(w: "Work", asked: Optional[SessionQuestion], trip: Optional[TripRecord],
                    barge_in: bool = False, mode_version: Optional[int] = None, check_time: bool = True
                    ) -> Tuple[Optional[PendingQuestion], Optional[str], bool]:
    """세션 질문이 지금 상태에서 아직 유효하면 (질문, None, 끊김), 아니면 (None, 버린 이유, False).
    질문이 처음부터 없으면 (None, None, False).

    끊긴 질문(마지막으로 실은 턴이 말하는 중 취소됨)은 끊은 그 턴, 곧 barge_in=true인 지금 턴에게만 유효하다.
    그 밖의 턴에게는 버린다. 끊김 표시는 파이프라인이 응답에 질문을 다시 실을지 정할 때 쓴다.
    check_time=False는 유효 시간을 보지 않는다(답 연산: 시간은 문맥을 읽을 때 이미 봤다)."""
    if asked is None:
        return None, None, False
    question = asked.question
    spoken = w.turn(asked.spoken_by) if asked.spoken_by else None
    interrupted = spoken is not None and spoken.turn.state == "cancelled"
    if interrupted and not barge_in:
        return None, "turn_cancelled", False
    if check_time and clock.monotonic() - asked.asked_at > PENDING_QUESTION_TTL_S:
        return None, "expired", False
    rules = QUESTION_RULES.get(question.kind, ("trip", "mode"))
    if "proposal" in rules:
        if question.proposal_id is None:
            return None, "no_target", False
        target = w.proposal(question.proposal_id)
        if target is None or target.status != "open":
            return None, "proposal_closed", False  # 화면에서 먼저 처리했거나 stale·cancelled
    if "trip" in rules and (trip is None or asked.trip_id != trip.trip.id):
        return None, "other_trip", False
    if "list" in rules and (trip is None or asked.list_version != trip.trip.list_version):
        return None, "list_changed", False
    if "conditions" in rules and (trip is None or asked.condition_version != trip.ledger.version):
        return None, "condition_version_changed", False
    if "mode" in rules and mode_version is not None and asked.mode_version != mode_version:
        return None, "mode_changed", False  # 모드가 바뀌었다(다시 돌아와도 mode_version이 올랐으므로 되살아나지 않는다)
    return question, None, interrupted


@dataclass(frozen=True)
class SeenQuestion:
    """턴이 시작할 때(turn_context) 세션에 걸려 있던 질문. 유효하지 않았으면 question은 None이다.

    턴의 반영은 자기가 본 질문 인스턴스(asked_by)만 유지하거나 지울 수 있다. 못 본 질문(그사이 다른 경로가 건
    질문)은 이 턴이 새 질문을 물어 교체할 때만 바뀐다. 아무것도 걸려 있지 않았으면 SeenQuestion 자체가 None."""

    asked_by: str
    question: Optional[PendingQuestion]  # 이 턴에게 유효했던 질문(끊긴 질문 포함). 무효였으면 None


# 반영할 응답의 질문을 어떻게 다룰지(파이프라인이 Plan.pending_question으로 정해 넘긴다. 모양 비교로 추측하지 않는다).
KEEP_QUESTION = "keep"  # 본 질문을 그대로 실었다(되묻기·사과·처리 불가)
ASK_QUESTION = "ask"    # 질문을 물었다(같은 대상을 다시 묻는 재확인 포함)
NO_QUESTION = "none"


def _stamp(w: "Work", session_id: str, question: PendingQuestion, asked_by: str, spoken_by: Optional[str],
           asked_at: float, mode_version: int) -> SessionQuestion:
    """질문을 거는 값 하나(물은 때의 여행·목록·조건 버전과 모드 버전은 지금 값으로)."""
    trip = _active_trip(w, session_id)
    return SessionQuestion(question, asked_by, asked_at, spoken_by, trip.trip.id if trip else None,
                           trip.trip.list_version if trip else None, trip.ledger.version if trip else None,
                           mode_version)


def _ask_question(w: "Work", session_id: str, question: PendingQuestion, *, asked_by: str,
                  spoken_by: Optional[str]) -> SessionQuestion:
    """턴 없이 질문을 건다(버튼 모드 변경의 mode_switch 등). 턴 경로는 commit_turn이 같은 _stamp로 건다.
    asked_by는 요청 ID, spoken_by는 None(말한 턴이 없으니 끊길 수도 없다)."""
    session = w.session(session_id)
    session.question = _stamp(w, session_id, question, asked_by, spoken_by, clock.monotonic(), session.mode_version)
    w.put_session(session)
    _mark_asked_on_leave(w, question)
    return session.question


def _question_after(w: "Work", record: TurnRecord, asks: Optional[PendingQuestion], action: str,
                    seen: Optional[SeenQuestion], current: Optional[SessionQuestion], seen_still_valid: bool,
                    mode_version: int) -> Tuple[Optional[SessionQuestion], Optional[str], bool]:
    """(반영 뒤 세션 질문, 갈래 TurnRecord.question_outcome, 응답에서 질문을 뺄지).

    current는 지금(apply 뒤) 세션 질문, seen_still_valid는 apply 전 상태에서 current가 이 턴이 본 그 인스턴스이고
    아직 유효했는지. 질문을 실을 때는 반영 뒤 상태로 한 번 더 유효한지 본다(이 턴의 apply가 조건·목록을 바꿨으면
    유지한 질문은 다음 턴에서 버려진다: 그런 질문은 응답에서 뺀다)."""
    mine = current is not None and seen is not None and current.asked_by == seen.asked_by
    untouched = None if mine else current  # 못 본 질문은 교체할 때만 바뀐다
    if asks is None or action == NO_QUESTION:
        return untouched, None, asks is not None
    session_id = record.turn.session_id
    trip = _active_trip(w, session_id)  # apply가 바꾼 뒤의 여행·후보·조건 버전
    if action == KEEP_QUESTION:
        if not (mine and seen_still_valid):
            return untouched, "keep_dropped", True  # 그사이 만료·교체·삭제·무효: 되살리지 않는다
        # 유지: 처음 물은 시각·물은 때의 버전 그대로. 마지막으로 실은 턴만 이 턴으로(끊김 판정용)
        candidate = SessionQuestion(asks, current.asked_by, current.asked_at, record.turn.id, current.trip_id,
                                    current.list_version, current.condition_version, current.mode_version)
        outcome, dropped = "keep", "keep_dropped"
    else:
        if mine and seen_still_valid and _same_question(asks, current.question):
            # 아직 유효한 같은 질문을 다시 묻는다: 처음 물은 시각만 이어받는다(되묻기가 시간을 늘리지 않는다)
            candidate = _stamp(w, session_id, asks, current.asked_by, record.turn.id, current.asked_at, mode_version)
            outcome = "reask"
        else:
            candidate = _stamp(w, session_id, asks, record.turn.id, record.turn.id, record.applied_at, mode_version)
            outcome = "new"
        dropped = "ask_dropped"
    if _valid_question(w, candidate, trip, record.barge_in, mode_version,
                       check_time=not _touch_untimed(candidate, record))[0] is None:
        return untouched, dropped, True  # 반영 뒤 이미 죽은 질문은 싣지 않는다
    return candidate, outcome, False


def _closed_reason(w: "Work", proposal_id: Optional[str]) -> Optional[str]:
    """닫힌 변경안의 까닭. stale은 조건 변경(_store_ledger)과 다른 변경안 승인(_close_open_proposals keep=)에서
    모두 생기므로, 변경안의 condition_version이 그 여행의 지금 조건 원장 버전과 다를 때만 조건 변경으로 본다."""
    proposal = w.proposal(proposal_id) if proposal_id else None
    if proposal is None or proposal.status != "stale":
        return None
    record = w.trip(proposal.trip_id)
    if record is not None and proposal.condition_version != record.ledger.version:
        return "conditions_changed"
    return None


@dataclass(frozen=True)
class TurnContext:
    """대화 파이프라인이 턴 처리를 시작할 때 한 번의 잠금으로 읽는 값(core.turn_context).

    여행이 없으면 trip·basis가 None이다(진행 중 여행이 없으면 start_travel만 받는다)."""

    turn: Turn
    observed: Observed
    barge_in: bool
    t_utterance_end: Any
    accepted_at: Optional[float]
    trip: Optional[Trip]
    basis: Optional[Basis]
    open_proposals: List[ChangeProposal]
    candidates: List[Candidate]
    pending_question: Optional[PendingQuestion]
    dropped_question: Optional[str] = None  # 직전 질문을 버렸으면 그 이유(QUESTION_RULES·_valid_question)
    question_interrupted: bool = False      # 직전 질문이 이 턴의 끼어들기로 끊긴 질문인가(이 턴에게만 유효)
    now: Optional[datetime] = None          # turn_context가 잠금 안에서 한 번 읽은 clock.now(). 조건의 updated_at
    # 말한 시각의 오전·오후와 도착·귀가 순서를 정하는 기준(clock.trip_now: 시연 시계가 있으면 시연 시각). 읽지 못하면
    # None이고, 그때는 시각을 짐작하지 않고 되묻는다. 기록 시각(now)과 나눈다.
    trip_now: Optional[datetime] = None
    list_condition_version: Optional[int] = None  # 지금 후보 목록을 계산한 조건 원장 버전(목록이 없으면 None)
    itinerary_version: int = 0              # 확정 일정 버전(0이면 확정본 없음)
    # 직전 질문을 proposal_closed로 버렸을 때 닫힌 까닭. "conditions_changed"면 그 변경안이 stale이고
    # 변경안의 condition_version이 지금 조건 원장 버전과 다르다(조건 변경으로 닫힘). 그 밖(다른 변경안 승인으로
    # stale, 화면에서 결정, 여행 종료)은 None. 까닭은 상태가 아니라 버전으로 판정한다.
    dropped_reason: Optional[str] = None
    mode: str = "travel"                    # 지금 세션 모드(turn_context가 잠금 안에서 읽는다)
    # 이 턴이 시작할 때 세션에 걸려 있던 질문(유효했으면 그 질문, 아니면 question=None). 파이프라인이
    # commit_turn(seen=)에 그대로 넘긴다. 질문이 걸려 있지 않았으면 None.
    seen_question: Optional[SeenQuestion] = None
    # observed.ui_actions에서 카탈로그에 없어 버린 이름 수(1.5). observed는 걸러낸 뒤의 값만 담는다
    # (걸러내기 전 글자는 문맥·LLM·로그에 쓰지 않는다).
    ui_actions_dropped: int = 0
    choice: Optional[str] = None            # 보기 버튼으로 고른 값(TurnCreate.choice). 있으면 M2 없이 answer로 처리
    trip_kept: bool = False                 # 진행 중 여행에 모드를 나갈 때의 질문을 이미 했는가(무응답·유지 포함)
    dropped_kind: Optional[str] = None      # 직전 질문을 버렸으면 그 질문의 종류(버린 질문에 답한 말의 문장 고르기)
    itinerary: Optional[Itinerary] = None   # 지금 확정 일정(없으면 None). 명세 카페 계산·직행 확인·회고 질문이 읽는다

    def understand_context(self) -> UnderstandContext:
        """M2 understand()에 넘기는 읽기 전용 스냅샷."""
        return UnderstandContext(
            session_id=self.turn.session_id,
            trip_id=self.trip.id if self.trip else None,
            conditions=list(self.basis.ledger.conditions) if self.basis else [],
            open_proposals=[ProposalSummary(id=p.id, trigger=p.trigger, reason=p.reason)
                            for p in self.open_proposals],
            candidate_ids=[c.id for c in self.candidates],
            course_pick=course_pick(self.candidates),
            tts_active=self.barge_in,
            pending_question=self.pending_question,
            mode=self.mode,
        )


def _read_trip_now(trip_id: Optional[str]) -> Optional[datetime]:
    try:
        return clock.trip_now(trip_id)
    except ApiError as error:  # TRAVEL_SIM_START가 잘못됨 등. 시각이 없는 말은 그대로 처리한다
        log.warning("여행 시각을 읽지 못해 말한 시각은 되묻습니다: %s", error.message)
        return None


@dataclass
class TurnOps:
    """commit_turn 안에서만 쓰는 내부 연산 묶음. origin은 턴의 request_id, 버전은 Basis에서 시작한다."""

    w: Work
    turn: Turn
    basis: Optional[Basis]  # 진행 중 여행이 없는 턴(여행 시작·모드 변경)은 None. 여행 연산은 basis가 있어야 한다
    versions: Dict[str, Optional[int]] = field(default_factory=dict)
    barge_in: bool = False  # 이 턴이 끼어들기였는가(답 연산의 끊긴 질문 판정·종료 방어)
    touch: bool = False     # 보기 버튼 터치 턴인가(끼어들기 종료 재확인을 적용하지 않는다)

    def __post_init__(self) -> None:
        if self.basis is not None:
            self.versions = {"condition": self.basis.condition_version, "list": self.basis.list_version,
                             "itinerary": self.basis.itinerary_version}

    @property
    def origin(self) -> str:
        return self.turn.request_id

    def set_mode(self, mode: str, trip_id: Optional[str] = None) -> ModeChangeResult:
        """모드를 바꾼다(여행 시작 포함). 버튼 PUT /v1/sessions/{id}/mode와 같은 연산. trip_id는 새 여행의 미리 정한 ID."""
        return _op_set_mode(self.w, self.turn.session_id, mode, self.origin, trip_id=trip_id)

    def patch_conditions(self, projection: Projection) -> ConditionLedger:
        """projection.ledger를 저장한다(다시 만들지 않으므로 updated_at도 계산 때와 같다).

        지금 원장 버전이 basis의 조건 버전이고 projection도 그 버전에서 만든 것일 때만 저장한다.
        그사이 다른 요청이 원장을 바꿨으면 STALE_VERSION. 이 턴에서 이미 바꿨으면 INTERNAL(코드 잘못).
        """
        if projection.ledger.trip_id != self.basis.trip_id:
            raise ApiError(ErrorCode.INVALID_STATE, "다른 여행의 조건 변경입니다", self.origin)
        if self.versions["condition"] != self.basis.condition_version:
            # 한 턴의 조건 변경은 projection 하나로 한 번만 한다. 두 번째는 경로(route) 코드의 잘못이다.
            log.error("turn %s: 한 턴에서 조건을 두 번 반영하려 했습니다", self.turn.id)
            raise ApiError(ErrorCode.INTERNAL, "한 턴에서 조건을 두 번 바꿀 수 없습니다", self.origin)
        record = _require_trip(self.w, self.basis.trip_id, self.origin)
        _require_travel(self.w, record.trip.session_id, self.origin)
        current = record.ledger.version
        if current != self.basis.condition_version or projection.base_version != current:
            raise _stale(self.origin, current, "조건 원장")
        _check_values(projection.sets, self.origin)
        _check_times(projection.ledger, projection.sets, self.origin)
        ledger = _store_ledger(self.w, record, projection.ledger, projection.changed_keys, self.origin)
        self.versions["condition"] = ledger.version
        return ledger

    def set_destination(self, destination: Destination, sets: Sequence[TripConditionInput],
                        removes: Sequence[str]) -> ConditionLedger:
        """말한 목적지와 조건을 한 번에 저장한다. 그사이 원장이 바뀌었으면 STALE_VERSION."""
        ledger = _op_set_destination(self.w, self.basis.trip_id, self.versions["condition"], destination, sets,
                                     self.origin, removes=removes, source="utterance")
        self.versions["condition"] = ledger.version
        return ledger

    def set_candidates(self, candidates: Sequence[Candidate], condition_version: int) -> RecommendResponse:
        """condition_version은 후보를 계산한 원장의 버전(조건을 바꾼 턴이면 projection.ledger.version).
        지금 원장 버전과 다르면 STALE_VERSION."""
        response = _op_set_candidates(self.w, self.basis.trip_id, condition_version, candidates,
                                      self.origin, publish=True)
        self.versions["list"] = response.list_version
        return response

    def open_itinerary(self, candidate_ids: Sequence[str], proposed: Itinerary,
                       proposal_id: Optional[str] = None, advisories: Any = NOT_ADVISED) -> ChangeProposal:
        """proposal_id는 응답의 승인 질문이 가리키도록 미리 정한 ID(new_proposal_id). advisories는 계산 단계에서
        만든 승인 전 안내(core.advise_outside)."""
        return _op_open_itinerary(self.w, self.basis.trip_id, self.versions["list"], candidate_ids, proposed,
                                  self.origin, proposal_id, self.basis.situation_version, advisories=advisories)

    def open_revert(self, draft: Dict[str, Any], target_version: Optional[int] = None) -> ChangeProposal:
        return _op_open_revert(self.w, self.basis.trip_id, self.versions["itinerary"], target_version, draft,
                               self.origin, self.basis.situation_version)

    def revise_proposal(self, proposal_id: str, op: str, draft: Dict[str, Any], via_options: Sequence[Any],
                        new_id: str, advisories: Any = NOT_ADVISED) -> ChangeProposal:
        """음성 코스 초안 고치기(서버 ⑦). 버튼과 같은 연산이고, 새 초안의 승인 질문은 응답(Plan)이 건다."""
        return _op_open_revise(self.w, proposal_id, self.versions["itinerary"], op, draft, via_options, self.origin,
                               False, new_id, self.basis.situation_version, advisories=advisories)

    def decide(self, proposal_id: str, decision: str) -> DecisionResult:
        """승인 대상은 미리 app/approval.resolve_approval_target으로 정한다."""
        result = _op_decide(self.w, proposal_id, self.origin, self.versions["itinerary"], decision,
                            self.turn.input_mode)
        if result.itinerary is not None:
            self.versions["itinerary"] = result.itinerary.version
        return result

    def end_trip(self, summarize: SummaryFn) -> TripSummary:
        return _op_end_trip(self.w, self.basis.trip_id, self.origin, summarize)

    def open_rest(self, draft: Dict[str, Any], proposal_id: str) -> ChangeProposal:
        """말로 연 휴식 변경안(명세 S10 "커피 한 잔…"). 주입(kind=rest)과 같은 M5 계산·같은 연산이고, 승인 질문은
        응답(Plan)이 건다. 읽은 확정 버전·상황 버전이 지금과 다르면 열지 않는다."""
        _require_travel(self.w, self.turn.session_id, self.origin)
        return _op_open_situation(self.w, self.basis.trip_id, self.versions["itinerary"], "rest", draft, self.origin,
                                  proposal_id=proposal_id, situation_version=self.basis.situation_version)

    def reject_later(self, plan: LaterPlan) -> DecisionResult:
        """카페 변경안 거절 + "다음에 갈 곳" 저장(명세 S12). 버튼 [다음에 갈게요](Core.decide)와 같은 연산."""
        return _op_reject_later(self.w, plan, self.origin, self.versions["itinerary"], self.turn.input_mode)

    def depart(self) -> Trip:
        """다음 목적지로 출발(음성). 버튼 POST /v1/trips/{id}/depart와 같은 연산."""
        return _op_depart(self.w, self.basis.trip_id, None, self.origin)

    def answer(self, seen: Optional[SeenQuestion], value: str,
               summarize: Optional[SummaryFn] = None) -> Optional[TripSummary]:
        """걸린 질문에 답한다(음성 answer와 보기 버튼 choice가 같은 연산). seen은 이 턴의 TurnContext.seen_question."""
        return _op_answer(self.w, self.turn.session_id, seen, value, self.origin, self.barge_in, summarize,
                          self.touch)


# ---------------------------------------------------------------------------
# REST 래퍼와 턴
# ---------------------------------------------------------------------------


class Core:
    def __init__(self, store: Store, bus: EventBus, metrics: MetricStore) -> None:
        self.store = store
        self.bus = bus
        self.metrics = metrics
        self._applied_seq = itertools.count(1)  # 턴 반영 순서(잠금 안에서만 올린다)
        # 반영한 여행 ID. 상황 주입은 여행 ID를 받지 않는데 Store에는 전체 여행 조회가 없다.
        self._trip_ids: Dict[str, None] = {}
        self.engine_timeout_s = REST_ENGINE_TIMEOUT_S  # REST 계산 한 번의 제한 시간
        # 서버 STT 잇기(stt.service.SttService.link). (세션 ID, stt_id) → (잇기 결과, 받아쓴 글, 엔진 호출 ms).
        # 잇기 결과는 linked·missing·expired·foreign·used. 없거나 None을 돌려주면(STT 꺼짐) 지표 없이 단말 글로 돈다.
        self.stt_link: Optional[Callable[[str, str], Optional[Tuple[str, Optional[str], Optional[int]]]]] = None
        # 서버 TTS(tts.service.TtsService.speech_for). (문장, 턴에 남은 초(쓰지 않음), 지표 사전) → speech_id 또는 None.
        # 만들기를 시작만 하고 기다리지 않는다. None이면 소리를 만들지 않는다.
        self.speech_for: Optional[Callable[..., Awaitable[Optional[str]]]] = None

    def _work(self) -> Work:
        return Work(self.store)

    def _commit(self, w: Work) -> None:
        w.commit(self.bus, self.metrics)
        self._trip_ids.update(dict.fromkeys(w._trips))  # 여행을 만드는 경로가 늘어도 여기를 지난다

    @staticmethod
    def _replay(w: Work, request_id: str, fp: str) -> Optional[Any]:
        seen = w.idempotent("request:" + request_id)
        if seen is None:
            return None
        if seen.fingerprint != fp:
            raise ApiError(ErrorCode.REQUEST_ID_REUSED, "같은 request_id에 다른 요청", request_id)
        result = seen.result
        return result.model_copy(update={"replayed": True}) if "replayed" in type(result).model_fields else result

    def _run(self, request_id: str, fp: str, op: Callable[[Work], Any]) -> Any:
        """멱등 래퍼: 재전송이면 처음 결과, 아니면 op을 실행하고 성공했을 때만 반영·기록한다."""
        with self.store.transaction():
            w = self._work()
            replayed = self._replay(w, request_id, fp)
            if replayed is not None:
                return replayed
            result = op(w)
            w.put_idempotent("request:" + request_id, Idempotent(fp, result))
            self._commit(w)
            return result

    def _read(self, request_id: str, fp: str, read: Callable[[Work], Any]) -> Tuple[Any, Any]:
        """계산 전 단계: (재전송 결과, None) 또는 (None, 계산에 넘길 값)."""
        with self.store.transaction():
            w = self._work()
            replayed = self._replay(w, request_id, fp)
            if replayed is not None:
                return replayed, None
            return None, read(w)

    # --- 여행·조건·후보 ---------------------------------------------------------

    def create_trip(self, body: TripCreate) -> Trip:
        start = drive.start_key(body.start) if body.start is not None else None
        if body.start is not None and start is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "출발 지역을 찾을 수 없습니다: " + body.start, body.request_id)
        if body.departure is not None and not drive.departure_ready():
            raise ApiError(ErrorCode.VALIDATION_ERROR, "출발 시각(departure)은 시연 시계(TRAVEL_SIM_START)가 있는 서버에서만 "
                                                       "쓸 수 있습니다", body.request_id)

        def op(w: Work) -> Trip:
            trip = _op_start_trip(w, body.session_id, body.request_id)
            if start is not None:  # 1.6.5: 고른 지역에서 출발·귀가(엔진 문맥, 없으면 지역 파일의 집)
                drive.set_start(trip.id, start)
            if body.departure is not None:  # 1.6.9: 주행 시연의 출발 시각(시연 시계를 그 시각으로 두고 문맥을 만든다)
                drive.set_departure(trip.id, body.departure)
            return trip

        return self._run(body.request_id, fingerprint("trip.create", body), op)

    # --- 세션·모드 ---------------------------------------------------------------

    def get_session(self, session_id: str) -> SessionState:
        """처음 보는 세션은 daily로 등록해 돌려준다."""
        with self.store.transaction():
            w = self._work()
            state = _session_state(w, session_id)
            self._commit(w)
            return state

    def change_mode(self, session_id: str, body: ModeChange) -> ModeChangeResult:
        """같은 모드면 변화 없음(버전·이벤트 없음). 다르면 즉시 바꾸고 mode_version+1, mode.changed 발행.
        request_id 멱등: 재전송은 처음 결과를 replayed=true로."""
        return self._run(body.request_id, fingerprint("session.mode", body, session_id=session_id),
                         lambda w: _op_set_mode(w, session_id, body.mode, body.request_id, turnless=True))

    def session_snapshot(self, session_id: str) -> SessionSnapshot:
        """GET /v1/sessions/{id}/snapshot(1.6.4). 새로고침 복구용 지금 상태 한 벌. 읽기만 한다.

        - 세션 상태는 get_session과 같은 _session_state다: 질문은 지금 유효할 때만 싣고, 다시 찍거나(asked_at·spoken_by)
          유효 시간을 늘리지 않는다. 처음 보는 세션의 daily 등록 말고는 아무것도 쓰지 않는다(이벤트·지표 없음).
        - seq는 같은 잠금 안에서 읽는다. 반영(_commit)은 이 잠금 안에서 이벤트를 내므로, 이 상태에 든 반영의 이벤트는
          모두 seq 이하다.
        - 시계는 demo_clock처럼 잠금 밖에서 읽는다(여행 문맥의 잠금과 겹치지 않게)."""
        with self.store.transaction():
            w = self._work()
            state = _session_state(w, session_id)
            record = _active_trip(w, session_id)
            trip = ledger = itinerary = None
            proposals: List[ChangeProposal] = []
            candidates: List[Candidate] = []
            if record is not None:
                trip, ledger = record.trip, record.ledger
                itinerary = record.itineraries.get(trip.itinerary_version) if trip.itinerary_version else None
                proposals = [p for p in w.proposals_for_trip(trip.id) if p.status == "open"]  # 저장 순서(연 순서)
                candidates = list(record.candidates)
            self._commit(w)
            seq = self.bus.last_seq(session_id)
        now, basis, frozen = clock.trip_clock(trip.id if trip else None)
        return SessionSnapshot(session=state, trip=trip, ledger=ledger, itinerary=itinerary, open_proposals=proposals,
                               candidates=candidates, clock=DemoClock(now=now, basis_clock=basis, frozen=frozen),
                               seq=seq)

    def demo_clock(self, session_id: str) -> DemoClock:
        """GET /v1/demo/clock(1.6). 세션의 진행 중 여행이 판단에 쓰는 시각. 읽기만 한다(세션·문맥을 만들지 않는다)."""
        with self.store.transaction():
            trip = _active_trip(self._work(), session_id)
        now, basis, frozen = clock.trip_clock(trip.trip.id if trip else None)
        return DemoClock(now=now, basis_clock=basis, frozen=frozen)

    def get_ledger(self, trip_id: str) -> ConditionLedger:
        with self.store.transaction():
            return _require_trip(self._work(), trip_id, None, active=False).ledger

    def candidate_travel(self, trip_id: str) -> Dict[str, Optional[int]]:
        """지금 후보 목록의 place_id → 지금 위치에서 그곳까지 분(M4 travel_min). 코스 비교(app/course_fit.py)가 읽는다."""
        with self.store.transaction():
            record = _require_trip(self._work(), trip_id, None, active=False)
            return {c.place_id: c.travel_min for c in record.candidates}

    def patch_conditions(self, trip_id: str, body: ConditionPatch) -> ConditionLedger:
        def op(w: Work) -> ConditionLedger:
            ledger = _op_patch_conditions(w, trip_id, body.base_version, body.set, body.remove, body.request_id)
            _drop_answered_question(w, trip_id, [c.key for c in body.set])  # 같은 값을 다시 저장해도 답한 것이다
            return ledger

        return self._run(body.request_id, fingerprint("conditions.patch", body, trip_id=trip_id), op)

    def ask_prep(self, trip_id: str, body: Any, reply: TurnReply) -> Any:
        """준비 질문 걸기(POST /v1/trips/{id}/ask, app/prep.py). reply.pending_question을 턴 없이 세션 질문으로 건다
        (asked_by=요청 ID, spoken_by 없음. 버튼 모드 변경의 mode_switch와 같은 _ask_question). 여행 모드의 진행 중
        여행에만 건다. 같은 request_id는 같은 결과(replayed=true)이고 질문을 다시 걸지 않는다."""
        def op(w: Work) -> Any:
            record = _require_trip(w, trip_id, body.request_id)
            _require_travel(w, record.trip.session_id, body.request_id)
            _ask_question(w, record.trip.session_id, reply.pending_question, asked_by=body.request_id, spoken_by=None)
            return AskResult(reply=reply)

        return self._run(body.request_id, fingerprint("trip.ask", body, trip_id=trip_id), op)

    def set_destination(self, trip_id: str, body: DestinationSet, resolve: ResolveFn) -> DestinationResult:
        """목적지 확정. 못 정하면 not_found이고 함께 보낸 조건도 반영하지 않는다. resolve는 메모리 조회라
        잠금 안에서 부른다(외부 검색이 되면 recommend처럼 잠금 밖으로 옮긴다)."""

        def op(w: Work) -> DestinationResult:
            record = _require_trip(w, trip_id, body.request_id)
            if body.base_version != record.ledger.version:
                raise _stale(body.request_id, record.ledger.version, "조건 원장")
            found = pick_destination(resolve(trip_id, body.query, body.place_id), body.query)
            if found is None:
                return DestinationResult(status="not_found", ledger=record.ledger)
            destination = found.model_copy(update={"area": body.area})
            ledger = _op_set_destination(w, trip_id, body.base_version, destination, body.set, body.request_id)
            _drop_answered_question(w, trip_id, ["destination", *(c.key for c in body.set)])
            return DestinationResult(status="set", ledger=ledger, destination=destination)

        return self._run(body.request_id, fingerprint("destination.set", body, trip_id=trip_id), op)

    async def recommend(self, trip_id: str, body: RecommendRequest, compute: RecommendFn) -> RecommendResponse:
        fp = fingerprint("recommend", body, trip_id=trip_id)

        def read(w: Work) -> ConditionLedger:
            record = _require_trip(w, trip_id, body.request_id)
            _require_travel(w, record.trip.session_id, body.request_id)
            ledger = record.ledger
            if body.base_version != ledger.version:
                raise _stale(body.request_id, ledger.version, "조건 원장")
            return ledger

        replayed, snapshot = self._read(body.request_id, fp, read)
        if replayed is not None:
            return replayed
        candidates = await _rest_engine(compute, snapshot, timeout_s=self.engine_timeout_s,
                                        request_id=body.request_id)  # 잠금 밖(동기 함수는 엔진 스레드)
        return self._run(body.request_id, fp, lambda w: _op_set_candidates(
            w, trip_id, snapshot.version, candidates, body.request_id, publish=False))

    # --- 변경안 만들기 ----------------------------------------------------------

    async def create_itinerary(self, body: ItineraryCreate, plan: PlanFn, via: Optional[ViaFn] = None) -> ProposalResult:
        """코스 초안. 승인 전에는 확정 일정을 바꾸지 않는다. via가 있으면 같은 제한 시간 안에서 경유 후보를 싣는다."""
        fp = fingerprint("itinerary.create", body)

        def read(w: Work):
            record = _require_trip(w, body.trip_id, body.request_id)
            _require_travel(w, record.trip.session_id, body.request_id)
            if record.trip.list_version is None or body.list_version != record.trip.list_version:
                raise _stale(body.request_id, record.trip.list_version or 0, "후보 목록")
            _require_list_matches_ledger(record, body.request_id)
            return _stops(record, body.candidate_ids, body.request_id), record.ledger, record.situation_version

        replayed, value = self._read(body.request_id, fp, read)
        if replayed is not None:
            return replayed
        stops, snapshot, seen = value
        deadline = time.monotonic() + self.engine_timeout_s
        proposed = await _rest_engine(plan, stops, snapshot, timeout_s=self.engine_timeout_s,
                                      request_id=body.request_id)  # 잠금 밖(동기 함수는 엔진 스레드)
        advice = await advise_outside(proposed, snapshot, deadline - time.monotonic())  # 잠금 밖(날씨를 읽는다)
        options = None if via is None else await _via_options(via, proposed, snapshot, deadline)
        return self._run(body.request_id, fp, lambda w: ProposalResult(proposal=_op_open_itinerary(
            w, body.trip_id, body.list_version, body.candidate_ids, proposed, body.request_id,
            situation_version=seen, via_options=options, announce=course_preview_announce, advisories=advice)))

    async def revert(self, trip_id: str, body: RevertRequest, replan: ReplanFn) -> ProposalResult:
        """되돌리기안은 지금 조건·시각으로 다시 계산한다(M5 replan). 옛 확정본을 그대로 복사하지 않는다."""
        fp = fingerprint("revert", body, trip_id=trip_id)

        def read(w: Work):
            record = _require_trip(w, trip_id, body.request_id)
            _require_travel(w, record.trip.session_id, body.request_id)
            target = _revert_target(record, body.base_version, body.target_version, body.request_id)
            return target, record.ledger, record.itineraries.get(record.trip.itinerary_version), record.situation_version

        replayed, value = self._read(body.request_id, fp, read)
        if replayed is not None:
            return replayed
        target, snapshot, current, seen = value
        # current: 지금 확정본(1.5.1, 개발 C C-7). M5가 지금 일정과 옛 확정본을 함께 보고 다시 계산한다.
        # seen: 읽을 때의 상황 버전(개발 C). 계산하는 동안 상황이 들어왔으면 변경안을 열지 않는다.
        event = {"kind": "revert", "target_version": target.version, "current": current}
        draft = await _rest_engine(replan, event, target, snapshot, timeout_s=self.engine_timeout_s,
                                   request_id=body.request_id)  # 잠금 밖(동기 함수는 엔진 스레드)
        return self._run(body.request_id, fp, lambda w: ProposalResult(proposal=_op_open_revert(
            w, trip_id, body.base_version, body.target_version, draft, body.request_id, situation_version=seen)))

    async def revise(self, proposal_id: str, body: ProposalRevise, revise: ReviseFn,
                     via: Optional[ViaFn] = None) -> ProposalResult:
        """코스 초안 고치기(서버 ⑦). 옛 초안을 stale(replaced_by)로 닫고 새 초안을 열어 승인 질문을 건다.
        같은 request_id는 같은 결과다."""
        if body.place_id is not None and body.rank is not None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "place_id와 rank는 하나만 넣습니다", body.request_id)
        fp = fingerprint("proposal.revise", body, proposal_id=proposal_id)

        def read(w: Work):
            old, record = _revise_target(w, proposal_id, body.base_version, body.op, body.request_id)
            return old, record.ledger, record.situation_version

        replayed, value = self._read(body.request_id, fp, read)
        if replayed is not None:
            return replayed
        old, snapshot, seen = value
        draft, options, _, advice = await compute_revision(revise, via, body.op, old, snapshot, self.engine_timeout_s,
                                                           body.request_id, body.place_id, body.rank,
                                                           to_rank=body.to_rank)
        return self._run(body.request_id, fp, lambda w: ProposalResult(proposal=_op_open_revise(
            w, proposal_id, body.base_version, body.op, draft, options, body.request_id, True,
            situation_version=seen, advisories=advice)))

    async def inject_situation(self, body: DemoInject, replan: ReplanFn,
                               move_clock: Optional[ReplanFn] = None,
                               via: Optional[ViaFn] = None) -> DemoInjectResult:
        """상황 주입. 요청에 여행 ID가 없어, 진행 중이고 확정 코스가 있는 여행이 1개일 때 그 여행에 적용한다
        (0개면 접수만, 2개 이상이면 VALIDATION_ERROR). params 검사와 여행 문맥 반영은 M5 replan이 한다.
        여행 모드 밖의 여행은 대상이 아니다: 확정 코스가 있는 여행이 모두 모드 밖이면 INVALID_STATE이고 아무것도
        반영하지 않는다. 계산하는 동안 모드를 벗어나면 상황은 반영하되 변경안은 열지 않는다.

        상황이 들어오면 그 전에 계산한 열린 변경안은 stale로 닫고(버전은 올리지 않는다), 확정 코스를 기준으로
        새 변경안을 연다. 낼 변경안이 없어도(NoProposal, 오류가 아니다) 닫는다. params가 틀리면 그대로 둔다.
        계산하는 동안은 승인과 다른 주입을 받지 않는다.

        kind=clock(계약 1.6, 시연 시계 옮기기)도 같은 길이다(멱등, 계산 중 잠금, 열린 변경안 stale, 대상 여행 고르기).
        계산은 replan 대신 move_clock(M5, planner/demo_clock.py)이 하고 변경안을 열지 않는다. 확정본은 버전·순서를
        그대로 두고 시각만 다시 매겨 같은 버전으로 itinerary.updated를 낸다(_op_retime). move_clock이 없는 M5(stub)면
        INVALID_STATE다."""
        if body.kind == "clock" and move_clock is None:
            raise ApiError(ErrorCode.INVALID_STATE, "이 엔진에는 시연 시계가 없습니다", body.request_id)
        fp = fingerprint("demo.inject", body)
        result = DemoInjectResult(request_id=body.request_id, kind=body.kind)

        def read(w: Work):
            if body.trip_id is not None and body.trip_id not in self._trip_ids:
                raise ApiError(ErrorCode.NOT_FOUND, "여행을 찾을 수 없습니다: " + body.trip_id, body.request_id)
            ids = [body.trip_id] if body.trip_id is not None else list(self._trip_ids)  # 1.6.9: 없으면 지금처럼 모든 여행
            records = [r for r in (w.trip(i) for i in ids) if r is not None]
            courses = [r for r in records if _has_course(r)]
            found = [r for r in courses if _takes_situation(w, r)]
            if courses and not found:
                _require_travel(w, courses[0].trip.session_id, body.request_id)
            if len(found) > 1:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "확정 코스가 있는 진행 중 여행이 여러 개라 고를 수 없습니다",
                               body.request_id)
            if not found:
                return None
            record = found[0]
            if record.situation_pending:
                raise ApiError(ErrorCode.INVALID_STATE, "앞선 상황을 반영하는 중입니다. 잠시 뒤 다시 해 주세요",
                               body.request_id)
            record.situation_pending = True
            w.put_trip(record)
            return record.trip.id, record.itineraries[record.trip.itinerary_version], record.ledger

        with self.store.transaction():  # 읽기와 "계산 중" 표시를 한 번에 한다
            w = self._work()
            replayed = self._replay(w, body.request_id, fp)
            target = None if replayed is not None else read(w)
            self._commit(w)
        if replayed is not None:
            return replayed
        if target is None:
            return self._run(body.request_id, fp, lambda w: result)
        trip_id, current, snapshot = target
        try:
            calc = move_clock if body.kind == "clock" else replan
            return await self._apply_situation(body, fp, result, calc, trip_id, current, snapshot,
                                               retime=move_clock if body.kind == "delay" else None, via=via)
        finally:
            with self.store.transaction():  # 성공하면 이미 풀었다. 실패·취소면 여기서 푼다
                w = self._work()
                record = w.trip(trip_id)
                if record is not None and record.situation_pending:
                    record.situation_pending = False
                    w.put_trip(record)
                    self._commit(w)

    async def _apply_situation(self, body: DemoInject, fp: str, result: DemoInjectResult, replan: ReplanFn,
                               trip_id: str, current: Itinerary, snapshot: ConditionLedger,
                               retime: Optional[ReplanFn] = None, via: Optional[ViaFn] = None) -> DemoInjectResult:
        event = {"kind": body.kind, "params": body.params, "current": current}
        draft = None
        retimed = None
        if retime is not None and body.kind == "delay" and (body.params or {}).get("place_id") is not None:
            # 방문지 대기 증가: 늘어난 머무는 시간을 확정본에 먼저 반영하고, 변경안은 그 늘어난 코스를 기준으로 계산한다.
            # 값이 틀리면(코스에 없는 곳 등) 아무것도 반영하지 않고 오류로 끝낸다.
            try:
                found = await call_engine(retime, event, current, snapshot, timeout_s=self.engine_timeout_s)
            except ApiError as error:
                error.request_id = body.request_id
                raise
            retimed = (found or {}).get("itinerary")
            if retimed is not None:
                current = Itinerary.model_validate(retimed)
                event = {**event, "current": current}
        try:
            draft = await call_engine(replan, event, current, snapshot, timeout_s=self.engine_timeout_s)  # 잠금 밖
        except asyncio.TimeoutError:
            self._situation_applied(trip_id, body.request_id)  # 버려진 계산이 상황을 반영했을 수 있다
            raise ApiError(ErrorCode.PROVIDER_UNAVAILABLE, "엔진 계산 시간이 초과됐습니다", body.request_id)
        except ApiError as error:
            if getattr(error, "reason", None) not in NO_PROPOSAL_REASONS:
                # 값이 틀리면 아무것도 반영하지 않은 것이다. 그 밖의 실패는 반영한 뒤일 수 있다.
                # 시계는 옮기기 전에만 실패한다(옮긴 뒤의 다시 매기기 실패는 itinerary 없음으로 온다).
                if error.code not in (ErrorCode.VALIDATION_ERROR, ErrorCode.NOT_FOUND) and body.kind != "clock":
                    self._situation_applied(trip_id, body.request_id)
                error.request_id = body.request_id
                raise

        if retime is not None and body.kind == "delay" and retimed is None and (body.params or {}).get("place_id") is None:
            # 지연이 반영된 뒤 확정본 시각만 다시 매긴다(ETA 갱신, 승인 게이트 없음). 실패해도 상황 반영은 그대로 한다.
            try:
                found = await call_engine(retime, {"kind": "delay", "params": body.params, "current": current},
                                          current, snapshot, timeout_s=self.engine_timeout_s)
                retimed = (found or {}).get("itinerary")
            except Exception:  # noqa: BLE001  시각 갱신은 덧붙이는 일이라 어떤 실패도 주입을 막지 않는다
                log.warning("지연 반영 뒤 확정본 시각을 다시 매기지 못했습니다", exc_info=True)

        options = None   # 상황 변경안에도 더할 곳을 함께 보인다(조회 실패는 빈 목록, 변경안은 그대로 연다)
        if via is not None and draft is not None and body.kind in EDITABLE_TRIGGERS and draft.get("proposed") is not None:
            options = await _via_options(via, Itinerary.model_validate(draft["proposed"]), snapshot,
                                         time.monotonic() + self.engine_timeout_s)

        def op(w: Work) -> DemoInjectResult:
            record = _require_trip(w, trip_id, body.request_id)
            w.publish(record.trip.session_id, "situation.detected", {
                "trip_id": trip_id, "kind": body.kind, "simulated": True, "itinerary_version": current.version,
                "basis_time": clock.trip_now(trip_id), "details": {},
            }, body.request_id)
            _op_apply_situation(w, record, body.request_id)
            if body.kind == "clock":
                _op_retime(w, record, current.version, (draft or {}).get("itinerary"), body.request_id)
            elif draft is not None and _takes_situation(w, record):
                waited = body.kind == "rest" and "wait_min" in (body.params or {})
                announce = (lambda p, _r: rest_reply(p, waited)) if draft.get("detour") is not None else None
                # 주입으로 연 카페 안은 세션 질문을 걸지 않는다(주인 결정, PR #116 검토 1번). 화면이 새 안을 보여 준 뒤의
                # "응"은 승인이 아니라 열린 안 1개의 재확인("…그래도 이 코스로 확정할까요?")으로 가고, 그다음 "응"이 승인이다.
                _op_open_situation(w, trip_id, current.version, body.kind, draft, body.request_id, announce=announce,
                                   via_options=options)
            if retimed is not None:
                fresh = w.trip(trip_id)  # 변경안을 연 뒤의 기록을 새로 읽는다(앞서 쥔 객체로 덮어쓰지 않는다)
                if fresh is not None:
                    _op_retime(w, fresh, current.version, retimed, body.request_id,
                               keep_dwell_from_new=(body.params or {}).get("place_id") is not None)
            return result

        return self._run(body.request_id, fp, op)

    def _situation_applied(self, trip_id: str, origin: str) -> None:
        """변경안 계산은 실패했지만 상황은 남는 경우: 그 전에 계산한 변경안만 닫는다."""
        with self.store.transaction():
            w = self._work()
            record = w.trip(trip_id)
            if record is not None and record.trip.status == "active":
                _op_apply_situation(w, record, origin)
                self._commit(w)

    # --- 승인 게이트 -------------------------------------------------------------

    def decide(self, proposal_id: str, request_id: str, base_version: int, decision: str,
               input_mode: str, fp: str, itinerary_id: Optional[str] = None) -> DecisionResult:
        """승인·거절·보류 버튼. 명세 흐름의 카페 변경안 거절은 말("다음에 가자")과 같은 결정 계획(later_plan)으로
        거절 + 다음에 갈 곳 저장 + 직행 확인 질문을 하고, 그 문장과 질문을 DecisionResult.reply에 싣는다."""
        def op(w: Work) -> DecisionResult:
            proposal = w.proposal(proposal_id)
            plan = later_plan(proposal, decision) \
                if proposal is not None and itinerary_id in (None, proposal.itinerary_id) else None
            if plan is None:
                return _op_decide(w, proposal_id, request_id, base_version, decision, input_mode, itinerary_id)
            result = _op_reject_later(w, plan, request_id, base_version, input_mode)
            # 다른 변경안이 아직 열려 있으면 직행 질문을 걸지 않고 질문 없는 문장으로 말한다(말 턴의
            # pipeline.question_blocked와 같은 규칙: "응"이 직행 답인지 그 안의 승인인지 엇갈리지 않게). 기존 질문은 그대로 둔다.
            blocked = any(p.status == "open" and p.id != plan.proposal_id
                          for p in w.proposals_for_trip(plan.trip_id))
            if blocked:
                reply = TurnReply(template_id=plan.template_without_question, values=plan.values,
                                  text=templates.render(plan.template_without_question, plan.values),
                                  pending_question=None)
            else:
                session_id = w.trip(plan.trip_id).trip.session_id
                _ask_question(w, session_id, plan.question, asked_by=request_id, spoken_by=None)
                reply = TurnReply(template_id=plan.template_id, values=plan.values,
                                  text=templates.render(plan.template_id, plan.values), pending_question=plan.question)
            reply.speech_id = _speech_or_none(reply.text)  # 서버 TTS: 만들기만 시작(GET이 기다림, 못 받으면 단말 TTS)
            return result.model_copy(update={"reply": reply})

        return self._run(request_id, fp, op)

    def end_trip(self, trip_id: str, body: TripEnd, summarize: SummaryFn) -> TripSummary:
        def op(w: Work) -> TripSummary:
            record = w.trip(trip_id)
            ending = record is not None and record.trip.status == "active"
            summary = _op_end_trip(w, trip_id, body.request_id, summarize)
            question = rating_question(trip_id, record.itineraries.get(record.trip.itinerary_version)) \
                if ending else None
            if question is not None:  # 회고 질문(명세 S13): 종료가 모드를 바꾼 뒤의 모드 버전으로 건다
                _ask_question(w, record.trip.session_id, question, asked_by=body.request_id, spoken_by=None)
                text = templates.render(END_RATING, {})  # 말로 끝낼 때와 같은 문장(app/rest.py END_RATING)
                summary = summary.model_copy(update={"reply": TurnReply(
                    template_id=END_RATING, values={}, text=text, pending_question=question,
                    speech_id=speech_start(text))})  # 서버 TTS: 만들기만 시작(없으면 None, 단말 TTS)
            return summary

        return self._run(body.request_id, fingerprint("trip.end", body, trip_id=trip_id), op)

    def depart(self, trip_id: str, body: DepartRequest) -> Trip:
        return self._run(body.request_id, fingerprint("trip.depart", body, trip_id=trip_id),
                         lambda w: _op_depart(w, trip_id, body.base_version, body.request_id))

    # --- 턴 -------------------------------------------------------------------

    def create_turn(self, body: TurnCreate) -> Tuple[Turn, bool]:
        """(턴, 새로 만들었는지). 재전송·이미 있는 턴이면 False: 파이프라인을 다시 시작하지 않는다."""
        fp = fingerprint("turn.create", body)
        with self.store.transaction():
            w = self._work()
            seen = w.idempotent("request:" + body.request_id)
            if seen is not None:
                if seen.fingerprint != fp:
                    raise ApiError(ErrorCode.REQUEST_ID_REUSED, "같은 request_id에 다른 요청", body.request_id)
                return w.turn(body.id).turn, False  # 지금 상태(취소됐으면 cancelled)
            if w.tombstone(body.id) is not None:
                # 거절하더라도 이 요청이 지목한 턴은 취소한다(레이스 B: 건너뛴 턴의 supersedes).
                if body.supersedes:
                    _cancel(w, body.supersedes, "barge_in" if body.barge_in else "new_request", body.request_id)
                self._commit(w)
                raise ApiError(ErrorCode.TURN_CANCELLED, "이미 취소된 턴입니다", body.request_id)
            if w.turn(body.id) is not None:
                raise ApiError(ErrorCode.INVALID_STATE, "이미 있는 턴 ID입니다", body.request_id)

            turn = Turn(id=body.id, session_id=body.session_id, request_id=body.request_id,
                        supersedes=body.supersedes, state="processing", input_mode=body.input_mode,
                        text=self._stt_text(w, body), created_at=clock.now())
            if body.supersedes:
                _cancel(w, body.supersedes, "barge_in" if body.barge_in else "new_request", body.request_id)
            else:
                self._note_missing_supersedes(w, body)
            w.put_turn(TurnRecord(turn=turn, observed=body.observed, barge_in=body.barge_in, choice=body.choice,
                                  t_utterance_end=body.t_utterance_end, accepted_at=clock.monotonic()))
            w.put_idempotent("request:" + body.request_id, Idempotent(fp, turn))
            _publish_turn(w, turn, body.request_id)
            self._commit(w)
            return turn, True

    def _stt_text(self, w: Work, body: TurnCreate) -> str:
        """서버 STT와 잇는다(1.5.2). 이으면 서버가 받아쓴 글로 턴을 돈다. 단말 글은 비교만 하고 다르면 지표만 남긴다.
        stt_id가 없거나 이을 수 없으면 단말 글 그대로다. 지표에는 글을 싣지 않는다(잇기 결과·ID·시간만).
        재전송(같은 request_id)은 위에서 예전 턴을 돌려주므로 여기에 오지 않는다."""
        found = self.stt_link(body.session_id, body.stt_id) if body.stt_id is not None and self.stt_link else None
        if found is None:
            return body.text
        link, server_text, api_ms = found
        w.metric(MetricEvent(
            session_id=body.session_id, request_id=body.request_id, type="stt_link", input_mode=body.input_mode,
            simulated=False, result="ok" if link == "linked" else "fail", t_result=clock.now(),
            payload={"turn_id": body.id, "stt_id": body.stt_id, "stt_link": link, "stt_api_ms": api_ms},
        ))
        if link != "linked" or server_text is None:
            return body.text
        if " ".join(server_text.split()) != " ".join(body.text.split()):
            w.metric(MetricEvent(
                session_id=body.session_id, request_id=body.request_id, type="stt_text_mismatch",
                input_mode=body.input_mode, simulated=False, result="unknown", t_result=clock.now(),
                payload={"turn_id": body.id, "stt_id": body.stt_id},
            ))
        return server_text

    def session_known(self, session_id: str) -> bool:
        """세션을 아는가(읽기만, 등록하지 않는다). 세션 기록·여행·턴 중 하나라도 있으면 안다."""
        with self.store.transaction():
            return (self.store.get_session(session_id) is not None or bool(self.store.trips_for_session(session_id))
                    or bool(self.store.turns_for_session(session_id)))

    def stt_hint_places(self, session_id: str) -> List[str]:
        """서버 STT 힌트 후보 이름(읽기만). 요청이 온 순간의 세션 상태에서 센다(따로 기억하지 않는다).
        순서: 걸린 질문의 변경안이 새로 넣는 장소 → 목적지 → 지금 후보 목록의 위 2곳. 거르기·3개 자르기는 stt.hints."""
        with self.store.transaction():
            w = self._work()  # 반영하지 않는다(처음 보는 세션도 등록되지 않는다)
            record = w.session(session_id)
            trip = _active_trip(w, session_id)
            if trip is None:
                return []
            names: List[str] = []
            by_place = {c.place_id: c.place.name for c in trip.candidates if c.place is not None}
            pending = _valid_question(w, record.question, trip, False, record.mode_version)[0]
            proposal = w.proposal(pending.proposal_id) if pending and pending.proposal_id else None
            if proposal is not None:
                current = trip.itineraries[max(trip.itineraries)] if trip.itineraries else None
                known = {stop.place_id for stop in current.stops} if current else set()
                for stop in proposal.proposed.stops:
                    name = stop.place.name if stop.place is not None else by_place.get(stop.place_id)
                    if stop.place_id not in known and name:
                        names.append(name)
            for condition in trip.ledger.conditions:
                if condition.key == "destination" and isinstance(condition.value, dict):
                    name = condition.value.get("name")
                    if isinstance(name, str) and name:
                        names.append(name)
            ranked = sorted((c for c in trip.candidates if c.place is not None), key=lambda c: c.rank)
            names.extend(c.place.name for c in ranked[:2])
            return names

    def _note_missing_supersedes(self, w: Work, body: TurnCreate) -> None:
        """처리 중 턴이 있는데 supersedes 없이 새 턴이 왔다. 서버는 취소하지 않고(순서를 모른다) 지표만 남긴다."""
        live = [r.turn.id for r in w.turns_for_session(body.session_id) if r.turn.state == "processing"]
        if live:
            w.metric(MetricEvent(
                session_id=body.session_id, request_id=body.request_id, type="turn_without_supersedes",
                input_mode=body.input_mode, simulated=False, result="unknown", t_result=clock.now(),
                payload={"turn_id": body.id, "processing_turn_ids": sorted(live)},
            ))

    def cancel_turn(self, turn_id: str, body: TurnCancel) -> Optional[Turn]:
        """모르는 ID면 기록만 하고 None(뒤늦은 생성 요청은 TURN_CANCELLED)."""
        with self.store.transaction():
            w = self._work()
            turn = _cancel(w, turn_id, body.reason, None)
            self._commit(w)
            return turn

    def turn_context(self, turn_id: str) -> Optional[TurnContext]:
        """파이프라인 ① 단계. 잠금 한 번으로 턴·여행·Basis·열린 변경안·후보·직전 질문을 읽는다.
        턴이 이미 processing이 아니면(그사이 취소 등) None."""
        with self.store.transaction():
            w = self._work()
            record = w.turn(turn_id)
            if record is None or record.turn.state != "processing":
                return None
            session_id = record.turn.session_id
            trip = _active_trip(w, session_id)
            basis = None
            proposals: List[ChangeProposal] = []
            candidates: List[Candidate] = []
            if trip is not None:
                basis = Basis(trip.trip.id, trip.ledger.version, trip.trip.list_version,
                              trip.trip.itinerary_version, trip.ledger, trip.situation_version)
                proposals = [p for p in w.proposals_for_trip(trip.trip.id) if p.status == "open"]
                candidates = list(trip.candidates)
            session = w.session(session_id)
            mode = session.mode
            pending, dropped, interrupted = _valid_question(w, session.question, trip, record.barge_in,
                                                            session.mode_version,
                                                            check_time=not _touch_untimed(session.question, record))
            dropped_reason = _closed_reason(w, session.question.question.proposal_id) \
                if dropped == "proposal_closed" else None
            observed, ui_actions_dropped = _known_ui_actions(record.observed)
            return TurnContext(
                turn=record.turn, observed=observed, barge_in=record.barge_in,
                t_utterance_end=record.t_utterance_end, accepted_at=record.accepted_at,
                trip=trip.trip if trip else None, basis=basis, open_proposals=proposals,
                candidates=candidates,
                pending_question=pending, dropped_question=dropped, question_interrupted=interrupted,
                now=clock.now(), trip_now=_read_trip_now(trip.trip.id if trip else None),
                list_condition_version=trip.candidates_condition_version if trip else None,
                itinerary_version=trip.trip.itinerary_version if trip else 0,
                dropped_reason=dropped_reason,
                mode=mode,
                seen_question=SeenQuestion(session.question.asked_by, pending) if session.question else None,
                choice=record.choice,
                trip_kept=_asked_once(trip),
                dropped_kind=session.question.question.kind if dropped else None,
                ui_actions_dropped=ui_actions_dropped,
                itinerary=trip.itineraries.get(trip.trip.itinerary_version) if trip else None,
            )

    def snapshot(self, trip_id: str) -> Basis:
        """턴 처리를 시작할 때 부른다. 돌려받은 Basis를 commit_turn에 그대로 넘긴다."""
        with self.store.transaction():
            record = _require_trip(self._work(), trip_id, None, active=False)
            return Basis(trip_id, record.ledger.version, record.trip.list_version,
                         record.trip.itinerary_version, record.ledger, record.situation_version)

    def commit_turn(self, turn_id: str, basis: Optional[Basis], reply: TurnReply,
                    apply: Optional[Callable[[TurnOps], Any]] = None, session_level: bool = False, *,
                    seen: Optional[SeenQuestion], question: Optional[str] = None) -> Any:
        """턴 결과를 반영한다. 계산은 이 호출 전에 끝낸다(잠금 밖).

        - 턴이 취소됐으면 apply를 실행하지 않고 TURN_CANCELLED(늦은 결과 버리기, 지표 기록).
        - apply 안의 연산은 basis의 버전을 base_version으로 쓴다. 그사이 다른 요청이 버전을 올렸으면 STALE_VERSION.
        - apply가 실패하면 아무것도 반영하지 않고 오류를 그대로 낸다. 턴은 processing으로 남으므로
          파이프라인이 fail_turn을 부른다.
        - session_level=True면 여행 없이(basis 없이) 세션 연산(여행 시작·모드 변경)만 반영한다.
        - 상태 이벤트를 먼저, 그 턴의 turn.state(speaking)를 마지막에 보낸다.
        - seen(필수)은 이 턴이 시작할 때 세션에 걸려 있던 질문(TurnContext.seen_question). 기본값을 두지 않는다
          (반영 순간의 질문을 본 것으로 치면 유효 시간 경계를 걸친 턴이 질문을 되살린다).
        - question은 응답의 질문을 어떻게 다룰지(KEEP_QUESTION·ASK_QUESTION·NO_QUESTION). 주지 않으면 응답에
          질문이 있으면 묻기, 없으면 질문 없음. 파이프라인은 Plan.pending_question(KEEP·질문·None)으로 정해 넘긴다.
          유지: 본 질문이 아직 그 인스턴스로 유효하면 처음 시각·물은 때의 버전을 그대로 둔다. 그사이 만료·교체·
                삭제·무효가 됐으면 되살리지 않는다.
          묻기: 지금 시각과 apply 뒤의 버전으로 찍는다. 아직 유효한 본 질문과 같은 질문이면 처음 시각만 이어받는다.
          질문 없음: 본 질문이면 지운다.
          본 적 없는 질문(그사이 다른 경로가 건 질문)은 묻기로 교체할 때만 바뀐다. 실은 질문이 반영 뒤 유효하지
          않으면(버려진 유지, 이 턴의 apply가 무효로 만든 질문) 응답에서 질문을 빼고 반영한다(문장은 그대로).
        """
        with self.store.transaction():
            w = self._work()
            record = w.turn(turn_id)
            if record is None:
                raise ApiError(ErrorCode.NOT_FOUND, "턴이 없습니다")
            if record.turn.state == "cancelled":
                self.metrics.add(self._late(record))
                raise ApiError(ErrorCode.TURN_CANCELLED, "취소된 턴의 늦은 결과를 버렸습니다", record.turn.request_id)
            if record.turn.state != "processing":
                raise ApiError(ErrorCode.INVALID_STATE, "이미 결과가 반영된 턴입니다", record.turn.request_id)
            # 반영 전 상태로 세션 질문을 본다: 이 턴이 본 그 질문이 아직 유효하게 걸려 있는가(유지할 수 있는가).
            session_id = record.turn.session_id
            before = w.session(session_id)
            seen_still_valid = (
                seen is not None and seen.question is not None and before.question is not None
                and before.question.asked_by == seen.asked_by
                and _valid_question(w, before.question, _active_trip(w, session_id), record.barge_in,
                                    before.mode_version,
                                    check_time=not _touch_untimed(before.question, record))[0] is not None)
            result = None
            if apply is not None:
                if basis is None and not session_level:
                    raise ApiError(ErrorCode.INVALID_STATE, "상태를 바꾸는 턴 결과에는 basis가 필요합니다")
                if basis is not None:
                    trip = w.trip(basis.trip_id)
                    if trip is None or trip.trip.session_id != record.turn.session_id:
                        raise ApiError(ErrorCode.INVALID_STATE, "턴의 세션과 여행의 세션이 다릅니다",
                                       record.turn.request_id)
                result = apply(TurnOps(w, record.turn, basis, barge_in=record.barge_in,
                                       touch=record.choice is not None))
            record = w.turn(turn_id)  # end_trip 같은 연산이 바꿨을 수 있다
            record.turn = record.turn.model_copy(update={"state": "speaking"})
            record.applied = True
            record.applied_seq = next(self._applied_seq)
            record.applied_at = clock.monotonic()
            session = w.session(session_id)  # apply가 모드를 바꿨을 수 있다
            action = question or (ASK_QUESTION if reply.pending_question is not None else NO_QUESTION)
            session.question, record.question_outcome, strip = _question_after(
                w, record, reply.pending_question, action, seen, session.question, seen_still_valid,
                session.mode_version)
            if strip:  # 응답에 실린 질문은 서버가 기다리는 질문과 같아야 한다
                reply = reply.model_copy(update={"pending_question": None})
            elif record.question_outcome in ("new", "reask"):
                _mark_asked_on_leave(w, session.question.question)
            record.reply = reply
            w.put_session(session)
            w.put_turn(record)
            _publish_turn(w, record.turn, record.turn.request_id, reply=reply)
            self._commit(w)
            return result

    def fail_turn(self, turn_id: str, error: ApiError) -> None:
        with self.store.transaction():
            w = self._work()
            record = w.turn(turn_id)
            if record is None or record.turn.state != "processing":
                if record is not None and record.turn.state == "cancelled":
                    self.metrics.add(self._late(record))
                return
            record.turn = record.turn.model_copy(update={"state": "failed"})
            w.put_turn(record)
            _publish_turn(w, record.turn, record.turn.request_id, error={
                "code": error.code, "message": error.message, "request_id": record.turn.request_id,
                "current_version": error.current_version,
            })
            self._commit(w)

    @staticmethod
    def _late(record: TurnRecord) -> MetricEvent:
        turn = record.turn
        return MetricEvent(
            session_id=turn.session_id, request_id=turn.request_id, type="late_result_discarded",
            input_mode=turn.input_mode, simulated=False, result="fail", t_result=clock.now(),
            payload={"turn_id": turn.id, "turn_state": turn.state, "error_code": ErrorCode.TURN_CANCELLED.value},
        )

    # --- 조회(테스트·디버그) ----------------------------------------------------

    def turn(self, turn_id: str) -> Optional[Turn]:
        record = self.store.get_turn(turn_id)
        return record.turn if record else None

    def turn_record(self, turn_id: str) -> Optional[TurnRecord]:
        with self.store.transaction():
            record = self.store.get_turn(turn_id)
            return record.copy() if record else None

    def proposals(self, trip_id: str) -> List[ChangeProposal]:
        return self.store.proposals_for_trip(trip_id)
