"""Travel 모드 스키마 원본 (contract v1 초안).

- 이 파일이 팀 전체 데이터 계약의 유일한 원본이다. openapi.json과 types.ts / events.ts는
  여기서 자동 생성한다. 손으로 고치지 않는다.
- 근거: 「길목 → Travel 모드 개정안 v0.3」 4-3 핵심 데이터 계약, 4-4 API, 4-5 경계별 계약.
- 변경 절차: 각 계약 주인이 PR로 작성 → 개발 A 승인 → 팀 공지. 경계를 넘는 변경은
  CONTRACT_VERSION을 올린다.
- 섹션마다 [주인]을 적었다. 0일차 회의에서 각 주인이 자기 섹션을 확정한다.
- 'TBD(0일차)' 표시는 문서에 근거가 없어 A가 임시로 정한 값이다. 회의에서 확정한다.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "1.0.0-draft"  # API 응답 헤더 `contract_version`에 그대로 넣는다.

ID = str


class Contract(BaseModel):
    """모든 계약 모델의 기반. 정의하지 않은 필드가 오면 거부한다(계약 위반 조기 발견)."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# 공통 오류 코드 [주인: A / M6]
# 실패는 이 코드로만 돌려준다(통합 규칙 6).
# ---------------------------------------------------------------------------


class ErrorCode(str, Enum):
    STALE_VERSION = "STALE_VERSION"          # 기반 버전이 현재 버전과 다름
    TURN_CANCELLED = "TURN_CANCELLED"        # 끼어들기·새 요청으로 취소된 턴의 늦은 결과
    PROPOSAL_NOT_OPEN = "PROPOSAL_NOT_OPEN"  # stale·cancelled 변경안, 또는 처리된 것과 반대 결정
    REQUEST_ID_REUSED = "REQUEST_ID_REUSED"  # 같은 request_id인데 본문이 다름
    AMBIGUOUS_TARGET = "AMBIGUOUS_TARGET"    # 열린 변경안이 여러 개라 승인 대상 불명확 → 되묻기
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    JOB_FAILED = "JOB_FAILED"                # 영상 분석 등 비동기 작업 실패
    INSUFFICIENT_CANDIDATES = "INSUFFICIENT_CANDIDATES"  # 실제 후보가 5개 미만(채우지 않음, R-16)
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"        # 외부 API 실패(M7)
    PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    INTERNAL = "INTERNAL"


class ErrorResponse(Contract):
    code: ErrorCode
    message: str
    request_id: Optional[ID] = None
    current_version: Optional[int] = None  # STALE_VERSION일 때 현재 버전을 알려 준다
    retryable: bool = False


# ---------------------------------------------------------------------------
# 조건 원장 [주인: A / M6, 판정 의미는 C / M4]
# ---------------------------------------------------------------------------

ConditionKey = str
"""명세 필수 8항목 + 사용자 조건. 알려진 값:
origin, return_by, max_distance, weather, hours, companions, parking, crowd,
place_type, walking, destination(C-12). 그 밖의 문자열도 허용한다."""

KNOWN_CONDITION_KEYS = (
    "origin", "return_by", "max_distance", "weather", "hours",
    "companions", "parking", "crowd", "place_type", "walking", "destination",
)


class TripCondition(Contract):
    key: ConditionKey
    value: Any
    scope: Literal["trip", "long_term"]
    source: Literal["utterance", "touch", "location", "api", "injected", "profile"]
    stated_unlimited: Optional[bool] = None  # 사용자가 '제한 없음'이라고 직접 말함
    margin_min: Optional[int] = Field(
        default=None,
        description="key == 'return_by'일 때만 사용. 기본 10분, 말로 변경 가능(C-2).",
    )
    updated_at: datetime
    version: int


class ConditionLedger(Contract):
    """GET /v1/trips/{id}/conditions 응답. 추천·코스·재계획·지표가 모두 이 사본(버전)을 참조한다."""

    trip_id: ID
    version: int
    conditions: List[TripCondition]


CheckState = Literal["met", "violated", "unknown", "not_applicable"]


class ConditionCheck(Contract):
    """[주인: C / M4] 판정 결과. 상태는 4개뿐이다."""

    key: str
    state: CheckState
    reason_code: str
    evidence: Optional[str] = None
    data_source: str
    fetched_at: datetime
    basis_time: datetime
    basis_clock: Literal["sim", "real"]
    flags: List[Literal["margin_short"]] = Field(
        default_factory=list,
        description="'충족이지만 여유 부족' 표시. 지표에서는 met으로 집계(C-2, C-5).",
    )


# ---------------------------------------------------------------------------
# 영상·찜 [주인: B / M3]
# ---------------------------------------------------------------------------

JobStatus = Literal["queued", "analyzing", "done", "failed"]


