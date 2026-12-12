"""Travel 모드 스키마 원본 (contract v1.1 초안).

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
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1.3.0-draft"  # API 응답 헤더 `contract_version`에 그대로 넣는다.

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
    INVALID_STATE = "INVALID_STATE"  # 지금 상태에서는 할 수 없는 요청(끝난 여행에 승인, 확정본 없이 되돌리기)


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
    # id는 여행당 하나이고 version만 오른다. 초안은 version = base_version + 1
    id: ID
    version: int
    status: Literal["draft", "confirmed", "superseded"]
    stops: List[Stop]
    condition_version: int  # 계산에 쓴 조건 원장 버전
    return_eta: datetime
    checks: List[ConditionCheck]
    route_ref: Optional[str] = None


ProposalStatus = Literal["open", "approved", "rejected", "stale", "cancelled"]


ProposalTrigger = Literal["user", "rain", "delay", "hours", "rest", "revert"]


class ChangeProposal(Contract):
    id: ID
    trip_id: ID
    itinerary_id: ID  # base_version이 가리키는 일정
    created_by_request_id: ID  # 만든 요청(REST 요청 또는 턴의 request_id). 턴이 결과를 반영하기 전에
    # 취소되면 변경안은 생기지 않는다. 반영 뒤(speaking)의 취소는 음성만 멈춘 것이라 변경안을 닫지 않는다.
    # 변경안은 결정, 조건·일정 버전 변경(stale), 여행 종료(cancelled)로만 닫힌다
    base_version: int  # 확정본이 없는 첫 초안은 0
    condition_version: int
    trigger: ProposalTrigger
    reason: str
    diff: Any  # TBD(0일차): 화면 표시용 전후 차이. C(M5)와 UI-2가 확정
    violations: List[ConditionCheck]
    proposed: Itinerary  # M5가 만든 완성본(status="draft"). 승인하면 이것이 그대로 확정된다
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

# 서버는 processing·speaking·failed·cancelled만 보낸다. listening·done은 단말만 안다.
# TBD(0일차): 보고 방식은 UI-1과 확정.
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
    source: Literal["rule", "llm", "fallback"] = Field(
        default="llm",
        description=(
            "의도를 만든 방식. rule=규칙·사전 매칭, llm=LLM 해석, fallback=규칙·LLM 모두 실패해 "
            "대체 경로(예: unknown)로 돌린 결과. 필드가 없는 기존 값은 llm으로 읽는다."
        ),
    )


class PendingQuestion(Contract):
    """시스템이 방금 물은 것. "응" 같은 긍정 답은 이 질문에 묶는다.
    kind가 approve_proposal일 때만 긍정 답이 approve가 된다."""

    question_id: str
    kind: Literal[
        "approve_proposal", "more_candidates", "keep_attrs",
        "destination_choice", "memory_scope", "other",
    ]
    options: List[str] = Field(default_factory=list)
    proposal_id: Optional[ID] = Field(
        default=None,
        description="kind가 approve_proposal일 때 이 질문이 묻는 변경안 ID. \"응\"이 어느 변경안에 대한 답인지 보여준다.",
    )


class ProposalSummary(Contract):
    """understand()에 넘기는 열린 변경안 요약. 전체 ChangeProposal은 넘기지 않는다."""

    id: ID
    trigger: ProposalTrigger
    reason: str


class UnderstandContext(Contract):
    """understand()의 ctx. 읽기 전용 스냅샷만 넘긴다(M2는 상태가 없다)."""

    session_id: ID
    trip_id: Optional[ID] = None
    conditions: List[TripCondition] = Field(default_factory=list)
    open_proposals: List[ProposalSummary] = Field(
        default_factory=list,
        description="열린 변경안 요약(id, trigger, reason). 1.2의 open_proposal_ids를 대체한다.",
    )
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


class BridgeEventBase(Contract):
    t_device: int  # 단말 Unix epoch ms. 지연은 단말 시각끼리만 뺀다(V-02)
    turn_id: Optional[ID] = None


class MateWakeEvent(BridgeEventBase):
    name: Literal["mate:wake"]


class SttPartialEvent(BridgeEventBase):
    name: Literal["stt_partial"]
    text: str


class SttFinalEvent(BridgeEventBase):
    name: Literal["stt_final"]
    text: str
    t_speech_end: int


class SpeechStartEvent(BridgeEventBase):
    name: Literal["speech_start"]
    t_speech_start: int


class TtsDoneEvent(BridgeEventBase):
    name: Literal["tts_done"]
    turn_id: ID  # 필수: speak(text, turn_id)에 넘긴 값을 그대로 돌려준다


class TtsStoppedEvent(BridgeEventBase):
    name: Literal["tts_stopped"]
    turn_id: ID  # 필수: speak(text, turn_id)에 넘긴 값을 그대로 돌려준다
    t_stopped: int


class BridgeErrorEvent(BridgeEventBase):
    name: Literal["error"]
    error_code: str  # TBD(0일차): 값 목록


BridgeEvent = Annotated[
    Union[
        MateWakeEvent, SttPartialEvent, SttFinalEvent, SpeechStartEvent,
        TtsDoneEvent, TtsStoppedEvent, BridgeErrorEvent,
    ],
    Field(discriminator="name"),
]
"""검증·스키마 생성은 TypeAdapter(BridgeEvent)로 한다. DeviceLogBatch.events는 그대로 List[BridgeEvent]."""


# ---------------------------------------------------------------------------
# REST 요청·응답 [주인: A / M6]
# base_version은 조건 원장·후보 목록·일정 버전에 근거해 내용을 바꾸는 요청(ConditionPatch,
# RecommendRequest, ItineraryCreate, ItineraryApprove, ProposalDecision, RevertRequest)에만 필요,
# 그 밖은 request_id 멱등. ItineraryCreate는 list_version이 base_version 역할을 한다.
# base_version이 현재 버전과 다르면 STALE_VERSION, 같으면 1회만 처리.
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
    뒤늦게 도착한 같은 ID의 생성 요청은 TURN_CANCELLED로 거절한다.
    응답: 아는 턴이면 200 + Turn, 아직 모르는 턴이면 202(본문 없음, 기록했고 생성이 오면 적용)."""

    reason: Literal["barge_in", "new_request", "user"]
    t_speech_start: Optional[int] = None  # 단말 시각(ms)


