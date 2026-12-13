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
import copy
import inspect
import itertools
import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple, Union

from app import clock
from app.errors import ApiError
from app.events import EventBus, ws_event
from app.metrics import MetricStore
from app.store import Idempotent, SessionRecord, Store, TripRecord, TurnRecord
from schemas import (
    DEFAULT_MODE,
    Candidate,
    ChangeProposal,
    ConditionCheck,
    ConditionLedger,
    ConditionPatch,
    DecisionResult,
    DemoInject,
    DemoInjectResult,
    Destination,
    DestinationResult,
    DestinationSet,
    ErrorCode,
    Itinerary,
    ItineraryCreate,
    MetricEvent,
    ModeChange,
    ModeChangeResult,
    Observed,
    PendingQuestion,
    ProposalSummary,
    ProposalResult,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    SessionState,
    Trip,
    TripCondition,
    TripConditionInput,
    TripCreate,
    TripEnd,
    TripSummary,
    Turn,
    TurnCancel,
    TurnCreate,
    TurnReply,
    UnderstandContext,
)
from travel.taste import MOODS

log = logging.getLogger(__name__)

LIVE_TURN_STATES = ("processing", "speaking")
DECISION_STATUS = {"approve": "approved", "reject": "rejected"}
MAX_CANDIDATES = 5
NO_PROPOSAL_REASONS = ("no_violation", "no_solution")  # M5 NoProposal.reason: 상황은 봤고 낼 변경안이 없다

Maybe = Union[Any, Awaitable[Any]]
# 계산 콜백. 모양은 server/stubs의 M4·M5 시그니처를 따른다.
RecommendFn = Callable[[ConditionLedger], Maybe]           # m4.recommend(snapshot, saved, prefs) -> List[Candidate]
PlanFn = Callable[[List[str], ConditionLedger], Maybe]     # m5.plan(stops, snapshot) -> Itinerary
ReplanFn = Callable[[Dict[str, Any], Itinerary, ConditionLedger], Maybe]  # m5.replan(...) -> ProposalDraft
ResolveFn = Callable[[str, Optional[str], Optional[str]], List[dict]]  # m5.resolve_destination(trip_id, query, place_id)
SummaryFn = Callable[[Trip], TripSummary]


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
REST_ENGINE_TIMEOUT_S = 1.0  # REST 추천·코스 초안·되돌리기 계산 한 번의 제한 시간(Core.engine_timeout_s 기본값). 음성은 pipeline.ENGINE_TIMEOUT_S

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
    """서버 종료 때 부른다. 줄 선 호출은 취소하고, 도는 스레드는 기다리지 않는다(결과는 이미 버려졌다)."""
    global _engine_pool
    with _engine_lock:
        pool, _engine_pool = _engine_pool, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def engine_stats() -> Dict[str, int]:
    """끊고 버린 엔진 호출 수(로그와 같은 값). abandoned_running이 ENGINE_POOL_SIZE에 가까우면 풀이 곧 찬다.
    pool_size는 풀 크기, rest_timeouts는 REST 계산 시간 초과 누적 횟수."""
    with _engine_lock:
        return {**_engine_stats, "pool_size": ENGINE_POOL_SIZE}


def _abandoned(name: str, future: Any, reason: str) -> None:
    """제한 시간 초과·취소로 결과를 버린 호출을 센다. 아직 줄에 있으면 취소되어 스레드를 차지하지 않는다."""
    queued = future.cancel()
    with _engine_lock:
        _engine_stats["abandoned_total"] += 1
        if not queued:
            _engine_stats["abandoned_running"] += 1
        running, total = _engine_stats["abandoned_running"], _engine_stats["abandoned_total"]
    if not queued:
        future.add_done_callback(_abandoned_finished)
    log.warning("엔진 호출 %s를 %s로 버렸습니다(줄에서 취소=%s). 버리고 아직 도는 호출 %d/%d, 누적 %d",
                name, reason, queued, running, ENGINE_POOL_SIZE, total)


def _abandoned_finished(_future: Any) -> None:
    with _engine_lock:
        _engine_stats["abandoned_running"] -= 1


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


def _stale(request_id: Optional[str], current: int, what: str) -> ApiError:
    return ApiError(ErrorCode.STALE_VERSION, what + " 버전이 바뀌었습니다", request_id, current_version=current)