class JobState(Contract):
    status: JobStatus
    error: Optional[str] = None


class SavedContent(Contract):
    id: ID
    file_ref: str
    source_url: Optional[str] = None
    title: Optional[str] = None
    job: JobState


class Evidence(Contract):
    t_start: float
    t_end: float
    kind: Literal["speech", "ocr", "caption", "frame"]
    text: Optional[str] = None  # 외부 콘텐츠: 데이터로만 다루고 지시문에 섞지 않는다(R-07)


class ExtractedPlace(Contract):
    id: ID
    content_ids: List[ID]  # 같은 장소 1건에 콘텐츠 여러 개 연결 가능
    status: Literal["confirmed", "unconfirmed", "user_confirmed", "rejected"]
    place_id: Optional[str] = None  # 외부 결과는 저장하지 않고 place_id만 저장(K-02)
    name: str
    method: Literal["auto", "user_confirm"]
    source: Literal["video_analysis", "preloaded"] = "video_analysis"  # C-11
    evidence: List[Evidence] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 추천 [주인: C / M4]
# ---------------------------------------------------------------------------


class Taste(Contract):
    score: float
    reasons: List[str]


class Candidate(Contract):
    id: ID
    list_version: int
    place_id: str  # 장소 검색 결과에 있는 실제 장소만(R-16)
    rank: int
    origin: Literal[
        "saved_exact",       # 찜한 장소 그대로
        "preference",        # 취향 기반
        "similar_to",        # 비슷한 경험 대안
        "destination_area",  # 목적지 주변 AI 추천(C-12) — TBD(0일차): C가 이름 확정
        "preloaded",         # 미리 등록된 장소(C-11) — TBD(0일차)
    ]
    similar_to: Optional[ID] = None
    checks: List[ConditionCheck]
    taste: Taste  # 취향과 조건은 분리한다


# ---------------------------------------------------------------------------
# 일정·변경안 [주인: C / M5 계산, A / M6 버전·승인]
# ---------------------------------------------------------------------------


class Dwell(Contract):
    min: int
    max: int
    source: Literal["user", "estimate"]


class Stop(Contract):
    place_id: str
    arrive: datetime
    depart: datetime
    visited: Optional[bool] = None
    dwell: Dwell


class Itinerary(Contract):
    id: ID
    version: int
    status: Literal["draft", "confirmed", "superseded"]
    stops: List[Stop]
    condition_version: int  # 계산에 쓴 조건 원장 버전
    return_eta: datetime
    checks: List[ConditionCheck]
    route_ref: Optional[str] = None


ProposalStatus = Literal["open", "approved", "rejected", "stale", "cancelled"]


class ChangeProposal(Contract):
    id: ID
    base_version: int
    condition_version: int  # 계산에 쓴 조건 원장 버전. 현재 원장과 다르면 승인 불가(stale)
    trigger: Literal["user", "rain", "delay", "hours", "rest", "revert"]
    reason: str
    diff: Any  # TBD(0일차): 전후 차이 구조는 C(M5)와 UI-2가 확정
    violations: List[ConditionCheck]  # 조건 위반은 숨기지 않는다
    status: ProposalStatus


# ---------------------------------------------------------------------------
# 기억·지표 [주인: A / M6 저장, C / M4 집계]
# ---------------------------------------------------------------------------


class MemoryItem(Contract):
    id: ID
    kind: Literal["initial_pref", "explicit", "visit_record"]
    content: str
    deleted_at: Optional[datetime] = None


class MetricEvent(Contract):
    """1일차 stub부터 남긴다. 출처(source·origin)는 payload에 넣는다(13-6 보완 1)."""

    session_id: ID
    request_id: ID
    type: str
    input_mode: Literal["voice", "touch", "text"]
    simulated: bool
    result: Literal["ok", "fail", "timeout", "unknown"]
    t_utterance_end: Optional[datetime] = None
    t_first_response: Optional[datetime] = None
    t_result: Optional[datetime] = None
    payload: Dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 시뮬레이션 [주인: C / M5, 실행은 M6 프로세스 안(K-01)]
# ---------------------------------------------------------------------------


class VehicleState(Contract):
    lat: float
    lng: float
    heading: float
    progress: float
    moving: bool  # 주행 화면 전환에만 사용. 승인 판단에는 쓰지 않는다.
    speed_kmh: float
    t_sim: datetime


# ---------------------------------------------------------------------------
# 대화 턴 [주인: A / M6]
# 끼어들기 순서(K-03): ① M1 단말에서 TTS 즉시 중단 → ② speech_start → ③ UI가 cancel 호출
# → ④ M6가 이전 턴을 cancelled로 표시, 늦게 온 결과는 버린다.
# ---------------------------------------------------------------------------

TurnState = Literal["listening", "processing", "speaking", "done", "cancelled", "failed"]


