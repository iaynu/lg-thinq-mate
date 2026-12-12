서버 뼈대 전 설계 권장안입니다. 파일은 고치지 않았습니다. 초안은 임시 사본(origin/main a39fa5f의 schemas.py + 아래 변경)에 적용해 Python 3.9.2, Pydantic 2.12.5, FastAPI 0.128.1에서 돌려 봤습니다.

## 결론

| # | 항목 | 권장안 | 시점 |
|---|---|---|---|
| 1 | 빠진 모델 | 4-4의 모든 API에 요청·응답 모델을 지금 넣는다. 게이트·멱등이 읽는 필드는 확정값으로, B·C·UI 소유 모양은 TBD(0일차) 임시값으로 둔다(초안에 12곳 표시) | 지금 |
| 2 | 턴 응답 | `POST /v1/turns`는 202 + `Turn`만 돌려주고 결과는 WS `turn.state`로 보낸다. `eval/text-turn`만 동기 응답 | 지금 |
| 3-1 | Codex r4867142018 (WS payload 버전) | 이벤트별 타입으로 바꾼다. `situation.detected` 세부만 TBD | 지금 |
| 3-2 | Codex r4867142024 (브리지 시각 필수) | 이벤트별 타입으로 바꿔 세 필드를 필수로 한다 | 지금, 3번 작업(브리지 계약)보다 먼저 |

## 1. 빠진 모델

TBD를 써도 되는 기준: 선택 필드이거나 따로 떨어진 모델이고, M6가 그 값으로 분기하지 않고 전달만 하는 것. ID·버전·상태·`request_id`처럼 게이트와 멱등이 읽는 값은 A 소유라 지금 확정합니다.

| API | 요청 | 응답 | 팀 답이 필요한 부분(TBD) |
|---|---|---|---|
| `POST /v1/trips` | `TripCreate`(있음) | `Trip` (신규) | 세션 ID를 화면이 만드는지(UI-1), 프로필 전환(UI-2) |
| `POST /v1/turns` | `TurnCreate`(있음) | 202 + `Turn`(있음) | 없음 |
| `POST /v1/turns/{id}/cancel` | `TurnCancel`(있음) | `Turn` | 없음 |
| `POST /v1/itineraries` | `ItineraryCreate`(있음) | `ProposalResult` (신규) | `diff` 구조(C·UI-2, 기존 TBD) |
| `POST /v1/trips/{id}/revert` | `RevertRequest` (신규) | `ProposalResult` | `target_version` 지정 방식(C) |
| `POST /v1/places/{id}/confirm` | `PlaceConfirm` (신규) | `ExtractedPlace`(있음) | 동명 후보 전달 방식(B) |
| `DELETE /v1/places/{id}` | 없음 | 204 | 완전 삭제인지(B) |
| `GET /v1/places` | 없음 | `PlaceList` (신규) | 4-4에 없는 API라 추가 여부 자체(B·UI-2) |
| `POST /v1/contents` | multipart: `file`, `request_id`, `title?`, `source_url?` | `SavedContent`(있음) | 크기·형식 제한(B) |
| `POST /v1/trips/{id}/end` | `TripEnd` (신규) | `TripSummary` (신규) | 없음 |
| `/v1/memory` | `MemoryCreate`, `MemoryUpdate` (신규) | `MemoryItem`, `MemoryList` | 평가 척도(UI-2) |
| `POST /v1/demo/inject` | `DemoInject`(있음) | `DemoInjectResult` (신규) | `params` 모양(C, 기존) |
| `POST /v1/metrics/device-logs` | `DeviceLogBatch`(있음) | `DeviceLogAck` (신규) | 없음 |
| `GET /v1/metrics/events`, `/summary` | 없음 | `MetricEventList`, `MetricsSummary` (신규) | 경로 이름, 집계 항목(C) |
| `POST /v1/eval/text-turn` | `EvalTextTurn`(있음) | `TurnResult` (신규) | 없음 |

판단 근거