# ---------------------------------------------------------------------------
# Work: 한 번의 반영에서 생기는 쓰기·이벤트를 모은다
# ---------------------------------------------------------------------------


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
        return record.copy() if record else None

    def put_trip(self, record: TripRecord) -> None:
        self._trips[record.trip.id] = record.copy()

    def trips_for_session(self, session_id: str) -> List[TripRecord]:
        merged = {r.trip.id: r.copy() for r in self.store.trips_for_session(session_id)}
        merged.update({k: r.copy() for k, r in self._trips.items() if r.trip.session_id == session_id})
        return list(merged.values())

    def session(self, session_id: str) -> SessionRecord:
        """세션 상태. 처음 보는 세션이면 DEFAULT_MODE(daily)로 등록한다(이 Work를 반영할 때 저장된다)."""
        if session_id in self._sessions:
            return self._sessions[session_id].copy()
        record = self.store.get_session(session_id)
        if record is None:
            record = SessionRecord(session_id, DEFAULT_MODE, 1, clock.now())
            self._sessions[session_id] = record.copy()
        return record.copy()

    def put_session(self, record: SessionRecord) -> None:
        self._sessions[record.session_id] = record.copy()

    def proposal(self, proposal_id: str) -> Optional[ChangeProposal]:
        return self._proposals.get(proposal_id) or self.store.get_proposal(proposal_id)

    def put_proposal(self, proposal: ChangeProposal) -> None:
        self._proposals[proposal.id] = proposal

    def proposals_for_trip(self, trip_id: str) -> List[ChangeProposal]:
        merged = {p.id: p for p in self.store.proposals_for_trip(trip_id)}
        merged.update({k: p for k, p in self._proposals.items() if p.trip_id == trip_id})
        return list(merged.values())

    def turn(self, turn_id: str) -> Optional[TurnRecord]:
        if turn_id in self._turns:
            return self._turns[turn_id].copy()
        record = self.store.get_turn(turn_id)
        return record.copy() if record else None

    def put_turn(self, record: TurnRecord) -> None:
        self._turns[record.turn.id] = record.copy()

    def turns_for_session(self, session_id: str) -> List[TurnRecord]:
        merged = {r.turn.id: r.copy() for r in self.store.turns_for_session(session_id)}
        merged.update({k: r.copy() for k, r in self._turns.items() if r.turn.session_id == session_id})
        return list(merged.values())

    def tombstone(self, turn_id: str) -> Optional[str]:
        return self._tombstones.get(turn_id) or self.store.turn_tombstone(turn_id)

    def put_tombstone(self, turn_id: str, reason: str) -> None:
        if self.tombstone(turn_id) is None:
            self._tombstones[turn_id] = reason

    def idempotent(self, key: str) -> Optional[Idempotent]:
        return self._idempotent.get(key) or self.store.get_idempotent(key)

    def put_idempotent(self, key: str, record: Idempotent) -> None:
        self._idempotent[key] = record

    def publish(self, session_id: str, type_: str, data: Any, request_id: Optional[str]) -> None:
        # 모양을 지금 검증한다. 반영 전에 실패해야 일부만 남지 않는다.
        ws_event.validate_python({"type": type_, "data": data, "request_id": request_id,
                                  "session_id": session_id, "seq": 0})
        self._events.append((session_id, type_, data, request_id))

    def metric(self, event: MetricEvent) -> None:
        self._metrics.append(event)

    def commit(self, bus: EventBus, metrics: MetricStore) -> None:
        """검사가 모두 끝난 뒤에만 부른다. 저장소에 옮긴 다음 이벤트를 발행한다."""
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
    record = w.session(session_id)
    trip = _active_trip(w, session_id)
    return SessionState(session_id=session_id, mode=record.mode, mode_version=record.mode_version,
                        active_trip_id=trip.trip.id if trip else None, updated_at=record.updated_at)


def _set_mode(w: Work, session_id: str, mode: str, origin: Optional[str]) -> bool:
    """모드를 바꾼다. 같은 모드면 아무것도 하지 않는다(버전·이벤트 없음). 바꿨으면 True."""
    record = w.session(session_id)
    if record.mode == mode:
        return False
    previous = record.mode
    record.mode, record.mode_version, record.updated_at = mode, record.mode_version + 1, clock.now()
    w.put_session(record)
    w.publish(session_id, "mode.changed",
              {"session": _session_state(w, session_id), "previous_mode": previous}, origin)
    return True


def _op_create_trip(w: Work, session_id: str, origin: str) -> Trip:
    # 세션당 진행 중 여행 1개. 턴은 세션으로 여행을 찾는다(turn_context).
    if _active_trip(w, session_id) is not None:
        raise ApiError(ErrorCode.INVALID_STATE, "이 세션에 이미 진행 중인 여행이 있습니다", origin)
    trip_id = "trip-" + uuid.uuid4().hex
    trip = Trip(id=trip_id, session_id=session_id, status="active", condition_version=1,
                itinerary_id="itinerary-" + trip_id[5:], itinerary_version=0, started_at=clock.now())
    w.put_trip(TripRecord(trip=trip, ledger=ConditionLedger(trip_id=trip_id, version=1, conditions=[])))
    return trip


