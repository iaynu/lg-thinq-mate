"""M6 상태 저장소. 상태(여행·조건 원장·후보 목록 버전·일정·변경안·턴·멱등 기록)는 M6만 가진다(통합 규칙 3).

`Store`는 저장소 인터페이스이고 `MemoryStore`가 지금 쓰는 메모리 구현이다.
DB로 바꿀 때는 `Store`를 구현하고 `transaction()`을 DB 트랜잭션(행 잠금)으로 만든다.
게이트·턴 로직(app/core.py)은 읽기·검사·쓰기를 모두 `transaction()` 안에서 하므로
같은 자원에 대한 요청이 겹쳐도 검사와 쓰기 사이에 다른 요청이 끼어들지 않는다.
쓰기는 app/core.py의 Work에 모았다가 검사가 모두 끝난 뒤에만 여기로 옮긴다(일부만 남지 않는다).
잠금은 프로세스 하나 안에서만 통한다. 서버는 워커 1개로 띄운다.
"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from threading import RLock
from typing import Any, Dict, Iterator, List, Optional

from schemas import Candidate, ChangeProposal, ConditionLedger, Itinerary, Observed, Trip, Turn, TurnReply


@dataclass
class TripRecord:
    trip: Trip
    ledger: ConditionLedger
    candidates: List[Candidate] = field(default_factory=list)  # 최신 후보 목록(list_version)
    itineraries: Dict[int, Itinerary] = field(default_factory=dict)  # 확정 버전 → 확정 일정
    # 후보 목록을 계산한 조건 원장 버전. 지금 원장 버전과 다르면 그 목록으로 번호 선택·코스 초안을 받지 않는다.
    candidates_condition_version: Optional[int] = None
    # 상황(비·지연 등) 주입. 조건·일정 버전을 올리지 않으므로 따로 센다. 반영할 때마다 올라가고,
    # 그 전에 읽고 계산한 변경안은 열지 않는다. pending은 주입을 계산 중(그동안 승인·다른 주입을 받지 않는다).
    situation_version: int = 0
    situation_pending: bool = False

    def copy(self) -> "TripRecord":
        return TripRecord(self.trip, self.ledger, list(self.candidates), dict(self.itineraries),
                          self.candidates_condition_version, self.situation_version, self.situation_pending)


@dataclass
class TurnRecord:
    turn: Turn
    cancel_reason: Optional[str] = None
    applied: bool = False  # 결과를 반영했는지. 반영 뒤의 취소는 음성만 멈춘 것이다
    # 생성 요청에서 받은 값. 대화 파이프라인이 턴을 처리할 때 읽는다(승인 대상 정하기·지표).
    observed: Observed = field(default_factory=Observed)
    barge_in: bool = False
    t_utterance_end: Optional[datetime] = None
    accepted_at: Optional[float] = None  # 접수한 순간의 단조 시계 값(clock.monotonic). 대기 구간 길이 측정용
    reply: Optional[TurnReply] = None    # 반영한 응답. 직전 질문(pending_question)을 여기서 찾는다
    applied_seq: Optional[int] = None    # 반영 순서. "가장 최근에 반영된 턴"을 고를 때 쓴다
    # 반영 순간의 값. 직전 질문이 아직 유효한지 거를 때 쓴다(core.turn_context).
    applied_at: Optional[float] = None         # 단조 시계(clock.monotonic). 질문 유효 시간 판정용
    asked_trip_id: Optional[str] = None        # 그때의 진행 중 여행
    asked_list_version: Optional[int] = None   # 그때의 후보 목록 버전
    asked_condition_version: Optional[int] = None  # 그때의 조건 원장 버전
    asked_mode_version: Optional[int] = None   # 그때의 세션 모드 버전. 모드가 바뀌면(돌아와도) 이전 질문은 버린다
    # 이 턴의 질문을 처음 물은 순간(단조 시계). 같은 질문을 다시 물으면(되묻기·재확인) 앞 턴의 값을 이어받아
    # 유효 시간이 다시 시작되지 않는다. 새 질문이면 applied_at과 같다. 질문이 없으면 None.
    question_asked_at: Optional[float] = None
    question_dismissed: bool = False  # 화면에서 그 변경안을 보류했다: 이 응답의 질문은 더 묻지 않은 것으로 본다

    def copy(self) -> "TurnRecord":
        return replace(self)


@dataclass
class SessionRecord:
    """세션 상태(M6). 모드와 모드 버전. 진행 중 여행은 여행 기록에서 찾는다(active_trip_id를 따로 저장하지 않는다)."""

    session_id: str
    mode: str
    mode_version: int
    updated_at: datetime

    def copy(self) -> "SessionRecord":
        return replace(self)


@dataclass
class Idempotent:
    """한 번 처리한 요청. 같은 키·같은 지문이면 `result`를 그대로 돌려준다."""

    fingerprint: str
    result: Any


class Store(ABC):
    @abstractmethod
    def transaction(self): ...

    # 여행
    @abstractmethod
    def get_trip(self, trip_id: str) -> Optional[TripRecord]: ...

    @abstractmethod
    def put_trip(self, record: TripRecord) -> None: ...

    @abstractmethod
    def trips_for_session(self, session_id: str) -> List[TripRecord]: ...

    # 세션
    @abstractmethod
    def get_session(self, session_id: str) -> Optional[SessionRecord]: ...

    @abstractmethod
    def put_session(self, record: SessionRecord) -> None: ...

    # 변경안
    @abstractmethod
    def get_proposal(self, proposal_id: str) -> Optional[ChangeProposal]: ...

    @abstractmethod
    def put_proposal(self, proposal: ChangeProposal) -> None: ...

    @abstractmethod
    def proposals_for_trip(self, trip_id: str) -> List[ChangeProposal]: ...

    @abstractmethod
    def proposals_created_by(self, request_id: str) -> List[ChangeProposal]: ...

    # 턴
    @abstractmethod
    def get_turn(self, turn_id: str) -> Optional[TurnRecord]: ...

    @abstractmethod
    def put_turn(self, record: TurnRecord) -> None: ...

    @abstractmethod
    def turns_for_session(self, session_id: str) -> List[TurnRecord]: ...

    @abstractmethod
    def tombstone_turn(self, turn_id: str, reason: str) -> None:
        """생성 요청보다 먼저 취소된 턴 ID. 뒤늦은 생성 요청을 TURN_CANCELLED로 거절할 때 본다."""

    @abstractmethod
    def turn_tombstone(self, turn_id: str) -> Optional[str]: ...

    # 멱등 기록. 키 공간: "request:<request_id>", "decision:<proposal_id>"
    @abstractmethod
    def get_idempotent(self, key: str) -> Optional[Idempotent]: ...

    @abstractmethod
    def put_idempotent(self, key: str, record: Idempotent) -> None: ...


class MemoryStore(Store):
    """프로세스 메모리 구현. 서버를 다시 시작하면 비워진다."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.clear()

    def clear(self) -> None:
        self._trips: Dict[str, TripRecord] = {}
        self._proposals: Dict[str, ChangeProposal] = {}
        self._sessions: Dict[str, SessionRecord] = {}
        self._turns: Dict[str, TurnRecord] = {}
        self._tombstones: Dict[str, str] = {}
        self._idempotent: Dict[str, Idempotent] = {}

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            yield

    def get_trip(self, trip_id):
        return self._trips.get(trip_id)

    def put_trip(self, record):
        self._trips[record.trip.id] = record

    def trips_for_session(self, session_id):
        return [r for r in self._trips.values() if r.trip.session_id == session_id]

    def get_session(self, session_id):
        return self._sessions.get(session_id)

    def put_session(self, record):
        self._sessions[record.session_id] = record

    def get_proposal(self, proposal_id):
        return self._proposals.get(proposal_id)

    def put_proposal(self, proposal):
        self._proposals[proposal.id] = proposal

    def proposals_for_trip(self, trip_id):
        return [p for p in self._proposals.values() if p.trip_id == trip_id]

    def proposals_created_by(self, request_id):
        return [p for p in self._proposals.values() if p.created_by_request_id == request_id]

    def get_turn(self, turn_id):
        return self._turns.get(turn_id)

    def put_turn(self, record):
        self._turns[record.turn.id] = record

    def turns_for_session(self, session_id):
        return [r for r in self._turns.values() if r.turn.session_id == session_id]

    def tombstone_turn(self, turn_id, reason):
        self._tombstones.setdefault(turn_id, reason)

    def turn_tombstone(self, turn_id):
        return self._tombstones.get(turn_id)

    def get_idempotent(self, key):
        return self._idempotent.get(key)

    def put_idempotent(self, key, record):
        self._idempotent[key] = record