- **`ProposalResult` 하나로 코스 초안과 되돌리기를 받습니다.** 둘 다 "변경안을 만들고 승인 전에는 아무것도 바꾸지 않는" API입니다. 4-4가 초안 승인을 `proposal_id`로 멱등 처리한다고 했으므로 초안 생성이 `proposal_id`를 돌려줘야 하고, 초안도 변경안으로 다루면(`trigger="user"`, 확정본이 없으면 `base_version=0`) 승인 게이트가 한 경로가 됩니다.
- **그러려면 `ChangeProposal`에 필드 4개를 지금 넣어야 합니다(필-2 중 A 소유분).** `trip_id`, `itinerary_id`, `created_by_request_id`, `proposed: Itinerary`. `proposed`가 없으면 승인 때 `DecisionResult.itinerary`를 만들 방법이 없습니다. M6는 경로를 계산하지 않고, 승인 시점에 M5를 다시 부르면 사용자가 승인한 숫자와 확정된 숫자가 달라집니다. `Itinerary` 타입은 이미 있으니 C의 답을 기다릴 필요가 없습니다. `diff`만 TBD로 남깁니다.
- **`Itinerary.id`는 여행당 하나, `version`만 오른다**로 정합니다. `/v1/itineraries/{id}/approve`의 `{id}`와 `ChangeProposal.itinerary_id`의 뜻이 여기서 정해집니다. 버전 관리는 M6 소유라 A가 정할 수 있습니다.
- **`Trip`에 현재 버전 세 개를 싣습니다.** 클라이언트가 `base_version`과 `observed`에 넣을 값을 한곳에서 읽습니다.
- **평가는 `TripEnd`에 넣지 않습니다.** 3-1의 17:30 장면은 요약을 본 뒤 평가하고 건너뛸 수 있습니다. 종료 때 M6가 방문마다 `visit_record` 기억을 만들고, 평가는 `PATCH /v1/memory/{id}`로 받습니다. 4-4 밖의 API를 늘리지 않습니다.
- **`ErrorCode.INVALID_STATE`를 추가합니다.** 끝난 여행에 승인, 확정본 없이 되돌리기에 쓸 코드가 지금 없습니다.
- **프로필 개념이 스키마에 없습니다.** 찜과 기억은 세션이 끝나도 남고(3-1 재시작 장면), DEMO-04는 찜 0개 프로필로 돕니다. 저장 키가 필요하므로 `profile_id`를 기본값 `"default"`로 넣고 전환 방법만 TBD로 둡니다.
- 4-4에 없는 API는 `GET /v1/places` 하나만 넣었습니다. 찜 목록 화면이 읽을 곳이 없기 때문입니다. dev-a-rules는 문서와 다르면 사람에게 묻게 하므로 A 확인이 필요합니다. 화면을 새로 고쳤을 때 현재 상태를 한 번에 읽는 `GET /v1/trips/{id}`도 4-4에 없습니다. 이번 초안에는 넣지 않았고 0일차에 UI-1과 정하길 권합니다.

## 2. 턴 응답 방식: 202 + WS

- 후보 목록·변경안·일정 같은 상태 변화는 어차피 WS로 갑니다. 응답 문장만 HTTP로 주면 화면은 두 통로의 도착 순서를 맞춰야 합니다. WS 하나로 보내면 `seq` 순서대로 처리하면 됩니다.
- 사용자 턴 없이 시스템이 먼저 말하는 경우가 있습니다(비 예보 변경안을 읽어 주기, 13-1 D-6 (1)). 이 경우는 WS로 밀어 줄 수밖에 없으므로 화면에는 "WS로 받은 문장을 말하기" 경로가 반드시 생깁니다. 동기 응답을 택하면 같은 일을 하는 경로가 둘이 됩니다.
- 턴 ID를 클라이언트가 만들도록 이미 고쳤으므로 202 직후든 처리 중이든 취소할 수 있습니다(K-03 ③).
- UI 단독 개발은 4-5가 이미 "녹화한 WS 이벤트 재생"으로 계획했습니다. 추가 부담이 없습니다.
- 테스트와 SCR-10 평가 모드는 `eval/text-turn`이 같은 처리 함수를 동기로 감싸 `TurnResult`를 돌려주면 됩니다.

정할 세부