def _op_start_trip(w: Work, session_id: str, origin: str) -> Trip:
    """여행 시작(POST /v1/trips): 여행을 만들고 모드도 travel로 바꾼다(옛 화면 흐름 유지)."""
    trip = _op_create_trip(w, session_id, origin)
    _set_mode(w, session_id, "travel", origin)
    return trip


def _op_set_mode(w: Work, session_id: str, mode: str, origin: str) -> ModeChangeResult:
    """모드 변경(PUT mode, 음성 set_mode·start_travel). 즉시 바꾼다. travel로 가는데 진행 중 여행이 없으면
    새로 만든다. travel에서 나가도 진행 중 여행은 그대로 둔다(여행을 둘지 묻는 질문은 서버 ②)."""
    if mode == "travel" and _active_trip(w, session_id) is None:
        _op_create_trip(w, session_id, origin)
    _set_mode(w, session_id, mode, origin)
    active = _active_trip(w, session_id)
    return ModeChangeResult(session=_session_state(w, session_id), trip=active.trip if active else None)


def _set_trip(w: Work, record: TripRecord, **update: Any) -> None:
    record.trip = record.trip.model_copy(update=update)
    w.put_trip(record)


def _resolve(w: Work, proposal: ChangeProposal, status: str, origin: Optional[str],
             itinerary_version: Optional[int] = None, input_mode: Optional[str] = None) -> ChangeProposal:
    proposal = proposal.model_copy(update={"status": status})
    w.put_proposal(proposal)
    record = w.trip(proposal.trip_id)
    w.publish(record.trip.session_id, "proposal.resolved", {
        "trip_id": proposal.trip_id, "proposal_id": proposal.id, "status": status,
        "itinerary_version": itinerary_version, "input_mode": input_mode,
    }, origin)
    return proposal


def _close_open_proposals(w: Work, trip_id: str, status: str, origin: Optional[str],
                          keep: Optional[str] = None) -> None:
    for proposal in w.proposals_for_trip(trip_id):
        if proposal.status == "open" and proposal.id != keep:
            _resolve(w, proposal, status, origin)


def changed_keys(sets: Sequence[TripConditionInput], removes: Sequence[str]) -> List[str]:
    return sorted({c.key for c in sets} | set(removes))


def _check_mood(sets: Sequence[TripConditionInput], origin: Optional[str]) -> None:
    """mood는 닫힌 목록(travel/taste.MOODS)만 받는다. 값 없이 "상관없음"(stated_unlimited)은 된다."""
    for c in sets:
        if c.key != "mood" or (c.value is None and c.stated_unlimited):
            continue
        if not isinstance(c.value, str) or c.value not in MOODS:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "mood는 {} 중 하나여야 합니다".format(", ".join(MOODS)), origin)


def apply_patch(ledger: ConditionLedger, sets: Sequence[TripConditionInput], removes: Sequence[str],
                now: datetime, origin: Optional[str] = None) -> ConditionLedger:
    """조건 변경을 적용한 다음 원장(순수 함수). 입력을 바꾸지 않고, 같은 입력이면 같은 결과를 낸다.

    set·remove한 키는 지우고 set한 조건을 version = ledger.version + 1, updated_at = now로 뒤에 붙인다.
    버전 검사·저장·이벤트는 하지 않는다(_op_patch_conditions·TurnOps.patch_conditions 몫).
    """
    _check_mood(sets, origin)  # REST와 말이 모두 여기를 지난다
    version = ledger.version + 1
    changed = set(changed_keys(sets, removes))
    kept = [c.model_copy(deep=True) for c in ledger.conditions if c.key not in changed]
    added = [TripCondition(**c.model_dump(), updated_at=now, version=version) for c in sets]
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


def _same(current: Any, new: TripConditionInput) -> bool:
    return (current is not None and current.value == new.value and current.scope == new.scope
            and current.stated_unlimited == new.stated_unlimited and current.margin_min == new.margin_min)


def effective_change(ledger: ConditionLedger, sets: Sequence[TripConditionInput],
                     removes: Sequence[str]) -> Tuple[List[TripConditionInput], List[str]]:
    """실제로 바뀌는 것만 남긴다: 같은 값을 다시 설정, 없는 키 삭제는 뺀다."""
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
    sets, removes = effective_change(record.ledger, sets, removes)
    if not sets and not removes:
        return record.ledger  # 바뀌는 것이 없다: 버전·변경안·후보 목록·이벤트 모두 그대로(음성 경로와 같은 기준)
    ledger = apply_patch(record.ledger, sets, removes, clock.now(), origin)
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