class TurnCreate(Contract):
    """승인 의도는 observed.proposal_id가 유일하게 열린 변경안과 같을 때만 게이트로 넘긴다.
    다르면 되묻는다. barge_in인 승인 발화는 재확인한다.

    클라이언트 의무: 아직 speaking을 받지 못한 직전 턴이 있으면 그 ID를 supersedes에 반드시 넣는다.
    서버는 도착 순서로 최신을 판단하지 않으므로 supersedes 없는 새 턴은 이전 턴을 취소하지 않는다
    (같은 세션에 처리 중 턴이 있으면 지표 turn_without_supersedes만 남긴다)."""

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


# ===========================================================================
# REST 요청·응답 (추가분) [주인: A / M6]
# ===========================================================================

ProfileId = ID
DEFAULT_PROFILE_ID = "default"  # TBD(0일차): 프로필 전환 방법은 UI-2(시연 조작판)와 확정. DEMO-04는 찜 0개 프로필


class Trip(Contract):
    """POST /v1/trips 응답. 클라이언트가 base_version·observed에 넣을 현재 버전을 한곳에서 읽는다."""

    id: ID
    session_id: ID  # 세션 ID는 클라이언트가 만든다(UUID). 서버는 처음 본 ID를 등록한다. TBD(0일차): UI-1 확인
    profile_id: ProfileId = DEFAULT_PROFILE_ID
    status: Literal["active", "ended"]
    condition_version: int             # 현재 조건 원장 버전
    list_version: Optional[int] = None  # 최신 후보 목록 버전. 아직 추천 전이면 없음
    itinerary_id: Optional[ID] = None   # 여행당 하나. 버전이 올라도 바뀌지 않는다
    itinerary_version: int = 0          # 확정 일정 버전. 확정본이 없으면 0
    started_at: datetime
    ended_at: Optional[datetime] = None


class TurnReply(Contract):
    """응답 문장. 숫자는 M4·M5가 만든 값을 values로 받아 끼우기만 한다(통합 규칙 4)."""

    template_id: str
    values: Dict[str, Any] = Field(default_factory=dict)
    text: str  # render(template_id, values) 결과
    speak: bool = True
    pending_question: Optional[PendingQuestion] = None  # 이 응답이 무언가를 물었다면


class TurnResult(Contract):
    """POST /v1/eval/text-turn 응답(동기). POST /v1/turns는 202 + Turn만 돌려주고
    결과는 WS turn.state로 보낸다."""

    turn: Turn
    intent: Intent
    reply: Optional[TurnReply] = None


class ProposalResult(Contract):
    """변경안을 만드는 API의 응답: POST /v1/itineraries(코스 초안), POST /v1/trips/{id}/revert.
    둘 다 승인 전에는 확정 일정을 바꾸지 않는다. 초안 승인도 변경안 하나로 다룬다
    (trigger="user", 확정본이 없으면 base_version=0)."""

    proposal: ChangeProposal
    replayed: bool = False


class PlaceConfirm(Contract):
    """POST /v1/places/{id}/confirm 본문. 응답은 ExtractedPlace."""

    request_id: ID
    decision: Literal["confirm", "reject"]
    place_id: Optional[str] = None  # TBD(0일차): 동명 후보 중 고른 장소. 후보 전달 방식은 B가 확정