class Turn(Contract):
    id: ID
    session_id: ID
    request_id: ID
    supersedes: Optional[ID] = None  # 이 턴이 대체하는 이전 턴 id
    state: TurnState
    input_mode: Literal["voice", "touch", "text"]
    text: Optional[str] = None
    created_at: datetime


# ---------------------------------------------------------------------------
# 대화 이해 [주인: A / M2]
# understand(text, ctx) -> Intent, render(template_id, values) -> text
# M2는 숫자를 만들지 않고, 상태를 바꾸지 않고, 승인을 확정하지 않는다.
# ---------------------------------------------------------------------------


class IntentType(str, Enum):
    START_TRAVEL = "start_travel"          # "여행 모드"
    RECOMMEND = "recommend"                # "찜한 곳 중 오늘 다녀올 만한 곳"
    SET_CONDITION = "set_condition"        # 조건 추가·정정(바뀐 조건만 슬롯에)
    SET_DESTINATION = "set_destination"    # 목적지 슬롯(C-12), 모호하면 되묻기
    SET_MARGIN = "set_margin"              # "여유 없어도 돼"(C-2)
    SELECT_CANDIDATE = "select_candidate"  # 후보 번호
    APPROVE = "approve"
    REJECT = "reject"
    HOLD = "hold"                          # 보류
    REVERT = "revert"                      # "아까 코스로"
    STOP_SUGGESTIONS = "stop_suggestions"  # "추천 그만"
    MORE_DETAILS = "more_details"          # 상위 2개 이후 나머지 요청(V-05) — TBD(0일차)
    REMEMBER = "remember"                  # 명시 기억 저장
    FORGET = "forget"                      # "그거 잊어줘"
    FIND_SIMILAR = "find_similar"          # "비슷한 곳 없을까"
    REQUEST_REST = "request_rest"          # "좀 쉬었다 가고 싶어"
    END_TRIP = "end_trip"
    UNKNOWN = "unknown"


class Intent(Contract):
    type: IntentType
    slots: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0)
    needs_clarification: bool = False
    clarify_question_id: Optional[str] = None  # render()에 넘길 되묻기 템플릿 ID


class PendingQuestion(Contract):
    """시스템이 방금 물은 것. "응" 같은 긍정 답은 이 질문에 묶는다.
    kind가 approve_proposal일 때만 긍정 답이 approve가 된다."""

    question_id: str
    kind: Literal[
        "approve_proposal", "more_candidates", "keep_attrs",
        "destination_choice", "memory_scope", "other",
    ]
    options: List[str] = Field(default_factory=list)


class UnderstandContext(Contract):
    """understand()의 ctx. 읽기 전용 스냅샷만 넘긴다(M2는 상태가 없다)."""

    session_id: ID
    trip_id: Optional[ID] = None
    conditions: List[TripCondition] = Field(default_factory=list)
    open_proposal_ids: List[ID] = Field(default_factory=list)
    candidate_ids: List[ID] = Field(default_factory=list)  # 순위 순서
    tts_active: bool = False  # TTS 중 승인 발화는 중단 후 재확인(5장 7번). TurnCreate.barge_in으로 채운다
    pending_question: Optional[PendingQuestion] = None


# ---------------------------------------------------------------------------
# JS 브리지 이벤트 [주인: A / M1] — bridge.d.ts의 기준
# 함수: startListening / stopListening / speak(text, turn_id) / cancelSpeech / pickVideo()
# 모든 이벤트에 t_device(단말 시각, ms)
# ---------------------------------------------------------------------------

BridgeEventName = Literal[
    "mate:wake", "stt_partial", "stt_final", "speech_start",
    "tts_done", "tts_stopped", "error",
]


class BridgeEvent(Contract):
    name: BridgeEventName
    t_device: int
    turn_id: Optional[ID] = None
    text: Optional[str] = None             # stt_partial / stt_final
    t_speech_end: Optional[int] = None     # stt_final
    t_speech_start: Optional[int] = None   # speech_start
    t_stopped: Optional[int] = None        # tts_stopped
    error_code: Optional[str] = None


# ---------------------------------------------------------------------------
# WebSocket 이벤트 [주인: A / M6]
# ---------------------------------------------------------------------------

WsEventType = Literal[
    "turn.state", "content.job", "candidates.ready", "itinerary.updated",
    "proposal.open", "proposal.resolved", "condition.updated",
    "situation.detected", "vehicle.state",
]


class WsEvent(Contract):
    type: WsEventType
    session_id: ID
    seq: int  # 재연결 시 누락 복구용 순번
    request_id: Optional[ID] = None
    contract_version: str = CONTRACT_VERSION
    data: Dict[str, Any]