def _op_set_candidates(w: Work, trip_id: str, condition_version: int, candidates: Sequence[Candidate],
                       origin: str, publish: bool) -> RecommendResponse:
    """condition_version은 계산이 읽은 원장 버전. 그사이 원장이 바뀌었으면 반영하지 않는다."""
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    if condition_version != record.ledger.version:
        raise _stale(origin, record.ledger.version, "조건 원장")
    list_version = (record.trip.list_version or 0) + 1
    ranked = [c.model_copy(update={"list_version": list_version}) for c in candidates[:MAX_CANDIDATES]]
    response = RecommendResponse(list_version=list_version, condition_version=condition_version,
                                 candidates=ranked, shortage=len(ranked) < MAX_CANDIDATES)
    record.candidates = ranked
    record.candidates_condition_version = condition_version  # 이 목록을 계산한 조건 원장 버전
    _set_trip(w, record, list_version=list_version)
    if publish:  # 음성 턴으로 만든 목록은 WS로 알린다. REST는 응답으로 받는다
        w.publish(record.trip.session_id, "candidates.ready",
                  {**response.model_dump(), "trip_id": trip_id}, origin)
    return response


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


def new_proposal_id() -> str:
    return "proposal-" + uuid.uuid4().hex


def _open_proposal(w: Work, record: TripRecord, origin: str, trigger: str, reason: str,
                   proposed: Itinerary, diff: Any = None, violations: Sequence[ConditionCheck] = (),
                   proposal_id: Optional[str] = None, situation_version: Optional[int] = None) -> ChangeProposal:
    """situation_version은 계산을 시작할 때 읽은 값. 그 뒤에 상황이 들어왔으면 낡은 판정이라 열지 않는다."""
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
    )
    w.put_proposal(proposal)
    w.publish(trip.session_id, "proposal.open", {"trip_id": trip.id, "proposal": proposal}, origin)
    return proposal


def _op_open_itinerary(w: Work, trip_id: str, list_version: Optional[int], candidate_ids: Sequence[str],
                       proposed: Itinerary, origin: str, proposal_id: Optional[str] = None,
                       situation_version: Optional[int] = None) -> ChangeProposal:
    record = _require_trip(w, trip_id, origin)
    _require_travel(w, record.trip.session_id, origin)
    current = record.trip.list_version
    if current is None or list_version != current:
        raise _stale(origin, current or 0, "후보 목록")
    _require_list_matches_ledger(record, origin)
    _stops(record, candidate_ids, origin)
    return _open_proposal(w, record, origin, "user", "코스 초안", proposed, proposal_id=proposal_id,
                          situation_version=situation_version)


def _stops(record: TripRecord, candidate_ids: Sequence[str], origin: Optional[str]) -> List[str]:
    by_id = {c.id: c for c in record.candidates}
    unknown = [c for c in candidate_ids if c not in by_id]
    if unknown or not candidate_ids:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "현재 후보 목록에 없는 후보: " + ", ".join(unknown), origin)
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


def _op_open_situation(w: Work, trip_id: str, base_version: int, kind: str, draft: Dict[str, Any],
                       origin: str) -> ChangeProposal:
    """상황(비·지연·영업시간·휴식) 변경안. draft는 M5 replan의 ProposalDraft이고, base_version은 계산이 읽은
    확정 버전이다."""
    record = _require_trip(w, trip_id, origin)
    if base_version != record.trip.itinerary_version:
        raise _stale(origin, record.trip.itinerary_version, "일정")
    return _open_proposal(w, record, origin, kind, draft.get("reason") or "상황 변경",
                          Itinerary.model_validate(draft["proposed"]), draft.get("diff"),
                          [ConditionCheck.model_validate(v) for v in draft.get("violations", [])])


def _op_apply_situation(w: Work, record: TripRecord, origin: str) -> None:
    """상황이 반영됐다: 계산 중 표시를 풀고, 그 전에 계산한 변경안을 닫고 이후에 열리지 않게 한다."""
    record.situation_version += 1
    record.situation_pending = False
    w.put_trip(record)
    _close_open_proposals(w, record.trip.id, "stale", origin)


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


def _dismiss_question(w: Work, session_id: str, proposal_id: str) -> None:
    """보류한 변경안을 묻고 있던 질문을 지운다. 변경안은 열려 있어 열림 검사로는 걸러지지 않는다.
    (승인·거절·stale·cancelled는 변경안이 닫혀 _valid_question이 버린다.)"""
    last = _last_applied(w, session_id)
    question = last.reply.pending_question if last and last.reply else None
    if question is not None and question.proposal_id == proposal_id:
        last.question_dismissed = True
        w.put_turn(last)