class PlaceList(Contract):
    """GET /v1/places 응답. TBD(0일차): 4-4 표에 없는 API. 찜 목록 화면(SCR-03)에 필요, B·UI-2 확인."""

    places: List[ExtractedPlace]


class ContentCreate(Contract):
    """POST /v1/contents의 파일 외 필드(multipart). 영상 파일은 별도 `file` 파트로 받는다.
    응답은 SavedContent."""

    request_id: ID
    title: Optional[str] = None
    source_url: Optional[str] = None


class RevertRequest(Contract):
    """POST /v1/trips/{id}/revert 본문. 응답은 ProposalResult(trigger="revert")."""

    request_id: ID
    base_version: int  # 현재 확정 일정 버전
    target_version: Optional[int] = None  # TBD(0일차): 없으면 직전 확정본. 지정 방식은 C가 확정


class TripEnd(Contract):
    """POST /v1/trips/{id}/end 본문. 평가는 여기 넣지 않는다(요약을 본 뒤에 하고, 건너뛸 수 있다).
    base_version은 받지 않는다.

    종료 규칙
    - 같은 요청, 또는 이미 끝난 여행의 종료 요청: 같은 TripSummary를 replayed=true로 돌려준다.
    - 진행 중인 턴은 취소한다.
    - 열린 변경안은 cancelled로 돌린다.
    - scope == "trip"인 조건은 만료한다.
    - 방문마다 visit_record 기억을 만든다.
    - 종료 뒤 승인은 PROPOSAL_NOT_OPEN, 그 밖의 바꾸는 요청은 INVALID_STATE.
    """

    request_id: ID


class VisitSummary(Contract):
    place_id: str
    arrive: datetime
    depart: datetime
    memory_id: ID  # 이 방문의 visit_record 기억. 평가는 PATCH /v1/memory/{id}


class TripSummary(Contract):
    """POST /v1/trips/{id}/end 응답."""

    trip: Trip
    visits: List[VisitSummary]
    expired_condition_keys: List[ConditionKey]  # scope == "trip"이라 사라진 조건
    replayed: bool = False


class MemoryCreate(Contract):
    """POST /v1/memory 본문. visit_record는 여행 종료 때 M6가 만든다."""

    request_id: ID
    kind: Literal["initial_pref", "explicit"]
    content: str


class MemoryUpdate(Contract):
    """PATCH /v1/memory/{id} 본문. DELETE /v1/memory/{id}는 본문 없이 deleted_at을 채운 MemoryItem을 돌려준다."""

    request_id: ID
    content: Optional[str] = None
    rating: Optional[int] = Field(default=None, ge=1, le=5)  # TBD(0일차): 평가 척도는 UI-2가 확정


class MemoryList(Contract):
    """GET /v1/memory 응답. 삭제된 항목은 넣지 않는다(R-17)."""

    items: List[MemoryItem]


class DemoInjectResult(Contract):
    """POST /v1/demo/inject 응답. 감지 결과와 변경안은 WS(situation.detected, proposal.open)로 온다."""

    request_id: ID
    kind: Literal["rain", "delay", "hours", "rest"]
    simulated: Literal[True] = True
    replayed: bool = False


class DeviceLogAck(Contract):
    """POST /v1/metrics/device-logs 응답."""

    batch_id: ID
    accepted: int
    replayed: bool = False


class MetricEventList(Contract):
    """GET /v1/metrics/events 응답(기록 원본). TBD(0일차): 경로 이름."""

    events: List[MetricEvent]


class MetricsSummary(Contract):
    """GET /v1/metrics/summary 응답. TBD(0일차): 집계 항목은 C(M4)가 확정(C-5 두 기준, 대체율, 출처별 수락률)."""

    metrics: Dict[str, Any] = Field(default_factory=dict)


# ===========================================================================
# WebSocket 이벤트 [주인: A / M6]
# 클라이언트 규칙: 같은 자원에서 가진 것보다 낮은 버전의 이벤트·응답은 버린다.
# 서버 규칙: 한 턴이 만든 상태 이벤트(candidates.ready 등)를 그 턴의 turn.state(speaking)보다 먼저 보낸다.
# ===========================================================================


class WsEnvelope(Contract):
    """모든 WS 이벤트의 공통 봉투.
    화면 규칙: 같은 자원(조건 원장·후보 목록·일정)에서 이미 가진 version보다 낮은 이벤트·응답은 버린다.
    서버 규칙: 한 턴이 만든 상태 이벤트(candidates.ready 등)를 그 턴의 turn.state(speaking)보다 먼저 보낸다."""

    session_id: ID
    seq: int = Field(description="재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다.")
    request_id: Optional[ID] = None
    contract_version: str = CONTRACT_VERSION