# ---------------------------------------------------------------------------
# REST 요청·응답 [주인: A / M6]
# 바꾸는 요청은 base_version을 함께 보낸다: 다르면 STALE_VERSION, 같으면 1회만 처리.
# 멱등 판정 순서(버전 검사보다 먼저 본다):
#   같은 request_id·같은 본문         → 처음 응답 그대로(replayed=true)
#   같은 request_id·다른 본문         → REQUEST_ID_REUSED
#   다른 request_id, 같은 결정이 처리됨 → 성공, 같은 결과(replayed=true)
#   다른 request_id, 반대 결정         → PROPOSAL_NOT_OPEN
#   stale·cancelled 변경안            → PROPOSAL_NOT_OPEN
# ---------------------------------------------------------------------------


class Observed(Contract):
    """턴을 보낼 때 사용자가 화면·음성으로 보고 들은 것. 승인과 번호 선택은 여기에 묶는다."""

    proposal_id: Optional[ID] = None
    itinerary_version: Optional[int] = None
    list_version: Optional[int] = None
    condition_version: Optional[int] = None


class TurnCancel(Contract):
    """POST /v1/turns/{id}/cancel 본문. 서버는 모르는 ID의 취소도 기록하고,
    뒤늦게 도착한 같은 ID의 생성 요청은 TURN_CANCELLED로 거절한다."""

    reason: Literal["barge_in", "new_request", "user"]
    t_speech_start: Optional[int] = None  # 단말 시각(ms)


class TurnCreate(Contract):
    """승인 의도는 observed.proposal_id가 유일하게 열린 변경안과 같을 때만 게이트로 넘긴다.
    다르면 되묻는다. barge_in인 승인 발화는 재확인한다."""

    id: ID  # 턴 ID는 클라이언트가 만든다(UUID). 응답 전에도 취소할 수 있어야 한다(K-03 ③)
    session_id: ID
    request_id: ID
    supersedes: Optional[ID] = None
    input_mode: Literal["voice", "touch", "text"]
    text: Optional[str] = None
    t_utterance_end: Optional[datetime] = None
    observed: Observed = Field(default_factory=Observed)
    barge_in: bool  # 발화 시작 때 TTS가 재생 중이었는지(터치·텍스트는 false)


class TripCreate(Contract):
    session_id: ID
    request_id: ID


class TripConditionInput(Contract):
    """클라이언트 입력용. updated_at·version은 M6가 clock.now()와 원장 버전으로 채운다."""

    key: ConditionKey
    value: Any
    scope: Literal["trip", "long_term"]
    source: Literal["utterance", "touch", "location", "api", "injected", "profile"]
    stated_unlimited: Optional[bool] = None
    margin_min: Optional[int] = None  # key == 'return_by'일 때만


class ConditionPatch(Contract):
    """응답은 ConditionLedger. 바뀐 조건만 보낸다. 원장 버전이 오르면 M6는
    열린 변경안을 stale로 돌린다."""

    request_id: ID
    base_version: int
    set: List[TripConditionInput] = Field(default_factory=list)
    remove: List[ConditionKey] = Field(default_factory=list)


class RecommendRequest(Contract):
    request_id: ID
    base_version: int  # 조건 원장 버전


class RecommendResponse(Contract):
    list_version: int
    condition_version: int  # 계산에 쓴 조건 원장 버전
    candidates: List[Candidate]  # 최대 5개, 모자라면 실제 개수만
    shortage: bool = False


class ItineraryCreate(Contract):
    request_id: ID
    trip_id: ID
    candidate_ids: List[ID]
    list_version: int


class ItineraryApprove(Contract):
    request_id: ID
    base_version: int
    proposal_id: ID  # 멱등 키
    input_mode: Literal["voice", "touch", "text"]  # 승인 방식 기록(MetricEvent, D-6)


class ProposalDecision(Contract):
    request_id: ID
    base_version: int
    decision: Literal["approve", "reject", "hold"]
    input_mode: Literal["voice", "touch", "text"]


class DecisionResult(Contract):
    """승인·결정 API의 응답."""

    proposal: ChangeProposal
    itinerary: Optional[Itinerary] = None
    replayed: bool = False


class DemoInject(Contract):
    request_id: ID  # 두 번 탭·재전송으로 같은 상황이 두 번 들어가지 않게 한다
    kind: Literal["rain", "delay", "hours", "rest"]
    params: Dict[str, Any] = Field(default_factory=dict)
    simulated: Literal[True] = True


class DeviceLogBatch(Contract):
    batch_id: ID  # 재전송 중복 집계 방지
    session_id: ID
    events: List[BridgeEvent]


class EvalTextTurn(Contract):
    """SCR-10 전용 텍스트 평가 모드(V-03)."""

    session_id: ID
    request_id: ID
    text: str


__all__ = [name for name in dir() if not name.startswith("_")]