def _op_end_trip(w: Work, trip_id: str, origin: str, summarize: SummaryFn) -> TripSummary:
    """종료 규칙(schemas.TripEnd). 이미 끝난 여행이면 처음 요약을 replayed=true로.
    trip 조건 만료·visit_record 생성은 아직 없다(요약은 summarize가 만든다)."""
    record = _require_trip(w, trip_id, origin, active=False)
    if record.trip.status != "active":
        done = w.idempotent("end:" + trip_id)
        return done.result.model_copy(update={"replayed": True})
    _set_trip(w, record, status="ended", ended_at=clock.now())
    if w.session(record.trip.session_id).mode == "travel":
        _set_mode(w, record.trip.session_id, "daily", origin)  # 여행을 끝내면 일상으로(care는 그대로 둔다)
    _close_open_proposals(w, trip_id, "cancelled", origin)
    # 처리 중인 턴을 취소한다. 종료를 말한 턴(같은 request_id) 자신은 두고 결과를 반영하게 한다.
    for turn in w.turns_for_session(record.trip.session_id):
        if turn.turn.state == "processing" and turn.turn.request_id != origin:
            _cancel(w, turn.turn.id, "new_request", origin)
    summary = summarize(record.trip).model_copy(update={"trip": record.trip, "replayed": False})
    w.put_idempotent("end:" + trip_id, Idempotent(origin, summary))
    return summary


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
                now: datetime) -> "Projection":
        """조건 변경을 반영했을 때의 원장(잠금 밖, 저장하지 않는다). 계산은 projection.ledger로 하고,
        반영은 commit_turn 안에서 ops.patch_conditions(projection)으로 이 원장을 그대로 저장한다.

        now는 부르는 쪽이 준다(파이프라인은 TurnContext.now: turn_context가 잠금 안에서 한 번 읽은 시각).
        그래서 route는 시계를 읽지 않는 순수 함수로 남는다."""
        if self.ledger.version != self.condition_version:
            raise ValueError("basis의 원장과 조건 버전이 다릅니다")
        ledger = apply_patch(self.ledger, sets, removes, now)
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
# 모든 질문 공통: 물은 턴이 취소되지 않았고(speaking 중 취소 포함) 처음 물은 지 TTL 이내.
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
}


def _same_question(a: Optional[PendingQuestion], b: Optional[PendingQuestion]) -> bool:
    """같은 질문을 다시 묻는가. question_id만으로는 부족하다(승인 질문은 변경안이 달라도 ID가 같다)."""
    if a is None or b is None:
        return False
    key = ("question_id", "kind", "proposal_id", "target_id", "condition_key")
    return all(getattr(a, k) == getattr(b, k) for k in key)


def _valid_question(w: "Work", last: Optional[TurnRecord], trip: Optional[TripRecord],
                    barge_in: bool = False, mode_version: Optional[int] = None
                    ) -> Tuple[Optional[PendingQuestion], Optional[str], bool]:
    """가장 최근에 반영된 턴의 질문이 아직 유효하면 (질문, None, 끊김), 아니면 (None, 버린 이유, False).
    질문이 처음부터 없으면 (None, None, False).

    끊긴 질문(물은 턴이 말하는 중 취소됨)은 끊은 그 턴, 곧 barge_in=true인 지금 턴에게만 유효하다.
    그 밖의 턴에게는 버린다. 끊김 표시는 파이프라인이 응답에 질문을 다시 실을지 정할 때 쓴다."""
    question = last.reply.pending_question if last and last.reply else None
    if question is None:
        return None, None, False
    if last.question_dismissed:
        return None, "dismissed", False
    interrupted = last.turn.state == "cancelled"
    if interrupted and not barge_in:
        return None, "turn_cancelled", False
    asked_at = last.question_asked_at if last.question_asked_at is not None else last.applied_at
    if asked_at is not None and clock.monotonic() - asked_at > PENDING_QUESTION_TTL_S:
        return None, "expired", False
    rules = QUESTION_RULES.get(question.kind, ("trip", "mode"))
    if "proposal" in rules:
        if question.proposal_id is None:
            return None, "no_target", False
        asked = w.proposal(question.proposal_id)
        if asked is None or asked.status != "open":
            return None, "proposal_closed", False  # 화면에서 먼저 처리했거나 stale·cancelled
    if "trip" in rules and (trip is None or last.asked_trip_id != trip.trip.id):
        return None, "other_trip", False
    if "list" in rules and (trip is None or last.asked_list_version != trip.trip.list_version):
        return None, "list_changed", False
    if "conditions" in rules and (trip is None or last.asked_condition_version != trip.ledger.version):
        return None, "condition_version_changed", False
    if "mode" in rules and mode_version is not None and last.asked_mode_version != mode_version:
        return None, "mode_changed", False  # 모드가 바뀌었다(다시 돌아와도 mode_version이 올랐으므로 되살아나지 않는다)
    return question, None, interrupted