class TurnStateData(Contract):
    """서버가 보내는 상태는 processing → speaking | failed | cancelled.
    listening·done은 단말만 안다. TBD(0일차): UI-1과 보고 방식 확정.
    화면 규칙: state가 speaking이면 reply가 반드시 있고 그 문장을 말하기 시작한다.
    failed이면 error가 반드시 있다. 그 밖의 상태에는 reply·error가 없다.
    한 턴이 만든 상태 이벤트(candidates.ready 등)는 그 턴의 speaking보다 먼저 도착한다.
    cancelled 턴의 늦은 결과는 반영하지 않는다."""

    turn_id: ID
    state: TurnState
    reply: Optional[TurnReply] = Field(
        default=None, description='state == "speaking"일 때만 있고, 그때는 필수. 이 문장을 말하기 시작한다.')
    error: Optional[ErrorResponse] = Field(
        default=None, description='state == "failed"일 때만 있고, 그때는 필수.')

    @model_validator(mode="after")
    def _match_payload_to_state(self) -> TurnStateData:
        if (self.state == "speaking") != (self.reply is not None):
            raise ValueError('reply는 state == "speaking"일 때만 넣고, 그때는 반드시 넣는다')
        if (self.state == "failed") != (self.error is not None):
            raise ValueError('error는 state == "failed"일 때만 넣고, 그때는 반드시 넣는다')
        return self


class ContentJobData(Contract):
    content: SavedContent


class CandidatesReadyData(RecommendResponse):
    """음성 턴으로 만든 목록도 이 이벤트로 전달한다(list_version, condition_version 포함)."""

    trip_id: ID


class ItineraryUpdatedData(Contract):
    trip_id: ID
    itinerary: Itinerary = Field(description="id, version, condition_version 포함. 가진 일정 version보다 낮으면 버린다.")


class ProposalOpenData(Contract):
    trip_id: ID
    proposal: ChangeProposal  # base_version, condition_version 포함
    announce: Optional[TurnReply] = None  # TBD(0일차): 사용자 턴 없이 읽어 주는 한 줄(D-6 (1))


class ProposalResolvedData(Contract):
    trip_id: ID
    proposal_id: ID
    status: Literal["approved", "rejected", "stale", "cancelled"]
    itinerary_version: Optional[int] = Field(
        default=None, description="status == approved이면 새 확정 일정 버전. 이 버전보다 낮은 일정 이벤트는 버린다.")
    input_mode: Optional[Literal["voice", "touch", "text"]] = None


class ConditionUpdatedData(Contract):
    ledger: ConditionLedger = Field(
        description="trip_id, version 포함. 부분 갱신이 아니라 통째로 바꿔 끼운다. 가진 version보다 낮으면 버린다.")
    changed_keys: List[ConditionKey]


class SituationDetectedData(Contract):
    trip_id: ID
    kind: Literal["rain", "delay", "hours", "rest"]
    simulated: bool
    itinerary_version: int  # 어느 확정 일정을 놓고 감지했는지
    basis_time: datetime
    details: Dict[str, Any] = Field(default_factory=dict)  # TBD(0일차): C(M5)가 확정


class TurnStateEvent(WsEnvelope):
    type: Literal["turn.state"]
    data: TurnStateData


class ContentJobEvent(WsEnvelope):
    type: Literal["content.job"]
    data: ContentJobData


class CandidatesReadyEvent(WsEnvelope):
    type: Literal["candidates.ready"]
    data: CandidatesReadyData


class ItineraryUpdatedEvent(WsEnvelope):
    type: Literal["itinerary.updated"]
    data: ItineraryUpdatedData


class ProposalOpenEvent(WsEnvelope):
    type: Literal["proposal.open"]
    data: ProposalOpenData


class ProposalResolvedEvent(WsEnvelope):
    type: Literal["proposal.resolved"]
    data: ProposalResolvedData


class ConditionUpdatedEvent(WsEnvelope):
    type: Literal["condition.updated"]
    data: ConditionUpdatedData


class SituationDetectedEvent(WsEnvelope):
    type: Literal["situation.detected"]
    data: SituationDetectedData


class VehicleStateEvent(WsEnvelope):
    type: Literal["vehicle.state"]
    data: VehicleState


WsEvent = Annotated[
    Union[
        TurnStateEvent, ContentJobEvent, CandidatesReadyEvent, ItineraryUpdatedEvent,
        ProposalOpenEvent, ProposalResolvedEvent, ConditionUpdatedEvent,
        SituationDetectedEvent, VehicleStateEvent,
    ],
    Field(discriminator="type"),
]
"""검증·스키마 생성은 TypeAdapter(WsEvent)로 한다."""


__all__ = [name for name in dir() if not name.startswith("_")]