- 서버가 보내는 턴 상태는 `processing → speaking | failed | cancelled`입니다. `speaking`에 응답 문장(`TurnReply`)을 싣습니다. `listening`과 `done`은 단말만 아는 상태라 서버는 보내지 않습니다. `TurnState` 값 목록은 지금 바꾸지 않고 주석에 TBD(UI-1)로 적습니다.
- 한 턴이 만든 상태 이벤트(`candidates.ready` 등)를 그 턴의 `turn.state(speaking)`보다 먼저 보냅니다. 말이 시작될 때 화면에 데이터가 이미 있습니다.
- 접수 단계에서 알 수 있는 오류(검증 실패, 이미 취소된 ID, `REQUEST_ID_REUSED`)는 202 대신 `ErrorResponse`로 바로 돌려줍니다.

## 3. Codex 지적 2건

**r4867142018 (WS payload에 자원 버전 없음): 지금 반영.**
- 지적이 맞습니다. `seq`는 발행 순서이고 계산이 최신인지는 알려 주지 않습니다.
- 팀 답을 기다릴 이유가 거의 없습니다. 9개 이벤트 중 8개의 내용은 이미 있는 모델(`Itinerary`, `ChangeProposal`, `ConditionLedger`, `RecommendResponse`, `SavedContent`, `VehicleState`)이고 버전 필드도 들어 있습니다. B·C가 자기 모델을 고치면 이벤트는 따라갑니다. 새로 정할 것은 `situation.detected`의 세부뿐이라 그 필드만 TBD로 둡니다.
- 미루면 비용이 큽니다. 지금 모양으로 `events.ts`를 만들면 내용이 비고, 뼈대가 재생할 `fixtures/ws/*.jsonl`도 타입 없는 모양으로 녹화돼 나중에 다시 만들어야 합니다.
- 음성 턴으로 만든 후보 목록을 읽을 GET이 4-4에 없으므로 `candidates.ready`는 목록 전체를 싣습니다.

**r4867142024 (브리지 시각 필드가 선택값): 지금 반영.**
- 세 필드는 4-3 v0.3 추가 항목에 이미 "함께 보낸다"로 적혀 있습니다. 새 결정이 아니라 문서대로 맞추는 일이라 팀 확인이 필요 없습니다.
- 3번 작업(브리지 계약·가짜 브리지)이 진행 중입니다. 느슨한 모양으로 `bridge.d.ts`와 `fake-bridge.js`가 만들어지기 전에 반영하거나, 3번 작업자에게 아래 초안 기준으로 맞추라고 먼저 알려야 합니다.
- `t_device`는 "단말 Unix epoch ms"로 정의합니다(M1 소유, A가 정할 수 있음). `error_code` 값 목록과 `mate:wake`의 시작 방식 필드는 팀 확인 뒤로 둡니다.

## 4. schemas.py 변경 초안

### 4-1. 기존 줄 수정

```python
# import
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

# ErrorCode에 추가
    INVALID_STATE = "INVALID_STATE"  # 지금 상태에서는 할 수 없는 요청(끝난 여행에 승인, 확정본 없이 되돌리기)

# Itinerary 주석: id는 여행당 하나이고 version만 오른다. 초안은 version = base_version + 1

# ChangeProposal에 필드 4개 추가
class ChangeProposal(Contract):
    id: ID
    trip_id: ID
    itinerary_id: ID  # base_version이 가리키는 일정
    created_by_request_id: ID  # 만든 요청. 그 턴이 취소되면 cancelled로 돌린다
    base_version: int  # 확정본이 없는 첫 초안은 0
    condition_version: int
    trigger: Literal["user", "rain", "delay", "hours", "rest", "revert"]
    reason: str
    diff: Any  # TBD(0일차): 화면 표시용 전후 차이. C(M5)와 UI-2가 확정
    violations: List[ConditionCheck]
    proposed: Itinerary  # M5가 만든 완성본(status="draft"). 승인하면 이것이 그대로 확정된다
    status: ProposalStatus
```

### 4-2. 브리지 이벤트 (기존 `BridgeEvent` 클래스를 대체)

```python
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


class TtsStoppedEvent(BridgeEventBase):
    name: Literal["tts_stopped"]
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
```

### 4-3. 새 REST 모델과 WS 이벤트 (기존 `WsEventType`·`WsEvent`를 지우고 파일 끝, `__all__` 앞에 추가)