def _last_applied(w: "Work", session_id: str) -> Optional[TurnRecord]:
    applied = [r for r in w.turns_for_session(session_id) if r.applied_seq is not None]
    return max(applied, key=lambda r: r.applied_seq, default=None)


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
    list_condition_version: Optional[int] = None  # 지금 후보 목록을 계산한 조건 원장 버전(목록이 없으면 None)
    itinerary_version: int = 0              # 확정 일정 버전(0이면 확정본 없음)
    # 직전 질문을 proposal_closed로 버렸을 때 닫힌 까닭. "conditions_changed"면 그 변경안이 stale이고
    # 변경안의 condition_version이 지금 조건 원장 버전과 다르다(조건 변경으로 닫힘). 그 밖(다른 변경안 승인으로
    # stale, 화면에서 결정, 여행 종료)은 None. 까닭은 상태가 아니라 버전으로 판정한다.
    dropped_reason: Optional[str] = None
    mode: str = "travel"                    # 지금 세션 모드(turn_context가 잠금 안에서 읽는다)

    def understand_context(self) -> UnderstandContext:
        """M2 understand()에 넘기는 읽기 전용 스냅샷."""
        return UnderstandContext(
            session_id=self.turn.session_id,
            trip_id=self.trip.id if self.trip else None,
            conditions=list(self.basis.ledger.conditions) if self.basis else [],
            open_proposals=[ProposalSummary(id=p.id, trigger=p.trigger, reason=p.reason)
                            for p in self.open_proposals],
            candidate_ids=[c.id for c in self.candidates],
            tts_active=self.barge_in,
            pending_question=self.pending_question,
            mode=self.mode,
        )


@dataclass
class TurnOps:
    """commit_turn 안에서만 쓰는 내부 연산 묶음. origin은 턴의 request_id, 버전은 Basis에서 시작한다."""

    w: Work
    turn: Turn
    basis: Optional[Basis]  # 진행 중 여행이 없는 턴(여행 시작·모드 변경)은 None. 여행 연산은 basis가 있어야 한다
    versions: Dict[str, Optional[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.basis is not None:
            self.versions = {"condition": self.basis.condition_version, "list": self.basis.list_version,
                             "itinerary": self.basis.itinerary_version}

    @property
    def origin(self) -> str:
        return self.turn.request_id

    def set_mode(self, mode: str) -> ModeChangeResult:
        """모드를 바꾼다(여행 시작 포함). 버튼 PUT /v1/sessions/{id}/mode와 같은 연산."""
        return _op_set_mode(self.w, self.turn.session_id, mode, self.origin)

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
                       proposal_id: Optional[str] = None) -> ChangeProposal:
        """proposal_id는 응답의 승인 질문이 가리키도록 미리 정한 ID(new_proposal_id)."""
        return _op_open_itinerary(self.w, self.basis.trip_id, self.versions["list"], candidate_ids, proposed,
                                  self.origin, proposal_id, self.basis.situation_version)

    def open_revert(self, draft: Dict[str, Any], target_version: Optional[int] = None) -> ChangeProposal:
        return _op_open_revert(self.w, self.basis.trip_id, self.versions["itinerary"], target_version, draft,
                               self.origin, self.basis.situation_version)

    def decide(self, proposal_id: str, decision: str) -> DecisionResult:
        """승인 대상은 미리 app/approval.resolve_approval_target으로 정한다."""
        result = _op_decide(self.w, proposal_id, self.origin, self.versions["itinerary"], decision,
                            self.turn.input_mode)
        if result.itinerary is not None:
            self.versions["itinerary"] = result.itinerary.version
        return result

    def end_trip(self, summarize: SummaryFn) -> TripSummary:
        return _op_end_trip(self.w, self.basis.trip_id, self.origin, summarize)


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
        return self._run(body.request_id, fingerprint("trip.create", body),
                         lambda w: _op_start_trip(w, body.session_id, body.request_id))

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
                         lambda w: _op_set_mode(w, session_id, body.mode, body.request_id))

    def get_ledger(self, trip_id: str) -> ConditionLedger:
        with self.store.transaction():
            return _require_trip(self._work(), trip_id, None, active=False).ledger

    def patch_conditions(self, trip_id: str, body: ConditionPatch) -> ConditionLedger:
        return self._run(body.request_id, fingerprint("conditions.patch", body, trip_id=trip_id),
                         lambda w: _op_patch_conditions(w, trip_id, body.base_version, body.set, body.remove,
                                                        body.request_id))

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

    async def create_itinerary(self, body: ItineraryCreate, plan: PlanFn) -> ProposalResult:
        """코스 초안. 승인 전에는 확정 일정을 바꾸지 않는다."""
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
        proposed = await _rest_engine(plan, stops, snapshot, timeout_s=self.engine_timeout_s,
                                      request_id=body.request_id)  # 잠금 밖(동기 함수는 엔진 스레드)
        return self._run(body.request_id, fp, lambda w: ProposalResult(proposal=_op_open_itinerary(
            w, body.trip_id, body.list_version, body.candidate_ids, proposed, body.request_id,
            situation_version=seen)))

    async def revert(self, trip_id: str, body: RevertRequest, replan: ReplanFn) -> ProposalResult:
        """되돌리기안은 지금 조건·시각으로 다시 계산한다(M5 replan). 옛 확정본을 그대로 복사하지 않는다."""
        fp = fingerprint("revert", body, trip_id=trip_id)

        def read(w: Work):
            record = _require_trip(w, trip_id, body.request_id)
            _require_travel(w, record.trip.session_id, body.request_id)
            target = _revert_target(record, body.base_version, body.target_version, body.request_id)
            return target, record.ledger, record.situation_version

        replayed, value = self._read(body.request_id, fp, read)
        if replayed is not None:
            return replayed
        target, snapshot, seen = value
        event = {"kind": "revert", "target_version": target.version}
        draft = await _rest_engine(replan, event, target, snapshot, timeout_s=self.engine_timeout_s,
                                   request_id=body.request_id)  # 잠금 밖(동기 함수는 엔진 스레드)
        return self._run(body.request_id, fp, lambda w: ProposalResult(proposal=_op_open_revert(
            w, trip_id, body.base_version, body.target_version, draft, body.request_id, situation_version=seen)))

    async def inject_situation(self, body: DemoInject, replan: ReplanFn) -> DemoInjectResult:
        """상황 주입. 요청에 여행 ID가 없어, 진행 중이고 확정 코스가 있는 여행이 1개일 때 그 여행에 적용한다
        (0개면 접수만, 2개 이상이면 VALIDATION_ERROR). params 검사와 여행 문맥 반영은 M5 replan이 한다.
        여행 모드 밖의 여행은 대상이 아니다: 확정 코스가 있는 여행이 모두 모드 밖이면 INVALID_STATE이고 아무것도
        반영하지 않는다. 계산하는 동안 모드를 벗어나면 상황은 반영하되 변경안은 열지 않는다.

        상황이 들어오면 그 전에 계산한 열린 변경안은 stale로 닫고(버전은 올리지 않는다), 확정 코스를 기준으로
        새 변경안을 연다. 낼 변경안이 없어도(NoProposal, 오류가 아니다) 닫는다. params가 틀리면 그대로 둔다.
        계산하는 동안은 승인과 다른 주입을 받지 않는다."""
        fp = fingerprint("demo.inject", body)
        result = DemoInjectResult(request_id=body.request_id, kind=body.kind)

        def read(w: Work):
            records = [w.trip(i) for i in self._trip_ids]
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
            return await self._apply_situation(body, fp, result, replan, trip_id, current, snapshot)
        finally:
            with self.store.transaction():  # 성공하면 이미 풀었다. 실패·취소면 여기서 푼다
                w = self._work()
                record = w.trip(trip_id)
                if record is not None and record.situation_pending:
                    record.situation_pending = False
                    w.put_trip(record)
                    self._commit(w)

    async def _apply_situation(self, body: DemoInject, fp: str, result: DemoInjectResult, replan: ReplanFn,
                               trip_id: str, current: Itinerary, snapshot: ConditionLedger) -> DemoInjectResult:
        event = {"kind": body.kind, "params": body.params, "current": current}
        draft = None
        try:
            draft = await call_engine(replan, event, current, snapshot, timeout_s=self.engine_timeout_s)  # 잠금 밖
        except asyncio.TimeoutError:
            self._situation_applied(trip_id, body.request_id)  # 버려진 계산이 상황을 반영했을 수 있다
            raise ApiError(ErrorCode.PROVIDER_UNAVAILABLE, "엔진 계산 시간이 초과됐습니다", body.request_id)
        except ApiError as error:
            if getattr(error, "reason", None) not in NO_PROPOSAL_REASONS:
                # 값이 틀리면 아무것도 반영하지 않은 것이다. 그 밖의 실패는 반영한 뒤일 수 있다
                if error.code not in (ErrorCode.VALIDATION_ERROR, ErrorCode.NOT_FOUND):
                    self._situation_applied(trip_id, body.request_id)
                error.request_id = body.request_id
                raise

        def op(w: Work) -> DemoInjectResult:
            record = _require_trip(w, trip_id, body.request_id)
            w.publish(record.trip.session_id, "situation.detected", {
                "trip_id": trip_id, "kind": body.kind, "simulated": True, "itinerary_version": current.version,
                "basis_time": clock.trip_now(trip_id), "details": {},
            }, body.request_id)
            _op_apply_situation(w, record, body.request_id)
            if draft is not None and _takes_situation(w, record):
                _op_open_situation(w, trip_id, current.version, body.kind, draft, body.request_id)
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
        return self._run(request_id, fp, lambda w: _op_decide(
            w, proposal_id, request_id, base_version, decision, input_mode, itinerary_id))

    def end_trip(self, trip_id: str, body: TripEnd, summarize: SummaryFn) -> TripSummary:
        return self._run(body.request_id, fingerprint("trip.end", body, trip_id=trip_id),
                         lambda w: _op_end_trip(w, trip_id, body.request_id, summarize))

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
                        text=body.text, created_at=clock.now())
            if body.supersedes:
                _cancel(w, body.supersedes, "barge_in" if body.barge_in else "new_request", body.request_id)
            else:
                self._note_missing_supersedes(w, body)
            w.put_turn(TurnRecord(turn=turn, observed=body.observed, barge_in=body.barge_in,
                                  t_utterance_end=body.t_utterance_end, accepted_at=clock.monotonic()))
            w.put_idempotent("request:" + body.request_id, Idempotent(fp, turn))
            _publish_turn(w, turn, body.request_id)
            self._commit(w)
            return turn, True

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
            last = _last_applied(w, session_id)
            session = w.session(session_id)
            mode = session.mode
            pending, dropped, interrupted = _valid_question(w, last, trip, record.barge_in, session.mode_version)
            dropped_reason = _closed_reason(w, last.reply.pending_question.proposal_id) \
                if dropped == "proposal_closed" else None
            return TurnContext(
                turn=record.turn, observed=record.observed, barge_in=record.barge_in,
                t_utterance_end=record.t_utterance_end, accepted_at=record.accepted_at,
                trip=trip.trip if trip else None, basis=basis, open_proposals=proposals,
                candidates=candidates,
                pending_question=pending, dropped_question=dropped, question_interrupted=interrupted,
                now=clock.now(),
                list_condition_version=trip.candidates_condition_version if trip else None,
                itinerary_version=trip.trip.itinerary_version if trip else 0,
                dropped_reason=dropped_reason,
                mode=mode,
            )

    def snapshot(self, trip_id: str) -> Basis:
        """턴 처리를 시작할 때 부른다. 돌려받은 Basis를 commit_turn에 그대로 넘긴다."""
        with self.store.transaction():
            record = _require_trip(self._work(), trip_id, None, active=False)
            return Basis(trip_id, record.ledger.version, record.trip.list_version,
                         record.trip.itinerary_version, record.ledger, record.situation_version)

    def commit_turn(self, turn_id: str, basis: Optional[Basis], reply: TurnReply,
                    apply: Optional[Callable[[TurnOps], Any]] = None, session_level: bool = False) -> Any:
        """턴 결과를 반영한다. 계산은 이 호출 전에 끝낸다(잠금 밖).

        - 턴이 취소됐으면 apply를 실행하지 않고 TURN_CANCELLED(늦은 결과 버리기, 지표 기록).
        - apply 안의 연산은 basis의 버전을 base_version으로 쓴다. 그사이 다른 요청이 버전을 올렸으면 STALE_VERSION.
        - apply가 실패하면 아무것도 반영하지 않고 오류를 그대로 낸다. 턴은 processing으로 남으므로
          파이프라인이 fail_turn을 부른다.
        - session_level=True면 여행 없이(basis 없이) 세션 연산(여행 시작·모드 변경)만 반영한다.
        - 상태 이벤트를 먼저, 그 턴의 turn.state(speaking)를 마지막에 보낸다.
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
            # 반영 전 상태로 직전 질문을 본다: 아직 유효한 같은 질문을 다시 묻는 것이면 처음 물은 시각을 이어받는다.
            previous = _last_applied(w, record.turn.session_id)
            carried, _, _ = _valid_question(w, previous, _active_trip(w, record.turn.session_id), record.barge_in,
                                            w.session(record.turn.session_id).mode_version)
            result = None
            if apply is not None:
                if basis is None and not session_level:
                    raise ApiError(ErrorCode.INVALID_STATE, "상태를 바꾸는 턴 결과에는 basis가 필요합니다")
                if basis is not None:
                    trip = w.trip(basis.trip_id)
                    if trip is None or trip.trip.session_id != record.turn.session_id:
                        raise ApiError(ErrorCode.INVALID_STATE, "턴의 세션과 여행의 세션이 다릅니다",
                                       record.turn.request_id)
                result = apply(TurnOps(w, record.turn, basis))
            record = w.turn(turn_id)  # end_trip 같은 연산이 바꿨을 수 있다
            record.turn = record.turn.model_copy(update={"state": "speaking"})
            record.applied = True
            record.reply = reply
            record.applied_seq = next(self._applied_seq)
            record.applied_at = clock.monotonic()
            asked = _active_trip(w, record.turn.session_id)  # apply가 바꾼 뒤의 여행·후보 버전
            record.asked_trip_id = asked.trip.id if asked else None
            record.asked_list_version = asked.trip.list_version if asked else None
            record.asked_condition_version = asked.ledger.version if asked else None
            record.asked_mode_version = w.session(record.turn.session_id).mode_version
            if reply.pending_question is None:
                record.question_asked_at = None
            elif _same_question(reply.pending_question, carried):
                first_asked = previous.question_asked_at
                record.question_asked_at = first_asked if first_asked is not None else previous.applied_at
            else:
                record.question_asked_at = record.applied_at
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