```python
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


class RevertRequest(Contract):
    """POST /v1/trips/{id}/revert 본문. 응답은 ProposalResult(trigger="revert")."""

    request_id: ID
    base_version: int  # 현재 확정 일정 버전
    target_version: Optional[int] = None  # TBD(0일차): 없으면 직전 확정본. 지정 방식은 C가 확정


class TripEnd(Contract):
    """POST /v1/trips/{id}/end 본문. 평가는 여기 넣지 않는다(요약을 본 뒤에 하고, 건너뛸 수 있다)."""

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
    session_id: ID
    seq: int  # 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다
    request_id: Optional[ID] = None
    contract_version: str = CONTRACT_VERSION


class TurnStateData(Contract):
    """서버가 보내는 상태는 processing → speaking | failed | cancelled.
    listening·done은 단말만 안다. TBD(0일차): UI-1과 보고 방식 확정."""

    turn_id: ID
    state: TurnState
    reply: Optional[TurnReply] = None      # state == "speaking": 이 문장을 말하기 시작한다
    error: Optional[ErrorResponse] = None  # state == "failed"


class ContentJobData(Contract):
    content: SavedContent


class CandidatesReadyData(RecommendResponse):
    """음성 턴으로 만든 목록도 이 이벤트로 전달한다(list_version, condition_version 포함)."""

    trip_id: ID


class ItineraryUpdatedData(Contract):
    trip_id: ID
    itinerary: Itinerary  # id, version, condition_version 포함


class ProposalOpenData(Contract):
    trip_id: ID
    proposal: ChangeProposal  # base_version, condition_version 포함
    announce: Optional[TurnReply] = None  # TBD(0일차): 사용자 턴 없이 읽어 주는 한 줄(D-6 (1))


class ProposalResolvedData(Contract):
    trip_id: ID
    proposal_id: ID
    status: Literal["approved", "rejected", "stale", "cancelled"]
    itinerary_version: Optional[int] = None  # approved면 새 확정 버전
    input_mode: Optional[Literal["voice", "touch", "text"]] = None


class ConditionUpdatedData(Contract):
    ledger: ConditionLedger  # trip_id, version 포함. 통째로 바꿔 끼운다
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
```

## 5. 확인한 것과 뼈대 작업자에게 전할 것

직접 돌려 확인한 것
- `itinerary.updated`에 `version`이 없거나 `data`가 비면 거절됩니다. 지금 스키마는 둘 다 통과합니다.
- `stt_final`·`speech_start`·`tts_stopped`는 각자의 시각 필드가 없으면 거절되고, 다른 이벤트의 필드를 넣어도 거절됩니다. `DeviceLogBatch.events`도 같은 검사를 받습니다.
- FastAPI에서 `DeviceLogBatch`를 본문으로 받는 것과 `POST /v1/turns`의 202 응답이 동작합니다.

확인하지 않은 것
- `types.ts`·`events.ts` 생성 도구에서 합집합 타입이 어떻게 나오는지는 돌려 보지 않았습니다. JSON 스키마에는 `oneOf` 9개와 `discriminator`가 나옵니다.

뼈대 작업자가 알아야 할 것
- `WsEvent`와 `BridgeEvent`는 이제 클래스가 아니라 합집합 타입입니다. 만들 때는 `TurnStateEvent(...)`처럼 개별 클래스를, 검증할 때는 `TypeAdapter(WsEvent)`를 씁니다.
- WS 이벤트는 REST 엔드포인트가 참조하지 않아 FastAPI의 `openapi.json`에 들어가지 않습니다(확인함). `events.ts`는 `TypeAdapter(WsEvent).json_schema()`에서 따로 만들어야 합니다.
- WS 모델은 REST 모델을 참조하므로 파일 끝에 둬야 합니다.
- 오류 코드와 HTTP 상태 대응도 뼈대에서 정해야 합니다. 권장: `STALE_VERSION`·`TURN_CANCELLED`·`PROPOSAL_NOT_OPEN`·`REQUEST_ID_REUSED`·`AMBIGUOUS_TARGET`·`INVALID_STATE` 409, `NOT_FOUND` 404, `VALIDATION_ERROR` 422, `PROVIDER_RATE_LIMITED` 429, `PROVIDER_UNAVAILABLE` 503, `JOB_FAILED`·`INTERNAL` 500.
