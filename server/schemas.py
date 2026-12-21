"""Travel 모드 스키마 원본 (contract v1.6.9 초안).

- 이 파일이 팀 전체 데이터 계약의 유일한 원본이다. openapi.json과 types.ts / events.ts는
  여기서 자동 생성한다. 손으로 고치지 않는다.
- 근거: 「길목 → Travel 모드 개정안 v0.3」 4-3 핵심 데이터 계약, 4-4 API, 4-5 경계별 계약.
- 변경 절차: 각 계약 주인이 PR로 작성 → 개발 A 승인 → 팀 공지. 경계를 넘는 변경은
  CONTRACT_VERSION을 올린다.
- 섹션마다 [주인]을 적었다. 0일차 회의에서 각 주인이 자기 섹션을 확정한다.
- 'TBD(0일차)' 표시는 문서에 근거가 없어 A가 임시로 정한 값이다. 회의에서 확정한다.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1.6.9-draft"  # API 응답 헤더 `contract_version`에 그대로 넣는다.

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
origin, return_by, arrive_by, max_distance, weather, hours, companions, parking, crowd,
place_type, walking, destination(C-12), mood·saved_places(1.5). 그 밖의 문자열도 허용한다.

- return_by: 귀가 시각(집에 돌아오는 시각). 값은 "HH:MM"(24시간).
- arrive_by: 목적지 도착 시각. 값은 "HH:MM"(24시간). return_by와 합치지 않는 별개 키다(1.4).
- return_by·arrive_by의 날짜 없는 "HH:MM"은 값을 정한 때 이후 처음 오는 그 시각이다(이미 지났으면 내일). 서버가 값을
  정할 때 그 날짜까지 정해 TripCondition.due_at에 함께 담는다(1.5.1). 귀가는 도착 이후에 와야 하고, 서버는 이 순서를
  due_at으로 비교한다(도착 22:00·귀가 01:00은 자정을 넘긴 정상 순서, 도착 시각이 지난 뒤에도 귀가 시각을 바꿀 수 있다).
  날짜를 말하거나 고르는 경우는 아직 다루지 않는다.
- destination: 확정된 목적지만 들어간다. 값은 Destination 모양이고, 확정은 POST /v1/trips/{id}/destination으로 한다.
- mood(1.5): 여행 취향. 후보 순서를 정하는 취향이다. place_type(꼭 지켜야 하는 장소 종류 조건)과 다르다.
  값(1.5.1 확정): relaxed(휴식)·food(맛집)·culture(문화: 전시·역사)·view(경치: 산책·공원·해변), 순서는 MOOD_VALUES.
  1.5.3: 값은 이 중 하나(문자열) 또는 목록(화면에서 여러 개 고름, 1개 이상)이다. 서버는 목록을 저장할 때 중복을
  빼고 MOOD_VALUES 순서로 정렬하며, 1개짜리 목록은 문자열로 저장한다(버튼 1개 선택과 말로 한 답이 같은 원장이 되고,
  순서만 다른 재전송은 버전을 올리지 않는다). 말·LLM은 지금처럼 값 하나만 보낸다. 새 값은 없다: 화면의
  "휴식"은 relaxed, "자연"은 view로 보내고, "즉흥"은 원장에 넣지 않는다(준비 질문 답이면 skip과 같다).
- companions(1.5.1 값 확정): solo(혼자)·friends(친구·연인)·family(가족) 중 하나. 연인은 friends로 보낸다(1.5.3).
- mood·companions의 준비 질문(PrepQuestionKey) 보기와 화면 버튼은 이 값을 보낸다. 분위기 보기는 relaxed·food·
  culture·view 4개다(1.5.3: view도 버튼이다). 말로 온 답은 서버가 표로 이 값으로 바꾸고, 모르는 말이면 보기를 다시
  묻는다. 건너뛰기(skip)는 원장에 넣지 않는다.
- saved_places(1.5): 둘러보기 추천에 찜한 장소를 넣을지. 값은 "include"(찜 반영) 또는 "exclude"(찜 없이 보기)."""


KNOWN_CONDITION_KEYS = (
    "origin", "return_by", "arrive_by", "max_distance", "weather", "hours",
    "companions", "parking", "crowd", "place_type", "walking", "destination",
    "mood", "saved_places",
)

TIME_CONDITION_KEYS = ("return_by", "arrive_by")  # 값이 "HH:MM"(24시간)이고 margin_min을 쓰는 키

MOOD_VALUES = ("relaxed", "food", "view", "culture")
"""mood 값과 목록으로 저장할 때의 순서(1.5.3). 추천 취향 표(travel/taste.MOODS)와 같은 순서다."""


class TripCondition(Contract):
    key: ConditionKey
    value: Any
    scope: Literal["trip", "long_term"]
    source: Literal["utterance", "touch", "location", "api", "injected", "profile"]
    stated_unlimited: Optional[bool] = None  # 사용자가 '제한 없음'이라고 직접 말함
    margin_min: Optional[int] = Field(
        default=None,
        description="key가 'return_by' 또는 'arrive_by'일 때만 사용. 기본 10분, 말로 변경 가능(C-2).",
    )
    updated_at: datetime
    version: int
    due_at: Optional[datetime] = Field(
        default=None,
        description=("1.5.1. key가 'return_by' 또는 'arrive_by'이고 value가 \"HH:MM\"일 때 서버(M6)가 채운다: 값을 정한 때 "
                     "이후 처음 오는 그 시각(날짜 포함). 도착·귀가 순서 검사는 이 값으로 비교한다. 그 밖에는 비운다."),
    )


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
    fetched_at: datetime = Field(
        description="계산에 쓴 외부 조회 중 가장 오래된 시각. 외부 조회가 없으면 계산 시각(1.5.1 설명).")
    basis_time: datetime
    basis_clock: Literal["sim", "real"]
    flags: List[Literal["margin_short"]] = Field(
        default_factory=list,
        description="'충족이지만 여유 부족' 표시. 지표에서는 met으로 집계(C-2, C-5).",
    )
    slack_min: Optional[int] = Field(
        default=None,
        description=("(1.6.2) 귀가 여유(분). 코스 판정(Itinerary.checks)의 key 'return_by'에만 싣는다: 귀가 조건 시각 − "
                     "예상 귀가(같은 Itinerary의 return_eta, 분 아래를 버린 시각). 양수는 여유(5 = '5분 여유'), 음수는 늦음"
                     "(-15 = '15분 늦어요'). 늦었는지는 state(violated)로 판단하고 slack_min은 숫자만 쓴다. violated인데 0일 수 "
                     "있다(1분 미만 늦음). ChangeProposal.violations의 return_by에도 같은 숫자가 실린다. 화면이 보여 주는 두 시각"
                     "(분까지)의 차이와 같다. 다른 조건, 후보 판정"
                     "(Candidate.checks), 예상 귀가나 조건 값을 몰라 unknown인 판정은 null이다. 표시용 숫자이고 state·flags·"
                     "승인 판단에는 쓰지 않는다."),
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


PLACE_ID_PREFIXES = {"kakao:": "kakao", "kto:": "kto"}
"""place_id 접두어 → 제공처. 카카오 장소는 "kakao:<id>", 한국관광공사는 "kto:<contentid>".
1.4에서는 주석과 판별 함수(place_id_provider)만 둔다. 접두어 검사는 개발 B 데이터가 들어올 때 한다.
같은 곳이 둘 다 있으면 카카오 ID를 대표로 쓴다(TBD: 개발 B·C 확인)."""


def place_id_provider(place_id: str) -> Optional[str]:
    """place_id 접두어로 제공처("kakao" | "kto")를 돌려준다. 접두어가 없으면 None(막지 않는다)."""
    for prefix, provider in PLACE_ID_PREFIXES.items():
        if place_id.startswith(prefix):
            return provider
    return None


class PlaceSummary(Contract):
    """후보 카드에 보일 장소 요약. 정보가 어디서 왔는지(data_source)와 기준일(as_of)을 카드에 보인다.
    문장에서는 제공처·기준일을 말하지 않는다. 영상에서 온 곳(video)이 아니면 "영상에서 찾은 곳"이라고 하지 않는다."""

    name: str
    data_source: Literal["video", "team", "kto", "kakao"] = Field(
        description="정보 출처. video=영상 분석, team=팀이 미리 등록, kto=한국관광공사, kakao=카카오 장소 검색.")
    as_of: Optional[date] = Field(default=None, description="정보 기준일(날짜, \"YYYY-MM-DD\").")
    category: Optional[str] = None
    address: Optional[str] = Field(default=None, description=(
        "(1.6.8, 선택) 주소. 장소 파일에 있을 때만 채운다. 화면 장소 검색이 지역 이름으로 찾는 데 쓴다."))
    region: Optional[str] = Field(default=None, description=(
        "(1.6.8, 선택) 지역 이름(예: \"경주\"). 장소 파일의 지역 이름이 있으면 그 값, 없으면 주소에서 시·군 이름 하나를 뽑고, 뽑기 어려우면 비운다."))


class PlaceSearchHit(Contract):
    """장소 검색 카드 한 장(1.6.7). 장소 요약은 추천 후보와 같은 PlaceSummary다."""

    place_id: str
    place: PlaceSummary
    photo: Optional[str] = Field(default=None, description=(
        "올린 사진 파일 이름(web/demo/assets/places 아래, 예: \"P433.jpg\"). 지역 파일에 올렸다고 적힌 것만. 없으면 비움."))
    saved: bool = Field(description="지역 파일의 찜인가.")
    addable: bool = Field(description="위치가 있어 코스에 넣을 수 있는가(담기 버튼을 켤지).")


class PlaceSearchResult(Contract):
    """GET /v1/places/search 응답(1.6.7, 읽기만). 지금 서버가 읽는 지역 파일 안에서만 찾는다(외부 API 없음).
    q가 지역 이름과 같으면 그 지역 장소 전부(찜 먼저), 아니면 이름·업종·주소·지역에 q가 든 곳. 없으면 hits는 빈 목록."""

    query: str
    hits: List[PlaceSearchHit]


class Candidate(Contract):
    """origin은 왜 추천했나, area는 어디에 있나, place.data_source는 정보가 어디서 왔나.
    1.4의 새 칸(place, travel_min, detour_min, area)은 모두 선택 칸이다. 숫자는 M4만 채운다(통합 규칙 4).
    개발 C의 진짜 추천이 붙으면 place를 필수로 올린다."""

    id: ID
    list_version: int
    place_id: str  # 장소 검색 결과에 있는 실제 장소만(R-16). 접두어는 PLACE_ID_PREFIXES
    rank: int = Field(description=(
        "목록 전체에서 1부터 이어지는 번호(주제가 바뀌어도 다시 1부터 세지 않는다). 화면 카드의 번호와 말로 고르는 "
        "번호(\"2번\", select_candidate.ranks)가 이것이다(1.5.3)."))
    origin: Literal[
        "saved_exact",       # 찜한 장소 그대로
        "preference",        # 취향 기반
        "similar_to",        # 비슷한 경험 대안
        "destination_area",  # 목적지 주변·가는 길 추천, 관광공사 후보 포함(C-12)
        "preloaded",         # 영상 분석이 실패했을 때의 대체 장소 전용(C-11)
        "discover",          # 목적지 없이 고른 둘러보기 추천(1.5). 같은 목록 버전에서는 같은 결과
    ] = Field(description=(
        "왜 추천했나. 1.5에서 discover(목적지 없이 고른 둘러보기 추천)가 늘었다. "
        "화면 규칙: 모르는 값은 기본 모양으로 그린다."))
    similar_to: Optional[ID] = None
    checks: List[ConditionCheck]
    taste: Taste  # 취향과 조건은 분리한다
    place: Optional[PlaceSummary] = None
    travel_min: Optional[int] = Field(default=None, description="지금 위치에서 이곳까지 걸리는 분. M4가 채운다.")
    detour_min: Optional[int] = Field(
        default=None, description=("이곳에 들르면 늘어나는 주행 시간(분, 올림). 머무는 시간은 넣지 않는다. 목적지가 없거나 "
                                   "다음 지점이 목적지가 아니면 비운다. M4가 채운다(1.5.1 설명)."))
    area: Optional[Literal["on_route", "near_destination"]] = Field(
        default=None, description="어디에 있나. on_route=가는 길, near_destination=목적지 근처. TBD: 값 이름은 개발 C 확인.")
    theme: Optional[str] = Field(
        default=None, description=("둘러보기 추천 묶음 제목(1.5, 예: \"바다 보며 쉬기\"). RecommendResponse.themes 중 하나. "
                                   "묶음 회전은 화면이 받은 목록 안에서 한다. TBD: 묶음 이름은 개발 C 확인."))
    notice: Optional[str] = Field(
        default=None, max_length=80,
        description=("카드에 작게 보일 쉬운 말 안내 한 줄(1.6.6, 선택). 지금은 먼 곳 안내 \"이동이 길어 귀가가 늦어질 수 있어요.\" "
                     "하나다(고른 지역 밖이거나 귀가 판정이 늦음). 지역 우선 추천을 켠 지역 파일(places216)에서만 채운다. "
                     "화면 규칙: 값이 있으면 카드에 그대로 보여 주고, 없으면 아무것도 그리지 않는다."))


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
    place: Optional[PlaceSummary] = Field(
        default=None, description="장소 이름·요약(1.5.1, 선택). M5가 채운다. 모양은 Candidate.place와 같다.")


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


ProposalTrigger = Literal["user", "rain", "delay", "hours", "rest", "revert", "nearby"]
"""변경안이 생긴 까닭. 1.5의 nearby는 주행 중 근처에 찜한 곳이 있어 들르자고 제안한 것(들르기 = 승인, 나중에 = 거절).
화면 규칙: 모르는 값은 기본 모양으로 그린다."""

MAX_STOPS = 4
"""한 일정의 방문지 상한(1.5). 목적지를 포함한 Itinerary.stops 길이 ≤ 4다(출발지·귀가는 세지 않는다).
경유 추가로 이 수를 넘기지 않는다."""


class ViaOption(Contract):
    """코스 초안에 더할 수 있는 경유 후보 하나(1.5). 숫자는 M5가 채운다(통합 규칙 4)."""

    place_id: str
    name: Optional[str] = None
    extra_drive_min: int = Field(ge=0, description="이곳을 들르면 늘어나는 운전 시간(분, 0 이상).")
    return_eta: Optional[datetime] = Field(
        default=None, description="이곳을 들렀을 때의 귀가 예정 시각. 귀가 시각 조건이 없으면 비울 수 있다.")
    stay_min: Optional[int] = Field(
        default=None, ge=0, description="(1.6) 이곳에서 머무는 분(대기 분은 빼고). M5 계산에 쓴 값이다.")
    wait_min: Optional[int] = Field(
        default=None, ge=0, description="(1.6) 이곳에서 기다리는 분(줄·주문 대기). 머무는 분과 따로 보여 준다. 없으면 대기 없음.")


class Advisory(Contract):
    """변경안에 덧붙이는 안내(1.6). 위반(violations)이 아니고, 일정을 바꾸지 않는다. 문장은 서버가 만든다
    (화면은 text를 그대로 보여 주고 숫자를 더하거나 빼지 않는다). 화면 규칙: 모르는 kind는 무시한다."""

    kind: Literal["rain"] = Field(description="rain: 승인 전 날씨 검사에서 초안 방문지에 비가 겹친다.")
    place_ids: List[str] = Field(default_factory=list, description="안내가 걸리는 방문지(초안 stops의 place_id).")
    until: Optional[datetime] = Field(default=None, description="그 상황이 그치는 시각(예: 비가 그치는 시각). 모르면 비운다.")
    text: str = Field(description="서버가 만든 안내 문장(들리는 문장과 같다).")
    simulated: bool = Field(default=False, description="시연용으로 넣은 자료로 만든 안내면 true.")
    note: Optional[str] = Field(default=None, description=(
        "(1.6) 함께 보여 줄 짧은 단서 문장(서버 값, 예: 시연 자료이고 실시간 교통은 반영하지 않았다는 안내). "
        "화면은 그대로 보여 준다. 없으면 보여 주지 않는다."))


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
    via_options: Optional[List[ViaOption]] = Field(
        default=None, description=("이 초안에 더할 수 있는 경유 후보(1.5, 최대 3곳, 귀가·도착 시각 안에 드는 곳만). M5가 계산한다. "
                                   "경유를 더하거나 빼는 것은 POST /v1/proposals/{id}/revise로 새 초안을 연다."))
    detour: Optional[ViaOption] = Field(
        default=None, description=("(1.6) 이 변경안이 더한 경유지의 시간 내역(늘어나는 운전 분·머무는 분·대기 분·귀가 예정). "
                                   "경유지를 더하지 않은 변경안이면 비운다. 비교(전후 귀가 예정)는 diff에 있다."))
    advisories: Optional[List[Advisory]] = Field(
        default=None, description=("(1.6) 승인 전에 알리는 안내(예: 방문지에 비가 겹침). violations에 넣지 않고 일정도 바꾸지 "
                                   "않는다. 없으면 비운다."))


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
    END_TRIP = "end_trip"                  # "여행 끝내줘". "여행 모드 꺼줘"는 end_trip이 아니라 set_mode{daily}
    SET_MODE = "set_mode"                  # "일상 모드로", "여행 모드 꺼줘"(1.4). 여행 모드로 들어가는 말은 start_travel
    ASK_STATUS = "ask_status"              # "지금 무슨 모드야?", "조건 뭐였지?"(1.4, 읽기 전용)
    ANSWER = "answer"                      # 걸린 질문(승인 질문 제외)의 보기 중 하나를 고른 답(1.4)
    UI_ACTION = "ui_action"                # "전체 코스 보여줘", "안내 멈춰"(1.5, 화면만 바꾸는 명령. UI_ACTIONS 카탈로그)
    EDIT_PLAN = "edit_plan"                # "순서 바꿔줘", "거기도 들렀다 가자"(1.5, 코스 초안 고치기 → 새 초안)
    DEPART = "depart"                      # "다음 목적지로 출발하자"(1.5, POST /v1/trips/{id}/depart)
    UNKNOWN = "unknown"


# --- 세션 모드 [주인: A / M6] -----------------------------------------------------

Mode = Literal["travel", "care", "daily", "content", "thinq"]
"""세션 모드. 여행(Trip)과 분리된 M6 세션 상태다. 처음 모드는 daily(DEFAULT_MODE).
daily는 화면의 "홈"(메이트를 고르기 전)이다(1.5에서 값 이름은 두고 뜻만 홈으로). content·thinq는 1.5에서 늘었고
care처럼 전환만 한다. 화면 규칙: 모르는 모드 값은 기본 모양(홈)으로 그린다."""

DEFAULT_MODE = "daily"


# --- 의도별 슬롯 모델 [주인: A / M2] ------------------------------------------------
# Intent.slots는 Dict 그대로 두고, 의도마다 슬롯 모양을 아래 모델로 정한다(SLOT_MODELS, validate_slots).
# 1.4에서 새로 정한 것: set_mode, ask_status, answer, start_travel(place·conditions), set_destination(mode → area),
# forget(target), set_margin(amount·key). 나머지는 지금 규칙 계층·골든셋이 내는 모양 그대로다.


class ConditionSlot(Contract):
    """conditions 슬롯 항목(app/pipeline.condition_patch가 읽는 모양)."""

    key: ConditionKey
    value: Any = None
    unlimited: Optional[bool] = None  # 사용자가 '제한 없음'이라고 말함 → stated_unlimited
    remove: Optional[bool] = None     # 이 키를 지운다
    scope: Optional[Literal["trip", "long_term"]] = None  # 없으면 trip
    replaces: Any = None              # 정정에서 버린 값("전시 말고 공원"의 "전시"). 무시한다
    margin_min: Optional[int] = None
    meridiem: Optional[Literal["am", "pm", "none"]] = Field(
        default=None,
        description=("시각 조건 키 return_by·arrive_by에서만 뜻이 있다(영업시간 hours는 이번 범위 밖). value는 말한 그대로의 시각(한 자리 시 \"3:00\", 24시간 표기면 \"15:00\")이고, "
                     "am/pm = 사용자가 오전·오후를 말함(또는 24시간 표기로 확정), none = 말하지 않음. "
                     "오전·오후를 말하지 않으면 none; 서버 core가 지금 시각 기준으로 정한다. 비우면 시각 조건이 아니다. "
                     "return_by·arrive_by는 core(app/times.py)가 두 자리 24시간 \"HH:MM\"(예: \"15:00\")으로 바꿔 원장에 저장하며, 슬롯 값(\"3:00\")과 다르다. "
                     "meridiem은 저장하지 않는다. 시각 키인데 비어 있으면 받지 않는다. hours는 아직 바꾸지 않는다. "
                     "날짜 없는 시각은 지금 이후 처음 오는 그 시각이고, 귀가 시각은 도착 시각 이후 처음 오는 시각으로 정한다."),
    )


class NoSlots(Contract):
    """슬롯이 없는 의도: stop_suggestions, end_trip, depart(1.5), unknown."""


class ConditionsSlots(Contract):
    """recommend, set_condition."""

    conditions: Optional[List[ConditionSlot]] = None


class StartTravelSlots(Contract):
    place: Optional[str] = None  # 시작하며 말한 목적지("양평 가자"). 확정은 목적지 확정 연산이 한다
    conditions: Optional[List[ConditionSlot]] = None


DestinationArea = Literal["both", "on_route", "near_destination"]
"""목적지 기준 추천 범위. 음성 슬롯 area, DestinationSet.area, Destination.area가 같은 값을 쓴다."""


class SetDestinationSlots(Contract):
    """1.3까지 골든셋의 mode(at|on_the_way)는 area로 바꾼다(mode는 세션 모드를 뜻하게 됐다)."""

    place: str
    area: Optional[DestinationArea] = None  # 없으면 서버가 both로 채운다
    conditions: Optional[List[ConditionSlot]] = None  # "양평 세 시까지" → arrive_by를 한 번에


class SetMarginSlots(Contract):
    margin: Literal["less", "more", "none"]
    amount: Optional[int] = Field(default=None, ge=0, description="사용자가 말한 여유 분(\"20분 여유\"). 말하지 않았으면 비운다.")
    key: Optional[Literal["return_by", "arrive_by"]] = None  # 없으면 서버가 정한다


class SelectCandidateSlots(Contract):
    """번호(ranks)나 말한 장소 이름(names, 1.5) 중 하나로 고른다. 둘 다 있거나 둘 다 없으면 받지 않는다."""

    ranks: Optional[List[Annotated[int, Field(ge=1)]]] = Field(
        default=None, min_length=1, description="고른 후보 번호(1부터). 1개 이상, 각 1 이상.")
    names: Optional[List[Annotated[str, Field(min_length=1)]]] = Field(
        default=None, min_length=1,
        description="말한 장소 이름(1.5, 예: [\"첨성대\", \"황리단길\"]). 서버가 본 목록에서 찾는다. 공백뿐인 이름은 받지 않는다.")

    @model_validator(mode="after")
    def _ranks_or_names(self) -> SelectCandidateSlots:
        if (self.ranks is None) == (self.names is None):
            raise ValueError("ranks와 names 중 하나만 넣는다")
        if self.names is not None and any(not name.strip() for name in self.names):
            raise ValueError("names에 공백뿐인 이름은 넣지 않는다")
        return self


class DecisionSlots(Contract):
    """approve, reject, hold."""

    proposal_id: Optional[ID] = None


class RevertSlots(Contract):
    which: Optional[Literal["previous", "first"]] = None


class MoreDetailsSlots(Contract):
    what: Optional[Literal["rest", "detail"]] = None


class RememberSlots(Contract):
    content: Optional[str] = None
    scope: Optional[Literal["trip", "long_term"]] = None


class ForgetSlots(Contract):
    # 1.4. 기억(DELETE memory)인지 찜 장소(DELETE places)인지. 없으면 되묻고, 기본값으로 지우지 않는다.
    target: Optional[Literal["memory", "saved_place"]] = None
    content: Optional[str] = None


class FindSimilarSlots(Contract):
    place: Optional[str] = None
    reason: Optional[str] = None
    keep_attrs: Optional[List[str]] = None


class RequestRestSlots(Contract):
    place: Optional[str] = None
    duration: Optional[str] = None


class SetModeSlots(Contract):
    mode: Mode


class AskStatusSlots(Contract):
    what: Literal["mode", "conditions", "saved", "memory", "itinerary"]


class AnswerSlots(Contract):
    value: str = Field(description="걸린 질문의 choices[].value 중 하나.")


UiAction = Literal[
    "show_current_location", "show_overview", "pause_guidance", "resume_guidance",
    "show_all_places", "show_recommended", "next_recommendation", "prev_recommendation",
    "search_places", "show_map", "mute_voice", "unmute_voice",
]
"""화면 동작 카탈로그(1.5, 닫힌 목록). 모두 화면만 바꾸는 동작이다: 일정·조건·승인·여행 상태를 바꾸는 버튼
([승인하고 출발], [여행 끝내기] 등)은 넣지 않는다(그것은 의도와 core 연산으로 한다). 새 화면 버튼은 여기 한 줄과
화면 처리기만 더한다."""

UI_ACTIONS_MAX = 32
"""Observed.ui_actions에 넣을 수 있는 이름 수 상한(1.5)."""

UI_ACTION_NAME_MAX = 40
"""Observed.ui_actions 이름 하나의 글자 수 상한(1.5)."""

UI_ACTIONS: Dict[str, str] = {
    "show_current_location": "지도에서 지금 위치를 보여 준다",
    "show_overview": "전체 코스를 한눈에 보여 준다",
    "pause_guidance": "길 안내 화면을 잠시 멈춘다(경로·일정은 그대로)",
    "resume_guidance": "멈춘 길 안내 화면을 다시 보여 준다",
    "show_all_places": "받은 후보 목록 전체를 보여 준다",
    "show_recommended": "추천 묶음 화면으로 돌아간다",
    "next_recommendation": "다음 추천 묶음으로 넘긴다",
    "prev_recommendation": "이전 추천 묶음으로 넘긴다",
    "search_places": "받은 목록 안에서 이름으로 찾는다(text에 검색어)",
    "show_map": "지도 화면을 연다",
    "mute_voice": "음성 안내를 끈다",
    "unmute_voice": "음성 안내를 켠다",
}
"""카탈로그 이름 → 하는 일. 키는 UiAction과 같다(테스트로 고정)."""


class UiActionSlots(Contract):
    """ui_action(1.5). 서버는 action이 observed.ui_actions(지금 화면에서 가능한 동작) 안에 있을 때만 통과시키고
    응답 TurnReply.ui_action으로 화면에 넘긴다(action과 text 그대로). action은 카탈로그 이름만 받는다."""

    action: UiAction
    text: Optional[str] = Field(default=None, description="search_places의 검색어(말한 그대로).")


def _check_revise_args(op: str, place: Optional[str], rank: Optional[int], to_rank: Optional[int]) -> None:
    """초안 고치기 인자 규칙(1.6, 말과 버튼 공통). move는 옮길 곳(이름·place_id 또는 rank)과 to_rank가 모두 있어야 하고,
    to_rank는 move에서만 쓴다. fastest는 인자가 없다."""
    if op == "move":
        if (place is None and rank is None) or to_rank is None:
            raise ValueError("move는 옮길 곳(place_id 또는 rank)과 to_rank가 필요하다")
    elif to_rank is not None:
        raise ValueError("to_rank는 move에서만 쓴다")
    if op == "fastest" and (place is not None or rank is not None):
        raise ValueError("fastest는 인자가 없다")


class EditPlanSlots(Contract):
    """edit_plan(1.5). 코스 초안을 고친다. 결과는 다시 승인이 필요한 새 초안이다(POST /v1/proposals/{id}/revise와 같은 연산).
    1.6의 move·fastest와 to_rank는 규칙 전용이다(LLM 모양에는 없다, nlu/llm_schema.RULE_ONLY)."""

    op: Literal["reorder", "add_stop", "remove_stop", "move", "fastest"]
    place: Optional[str] = Field(default=None, description="말한 장소 이름(경유 추가·빼기, 옮길 곳).")
    rank: Optional[int] = Field(default=None, ge=1, description="말한 번호(경유 후보·방문지 순번, 1부터).")
    to_rank: Optional[int] = Field(
        default=None, ge=1, description="(1.6) move에서 옮길 자리(남은 방문지 기준 순번, 1부터).")

    @model_validator(mode="after")
    def _move_args(self) -> EditPlanSlots:
        _check_revise_args(self.op, self.place, self.rank, self.to_rank)
        return self


SLOT_MODELS: Dict[IntentType, type] = {
    IntentType.START_TRAVEL: StartTravelSlots,
    IntentType.RECOMMEND: ConditionsSlots,
    IntentType.SET_CONDITION: ConditionsSlots,
    IntentType.SET_DESTINATION: SetDestinationSlots,
    IntentType.SET_MARGIN: SetMarginSlots,
    IntentType.SELECT_CANDIDATE: SelectCandidateSlots,
    IntentType.APPROVE: DecisionSlots,
    IntentType.REJECT: DecisionSlots,
    IntentType.HOLD: DecisionSlots,
    IntentType.REVERT: RevertSlots,
    IntentType.STOP_SUGGESTIONS: NoSlots,
    IntentType.MORE_DETAILS: MoreDetailsSlots,
    IntentType.REMEMBER: RememberSlots,
    IntentType.FORGET: ForgetSlots,
    IntentType.FIND_SIMILAR: FindSimilarSlots,
    IntentType.REQUEST_REST: RequestRestSlots,
    IntentType.END_TRIP: NoSlots,
    IntentType.SET_MODE: SetModeSlots,
    IntentType.ASK_STATUS: AskStatusSlots,
    IntentType.ANSWER: AnswerSlots,
    IntentType.UI_ACTION: UiActionSlots,
    IntentType.EDIT_PLAN: EditPlanSlots,
    IntentType.DEPART: NoSlots,
    IntentType.UNKNOWN: NoSlots,
}
"""의도 → 슬롯 모델. 모든 IntentType이 한 번씩 있다."""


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


def validate_slots(intent: Intent) -> Contract:
    """의도의 slots를 SLOT_MODELS의 모델로 검증해 돌려준다. 모양이 틀리면 pydantic ValidationError."""
    return SLOT_MODELS[intent.type].model_validate(intent.slots)


class QuestionChoice(Contract):
    """질문의 보기 하나. 음성 답은 answer{value}, 보기 버튼은 터치 턴의 choice로 같은 value를 보낸다."""

    value: str
    label: str  # 화면 버튼·음성 안내에 쓰는 말


class PendingQuestion(Contract):
    """시스템이 방금 물은 것. "응" 같은 짧은 답은 이 질문에 묶는다.
    kind가 approve_proposal일 때만 긍정 답이 approve가 된다. 그 밖의 질문에 대한 답은 answer 의도다
    (mode_switch면 answer{keep|end}, place_confirm이면 answer{yes|no}).
    화면 규칙: 모르는 kind는 무시한다(1.4에서 종류가 늘었다).
    1.4의 새 종류는 question_id에 대상까지 넣어 만든다(예: "mode_switch:<trip_id>")."""

    question_id: str
    kind: Literal[
        "approve_proposal", "more_candidates", "keep_attrs",
        "destination_choice", "memory_scope", "other",
        "place_confirm", "rating", "mode_switch", "destination", "condition_value",
    ] = Field(description=(
        "1.4에서 더한 종류: place_confirm(영상에서 찾은 장소 확인), rating(방문 평가), "
        "mode_switch(모드를 나갈 때 진행 중 여행을 둘지), destination(어디로 가는지), "
        "condition_value(조건 값, 어느 키인지는 condition_key). place_confirm·rating은 이름만 정했다."))
    options: List[str] = Field(default_factory=list)
    proposal_id: Optional[ID] = Field(
        default=None,
        description="kind가 approve_proposal일 때 이 질문이 묻는 변경안 ID. \"응\"이 어느 변경안에 대한 답인지 보여준다.",
    )
    choices: List[QuestionChoice] = Field(
        default_factory=list, description=(
            "보기. 보기 버튼은 TurnCreate.choice에 value를 넣어 터치 턴으로 보낸다. "
            "약속한 보기 값(1.5): unlimited = 상관없어요·제한 없음, skip = 건너뛰기(선택 질문), "
            "none = 정해진 곳 없어요(목적지 질문). 그 밖의 value는 질문마다 다르다."))
    target_id: Optional[ID] = Field(
        default=None, description="질문 대상 ID(mode_switch면 여행 ID, place_confirm이면 장소 ID, rating이면 끝난 여행 ID(1.6) 등).")
    condition_key: Optional[ConditionKey] = Field(
        default=None, description="kind가 condition_value일 때 묻는 조건 키(예: arrive_by, return_by).")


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
    course_pick: List[ID] = Field(
        default_factory=list, description="지금 목록의 RecommendResponse.course_pick(1.5.3). \"코스 만들어 줘\" 규칙이 쓴다.")
    tts_active: bool = False  # TTS 중 승인 발화는 중단 후 재확인(5장 7번). TurnCreate.barge_in으로 채운다
    pending_question: Optional[PendingQuestion] = None
    mode: Mode = Field(default="travel", description="지금 세션 모드(1.4). 필드가 없는 기존 값은 travel로 읽는다.")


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
    stt_id: Optional[ID] = Field(
        default=None, description=("서버 STT로 받아쓴 결과면 SttResult.stt_id(1.5.2). 단말 STT 결과면 비운다. "
                                   "화면은 이 값을 TurnCreate.stt_id에 그대로 넣는다."))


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
    error_code: str  # 서버 STT 코드는 SttErrorCode(1.5.2). 셸 자체 코드는 TBD(0일차)
    say: Optional[str] = Field(
        default=None, description=("서버 STT가 보낸 안내 문장(SttResult.say 그대로, 1.5.2). 화면은 있으면 이 문장을, "
                                   "없으면(셸 자체 실패, 셸 쪽 STT_FAILED: 네트워크·200 아닌 응답·4초 시간 초과·깨진 응답) "
                                   "화면의 기본 문장 하나를 보이거나 읽는다."))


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
    question_id: Optional[str] = Field(
        default=None, description="화면에 보이던 질문의 question_id(1.4). 보기 버튼(TurnCreate.choice)은 반드시 넣는다.")
    ui_actions: Optional[List[Annotated[str, Field(max_length=UI_ACTION_NAME_MAX)]]] = Field(
        default=None, max_length=UI_ACTIONS_MAX,
        description=("지금 화면에서 할 수 있는 화면 동작 이름(1.5, UI_ACTIONS 카탈로그). 32개 이하, 각 40자 이하. "
                     "카탈로그에 없는 이름은 거절하지 않고 서버가 버린다(버린 수만 지표에 남긴다). 그래서 화면이 서버보다 "
                     "먼저 새 이름을 보내도 된다. ui_action 의도는 걸러낸 목록에 있는 동작만 통과한다. 보내지 않으면 화면 "
                     "동작 발화는 \"지금 화면에서는 할 수 없어요\". 호환: 1.4 서버는 이 칸을 모르는 칸으로 거절하므로 "
                     "서버를 먼저 배포한다."))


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
    choice: Optional[str] = Field(
        default=None,
        min_length=1,
        description=(
            "질문 보기 버튼으로 고른 값(PendingQuestion.choices[].value, 1.4). input_mode가 touch이고 "
            "observed.question_id가 있을 때만 넣을 수 있다. 서버는 M2를 거치지 않고 answer 의도로 처리한다."
        ),
    )

    stt_id: Optional[ID] = Field(
        default=None,
        description=(
            "서버 STT 결과(SttResult.stt_id, 1.5.2)로 만든 턴이면 그 값. 그 세션의 것이고 60초 안에 처음 쓰이면 "
            "서버가 받아쓰기 결과와 턴을 잇고 서버가 받아쓴 글로 턴을 처리한다(text는 비교만 하고 지표로 남긴다). "
            "input_mode가 voice일 때만 넣을 수 있다(아니면 422). 단말 STT·터치·텍스트 턴과 옛 화면은 비운다. "
            "없거나 모르는·만료된·이미 쓴 값이어도 턴은 예전처럼 text로 처리한다."
        ),
    )

    @model_validator(mode="after")
    def _choice_needs_touch_and_question(self) -> TurnCreate:
        if self.choice is not None and (self.input_mode != "touch" or not self.observed.question_id):
            raise ValueError("choice는 input_mode가 touch이고 observed.question_id가 있을 때만 넣는다")
        if self.stt_id is not None and self.input_mode != "voice":
            raise ValueError("stt_id는 input_mode가 voice일 때만 넣는다")
        return self


class TripCreate(Contract):
    departure: Optional[str] = Field(
        default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$",
        description="(1.6.9, 선택) 시연 출발 시각 \"HH:MM\". 주면 이 여행의 시연 시계를 시연 날짜의 그 시각으로 두고 시작한다"
                    "(주행 시연용). 시연 시계(TRAVEL_SIM_START)가 없는 서버면 VALIDATION_ERROR. 없으면 지금과 같다.")
    session_id: ID
    request_id: ID
    start: Optional[str] = Field(
        default=None, min_length=1, max_length=40,
        description="출발·귀가 지역 이름(1.6.5, 선택). 지역 파일이 아는 목적지 이름(예: '양양')이면 그 지역 점에서 출발하고 "
                    "그리로 돌아온다. 1.6.9부터 지역 파일의 장소 이름(예: '첨성대')도 받아 그 장소 위치에서 출발·귀가한다(목적지 이름이 먼저). "
                    "없으면 지금처럼 지역 파일의 집. 모르는 이름은 VALIDATION_ERROR.")


class TripConditionInput(Contract):
    """클라이언트 입력용. updated_at·version은 M6가 clock.now()와 원장 버전으로 채운다."""

    key: ConditionKey
    value: Any
    scope: Literal["trip", "long_term"]
    source: Literal["utterance", "touch", "location", "api", "injected", "profile"]
    stated_unlimited: Optional[bool] = None
    margin_min: Optional[int] = None  # key가 'return_by' 또는 'arrive_by'일 때만


class ConditionPatch(Contract):
    """응답은 ConditionLedger. 바뀐 조건만 보낸다. 원장 버전이 오르면 M6는
    열린 변경안을 stale로 돌린다.

    1.5.3
    - 이 API는 추천을 다시 계산하지 않는다. 저장한 뒤 화면이 추천을 다시 불러야 한다(POST /v1/trips/{id}/recommend,
      base_version은 응답 원장의 version). 그 전의 후보 목록으로는 코스를 만들 수 없다(STALE_VERSION).
    - 여러 조건을 한 번에 저장할 수 있다(set 여러 개, 버전은 한 번 오른다). set에 있는 키를 묻던 음성 질문
      (condition_value, 준비 질문 포함)이 걸려 있으면 서버가 지운다. 화면이 답한 질문에 늦게 온 말이 답하지 않는다.
    - mood는 값 하나 또는 목록이다(ConditionKey 설명의 저장 규칙)."""

    request_id: ID
    base_version: int
    set: List[TripConditionInput] = Field(default_factory=list)
    remove: List[ConditionKey] = Field(default_factory=list)


class RecommendRequest(Contract):
    request_id: ID
    base_version: int  # 조건 원장 버전
    include_place_ids: Optional[List[str]] = Field(
        default=None, max_length=4,
        description=("같은 여행에서 장소 검색(GET /v1/places/search)으로 고른 곳(1.6.7, 선택). 찜처럼 추천에 넣고 목적지 목록에서는 "
                     "앞에 둔다. 코스 만들기·승인은 그대로다(고른 뒤 이 목록의 후보 ID로 POST /v1/itineraries). "
                     "지역 파일에 없는 ID는 무시한다. 4곳 이하."))


MAX_CANDIDATES = 5
"""주제 없는 추천 목록(목적지 흐름)의 후보 상한(1.5.3). RecommendResponse.candidates 설명."""
MAX_CANDIDATES_PER_THEME = 4
"""둘러보기 추천(themes 있음)에서 주제 하나에 담는 후보 상한(1.5.3)."""
MAX_THEMED_CANDIDATES = 16
"""둘러보기 추천 한 목록의 후보 상한(1.5.3, 주제 4개 × 4곳). 다음 추천은 서버 풀 없이 이 목록 안에서 화면이 주제를 넘긴다."""
MAX_COURSE_PICK = 3
"""서버가 골라 주는 코스 후보 수 상한(1.5.3, RecommendResponse.course_pick)."""


class RecommendResponse(Contract):
    list_version: int
    condition_version: int  # 계산에 쓴 조건 원장 버전
    candidates: List[Candidate] = Field(
        description=("추천 후보(1.5.3). themes가 있으면 주제(theme)당 최대 MAX_CANDIDATES_PER_THEME(4)곳, 한 목록에 최대 "
                     "MAX_THEMED_CANDIDATES(16)곳을 한 번에 준다(다음 추천은 서버에 다시 묻지 않고 화면이 주제를 넘긴다). "
                     "themes가 없으면(목적지 흐름) 한 목록 최대 MAX_CANDIDATES(5)곳이다. 모자라면 실제 개수만 온다(채우지 "
                     "않는다). 코스에 담을 수 있는 곳은 MAX_STOPS(4)곳이다(POST /v1/itineraries)."))
    shortage: bool = Field(
        default=False, description=("후보가 상한(themes가 있으면 MAX_THEMED_CANDIDATES(16)곳, 없으면 MAX_CANDIDATES(5)곳)보다 "
                                    "적을 때 true(R-16, 오류가 아니다)."))
    themes: Optional[List[str]] = Field(
        default=None, description=("둘러보기 추천 묶음 제목 목록(1.5, 화면 표시 순서). 후보의 theme가 이 중 하나다. "
                                   "1.5.3: 주제 순서는 서버 한 곳에서 정한다. 화면은 이 순서를 그대로 그리고 다시 "
                                   "정렬하지 않는다."))
    course_pick: List[ID] = Field(
        default_factory=list,
        description=("1.5.3. 서버가 골라 둔 코스 후보 ID(최대 MAX_COURSE_PICK(3)곳, 코스 순서). 이 목록의 후보 중 조건 "
                     "위반(checks의 violated)이 없는 곳을 취향 점수(taste.score) 높은 순으로 고른다(같으면 rank 순). "
                     "모자라면 있는 만큼, 맞는 곳이 없으면 빈 목록이다(화면은 코스를 만들지 않고 안내한다). 화면은 "
                     "이 ID 그대로 POST /v1/itineraries를 부른다(승인 흐름은 같다). 말로 \"코스 만들어 줘\"도 같은 "
                     "후보로 같은 연산을 한다."))


class ItineraryCreate(Contract):
    """POST /v1/itineraries 본문(코스 초안 만들기). 고른 곳은 1곳 이상, MAX_STOPS(4)곳 이하다(1.5.3).
    목적지가 있으면 한 자리를 비워 3곳까지 고른다. 서버가 목적지를 붙이지는 않는다. 넘으면 VALIDATION_ERROR."""

    request_id: ID
    trip_id: ID
    candidate_ids: List[ID] = Field(description=(
        "고른 후보 ID(고른 순서). MAX_STOPS(4)곳 이하, 목적지가 있으면 한 자리를 비워 3곳까지(1.5.3). "
        "서버가 목적지를 붙이지는 않는다."))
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
    reply: Optional[TurnReply] = Field(default=None, description=(
        "(1.6.1) 결정과 함께 서버가 건 질문과 그 문장. 명세 흐름에서 카페 변경안을 거절하면(버튼 [다음에 갈게요]) 말 "
        "\"다음에 가자\"와 같은 일(거절 + 다음에 갈 곳 저장 + 직행 확인 질문)을 하고 같은 문장(rest.later)을 싣는다. "
        "다른 변경안이 아직 열려 있으면 말과 같이 질문을 걸지 않고 질문 없는 문장(rest.later.noq)과 "
        "pending_question null을 싣는다(거절·저장은 한다). "
        "text를 읽어 주고 pending_question의 보기를 그린다. speech_id는 그 문장의 미리 만든 소리가 서버 TTS 캐시에 "
        "있을 때만 붙는다(없으면 null, 단말 TTS로 text를 읽는다). 그 밖의 결정이면 null. 같은 request_id로 다시 보낸 결정은 "
        "처음 reply를 그대로 돌려준다(replayed, 질문을 다시 걸지 않는다). 다른 요청으로 이미 거절된 안을 다시 거절하면 null."))


class DemoInject(Contract):
    trip_id: Optional[ID] = Field(default=None, description=(
        "(1.6.9, 선택) 상황을 넣을 여행. 주면 그 여행에만 넣는다(모르는 여행이면 NOT_FOUND). 없으면 지금과 같이 "
        "확정 코스가 있는 진행 중 여행 하나를 서버가 고른다(여러 개면 VALIDATION_ERROR)."))
    request_id: ID  # 두 번 탭·재전송으로 같은 상황이 두 번 들어가지 않게 한다
    kind: Literal["rain", "delay", "hours", "rest", "nearby", "clock"] = Field(description=(
        "nearby(1.5): 근처에 찜한 곳. clock(1.6): 시연 시계를 앞으로 옮긴다(params.at = \"HH:MM\", 여행 날짜 안, "
        "시연 시계가 멈춰 있을 때만). 옮기면 열린 변경안은 stale로 닫힌다."))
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


class TripProgress(Contract):
    """여행 진행 상태(1.5, 최소 정의). 방문 기록은 Stop.visited, 다음 출발은 POST /v1/trips/{id}/depart."""

    stop_index: int = Field(ge=0, description=("지금 향하거나 머무는 방문지의 순번(확정 일정 stops의 0부터). 마지막 방문지를 "
                                               "떠난 뒤(귀가 구간)는 stop_index == len(stops)다(검사는 서버 ⑧)."))
    at_stop: bool = Field(description="그 방문지에 도착해 머무는 중인가(false면 가는 중).")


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
    progress: Optional[TripProgress] = Field(
        default=None, description="주행 진행 상태(1.5). 출발 전이면 비운다. 화면 저장소 복원 대신 이것을 읽는다.")


class TurnReply(Contract):
    """응답 문장. 숫자는 M4·M5가 만든 값을 values로 받아 끼우기만 한다(통합 규칙 4)."""

    template_id: str
    values: Dict[str, Any] = Field(default_factory=dict)
    text: str  # render(template_id, values) 결과
    speak: bool = True
    pending_question: Optional[PendingQuestion] = None  # 이 응답이 무언가를 물었다면
    ui_action: Optional[UiActionSlots] = Field(
        default=None, description=("화면이 실행할 화면 동작(1.5, {action, text}). ui_action 의도가 통과했을 때만 있다. "
                                   "text는 사용자가 한 말이므로 글자로만 쓴다(검색창에 넣기). 마크업이나 명령으로 해석하지 않는다."))
    suggestions: Optional[List[str]] = Field(
        default=None, description=("지금 할 수 있는 말 예시(1.5). 화면은 버튼으로 보이고, 누르면 그 글을 텍스트 턴으로 보낸다"
                                   "(음성과 같은 길)."))
    speech_id: Optional[ID] = Field(
        default=None, description=("서버가 만든 이 응답의 소리(1.5.2). 있으면 화면이 speech_url을 만들어 "
                                   "speak(text, turn_id, {speech_url})로 넘긴다(speech_url = GET /v1/speech/{speech_id}). "
                                   "M1이 그 주소로 받아 재생하고, 404거나 받지 못하면 단말 TTS로 text를 읽는다. "
                                   "서버 TTS가 켜졌을 때(TTS_ENGINE) 채운다(꺼져 있거나 하루 한도·글자 상한이면 null). "
                                   "GET 시간 초과가 이어져 쉬는 동안(시간 초과 쉼)에는 null이다(소리가 캐시에 다 있는 응답만 예외로 채운다). "
                                   "mode.changed의 announce는 만들기를 시작하지 않아, 소리가 캐시에 없으면 null이다. "
                                   "턴은 소리를 기다리지 않으므로 아직 만드는 중일 수 있다: GET이 최대 3.5초 기다렸다가 "
                                   "내거나 404다(speech_id가 있어도 소리가 아직 없을 수 있다. 클라이언트의 소리 받기 제한은 3.5초보다 길어야 한다). 소리는 늘 이 응답의 text 그대로다(들리는 문장 = 실린 질문). "
                                   "없으면 지금처럼 단말 TTS로 text를 읽는다."))


SttStatus = Literal["ok", "noisy", "empty", "failed"]
"""서버 STT 결과(1.5.2). ok: 받아썼다(text 있음). noisy: 주변이 시끄러워 음성으로 판정하지 않았다(터치 안내).
empty: 말을 알아듣지 못했다(처음은 다시 말해 달라, 연속 두 번째부터 터치 안내). failed: 받아쓰기를 하지 못했다
(꺼짐·시간 초과·외부 오류·하루 한도. 터치 안내)."""


SttErrorCode = Literal["STT_NOISY", "STT_EMPTY", "STT_USE_TOUCH", "STT_FAILED"]
"""SttResult.error_code(1.5.2, 닫힌 목록). 셸(M1)은 이 값을 브리지 error 이벤트의 error_code로 그대로 내보낸다.
STT_NOISY: 시끄러워 터치로. STT_EMPTY: 다시 말해 달라(처음 빈 결과). STT_USE_TOUCH: 연속 빈 결과라 터치로.
STT_FAILED: 서버 받아쓰기를 하지 못했다(셸이 단말 인식으로 돌아갈지 판단하는 신호)."""


class SttResult(Contract):
    """POST /v1/sessions/{session_id}/stt 응답(1.5.2). 본문은 audio/wav 그대로 올린다(PCM 16bit, 16kHz 모노).
    녹음은 startListening부터 stopListening까지이고, 15초가 되면 셸이 스스로 끝내고 올린다.

    화면 순서: status가 ok면 text로 POST /v1/turns(input_mode "voice", stt_id 포함)를 보낸다. ok가 아니면 턴을
    만들지 않고 say를 보이거나 읽는다. 서버는 오디오와 받아쓴 글을 저장하거나 로그에 남기지 않는다."""

    status: SttStatus
    text: Optional[str] = Field(default=None, description="받아쓴 글. status가 ok일 때만 있다.")
    stt_id: ID = Field(description="이 받아쓰기의 ID(서버가 만든다). 턴과 잇기 위해 TurnCreate.stt_id에 넣는다.")
    error_code: Optional[SttErrorCode] = Field(
        default=None, description=("status가 ok가 아닐 때의 코드(닫힌 목록). noisy → STT_NOISY, empty → STT_EMPTY(처음) 또는 "
                                   "STT_USE_TOUCH(연속 두 번째부터), failed → STT_FAILED. 셸은 브리지 error로 그대로 낸다."))
    say: Optional[str] = Field(
        default=None, description=("status가 ok가 아닐 때 화면이 보이거나 읽을 짧은 안내(서버가 만든다). "
                                   "셸은 브리지 error의 say로 그대로 낸다. "
                                   "예: \"다시 말씀해 주세요\", \"주변이 시끄러워요, 화면으로 눌러 주세요\"."))

    @model_validator(mode="after")
    def _status_pairs(self) -> SttResult:
        if self.status == "ok" and not self.text:
            raise ValueError("status가 ok면 text가 있어야 한다")
        if self.status == "ok" and self.error_code is not None:
            raise ValueError("status가 ok면 error_code를 넣지 않는다")
        if self.status == "failed" and self.error_code is None:
            raise ValueError("status가 failed면 error_code가 있어야 한다")
        return self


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


class ProposalRevise(Contract):
    """POST /v1/proposals/{id}/revise 본문(1.5, 코스 초안 고치기). 응답은 ProposalResult(새 초안).
    변경안을 고치지 않는다: 옛 초안을 stale로 닫고(ProposalResolvedData.replaced_by = 새 초안 ID) 새 초안을 연다.
    변경안은 만든 그대로 승인된다는 불변식을 지키고, 옛 초안의 늦은 "응"은 승인되지 않는다.
    - reorder: 방문 순서를 바꾼다(뜻은 개발 C 확인).
    - add_stop: 경유 후보(via_options)를 더한다. place_id 또는 rank(via_options 순번, 1부터) 중 하나.
      둘 다 없으면 첫 후보를 더한다.
    - remove_stop: 방문지를 뺀다. place_id 또는 rank(초안 stops 순번, 1부터) 중 하나. 둘 다 없으면 서버가 409로 거절한다.
    - move(1.6): 남은 방문지 하나를 to_rank 자리로 옮기고 그 순서 그대로 계산한다. place_id 또는 rank(남은 방문지 순번,
      1부터)와 to_rank(옮길 자리, 남은 방문지 기준 1부터)가 모두 필요하다(없으면 422).
    - fastest(1.6): 남은 방문지를 엔진이 고른 순서(위반이 가장 적고 귀가가 가장 이른 순서)로 다시 짠다. 인자가 없다(넣으면 422).
    비교는 새 칸 없이 새 초안의 diff(전후 귀가 예정)로 한다.
    place_id와 rank를 함께 넣으면 422. to_rank는 move에서만 쓴다(그 밖이면 422). 방문지는 MAX_STOPS를 넘지 않는다."""

    request_id: ID
    base_version: int = Field(description="고치려는 초안의 확정 기준 버전(ChangeProposal.base_version).")
    op: Literal["reorder", "add_stop", "remove_stop", "move", "fastest"]
    place_id: Optional[str] = None
    rank: Optional[int] = Field(default=None, ge=1)
    to_rank: Optional[int] = Field(default=None, ge=1, description="(1.6) move에서 옮길 자리(남은 방문지 기준, 1부터).")

    @model_validator(mode="after")
    def _place_or_rank(self) -> ProposalRevise:
        if self.place_id is not None and self.rank is not None:
            raise ValueError("place_id와 rank 중 하나만 넣는다")
        _check_revise_args(self.op, self.place_id, self.rank, self.to_rank)
        return self


class DepartRequest(Contract):
    """POST /v1/trips/{id}/depart 본문(1.5, 다음 목적지로 출발). 응답은 Trip(progress 포함).
    지금 방문지를 방문 기록(Stop.visited)에 남기고 다음 방문지로 간다. 재계획·귀가 예정은 M5가 한다."""

    request_id: ID
    base_version: Optional[int] = Field(default=None, description="확정 일정 버전(넣으면 다를 때 거절). TBD: 필수 여부는 서버 ⑧에서 정한다.")


PrepQuestionKey = Literal["destination", "arrive_by", "return_by", "companions", "mood"]
"""준비 질문 키(1.5). 서버가 순서대로 묻고 아는 것은 건너뛴다(1.5.3): companions(동행) → mood(분위기) →
return_by(귀가 시각). 여행은 목적지 없이 이 순서로 시작하고, 세 답이 모이면 서버가 바로 추천한다(동행·분위기는
건너뛸 수 있다). 목적지 흐름은 따로 남는다: 목적지를 말하면 목적지를 확정하고, destination 질문에 답하면
arrive_by(도착 시각)를 물은 뒤 companions → mood를 잇는다. 질문 종류는 1.4의 destination·condition_value다.
보기 값(1.5.1 확정, PendingQuestion.choices): companions = solo·friends·family·skip, mood = relaxed·food·culture·view·skip
(1.5.3: view(경치)도 보기다). skip(건너뛰기)은 원장에 넣지 않는다. 화면 버튼도 같은 값을 보낸다. question_id는
"prep:<여행ID>:<키>"이고 순서가 바뀌어도 그대로다."""


class AskRequest(Contract):
    """POST /v1/trips/{id}/ask 본문(1.5, 준비 질문 걸기). 응답은 AskResult.
    - key가 있으면 그 질문 하나를 다시 건다. 답하면 순서(PrepQuestionKey)대로 남은 질문 중 아직 모르는 것을 잇고,
      없으면 바로 추천한다(1.5.3).
    - key가 없으면 "처음부터 다시"(\"조건 다시 고를게\"): 첫 질문(companions)부터 순서대로 다시 묻고, 이미 아는 답도
      다시 물어 덮어쓴다. 마지막 답 뒤에 바로 추천한다(1.5.3)."""

    request_id: ID
    key: Optional[PrepQuestionKey] = Field(default=None, description="다시 걸 질문. 없으면 처음부터 다시.")


class AskResult(Contract):
    """POST /v1/trips/{id}/ask 응답. 건 질문은 reply.pending_question에 있다."""

    reply: TurnReply
    replayed: bool = False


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


RatingMark = Literal["again", "good"]  # 회고 답(TripSummary.ratings 값). 서버가 만든 보기 값(again:<place_id>·good:<place_id>)의 앞부분과 같다


class TripSummary(Contract):
    """POST /v1/trips/{id}/end 응답."""

    trip: Trip
    visits: List[VisitSummary]
    expired_condition_keys: List[ConditionKey]  # scope == "trip"이라 사라진 조건
    replayed: bool = False
    reply: Optional[TurnReply] = Field(default=None, description=(
        "(1.6) 종료와 함께 서버가 건 질문과 그 문장(명세 회고: 버튼으로 끝내도 말로 끝낼 때와 같은 문장). "
        "text를 읽어 주고 pending_question의 보기를 그린다. 질문을 걸지 않은 종료면 null. 같은 request_id로 다시 보낸 "
        "종료는 처음 reply를 그대로 돌려준다(replayed). 다른 요청으로 이미 끝난 여행을 다시 끝내면(replayed) null. "
        "speech_id는 서버 TTS가 켜져 있으면 붙고(1.6.3: 소리가 캐시에 없으면 만들기를 시작만 하고 기다리지 않는다), "
        "꺼져 있거나 하루 한도·글자 상한·시간 초과 쉼이면 null이다(단말 TTS로 text를 읽는다)."))
    later_places: List[str] = Field(default_factory=list, description=(
        "(1.6.3) \"다음에 갈 곳\"으로 남긴 장소의 이름(저장한 순서, 중복 없음). 카페 변경안을 [다음에 갈게요]·말 "
        "\"다음에 가자\"로 거절하면 저장하고(명세 흐름), 그때 문장(rest.later)에 읽어 준 그 이름이다. 없으면 빈 목록. "
        "화면이 보여 주기만 하고 추천·일정에는 쓰지 않는다. 종료 응답에는 종료 때까지 남긴 곳이 실린다."))
    ratings: Dict[str, RatingMark] = Field(default_factory=dict, description=(
        "(1.6.3) 회고 답(명세 S13 rating 질문): 장소 ID(VisitSummary.place_id와 같다) → \"again\"(또 가고 싶어요) 또는 "
        "\"good\"(좋았어요). 답하지 않았거나 \"나중에 할게요\"면 그 장소 키는 없다(모두 없으면 빈 객체). 별점 숫자는 "
        "아니다. 회고 답은 종료 응답 뒤에 오므로 처음 종료 응답은 보통 빈 객체이고, 최신 값은 같은 여행의 종료를 새 "
        "request_id로 다시 보내면(replayed=true) 그때의 값으로 돌려준다(같은 request_id 재전송은 처음 응답 그대로). "
        "화면이 보여 주기만 하고 추천에는 쓰지 않는다."))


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
    kind: Literal["rain", "delay", "hours", "rest", "nearby", "clock"]
    simulated: Literal[True] = True
    replayed: bool = False


class DemoClock(Contract):
    """GET /v1/demo/clock?session_id= 응답(1.6). 그 세션의 진행 중 여행이 판단에 쓰는 시각(읽기만, 시계를 만들거나
    흐르게 하지 않는다)."""

    now: datetime = Field(description="판단 기준 시각(KST).")
    basis_clock: Literal["sim", "real"] = Field(description="sim이면 시연 시계, real이면 서버 시각.")
    frozen: bool = Field(description="시연 시계가 멈춰 있으면 true(kind=clock 주입은 이때만 받는다). real이면 false.")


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
# 세션 모드 (1.4) [주인: A / M6]
# 모드는 말한 즉시 바뀐다. 진행 중 여행이 있고 travel에서 나가면 "여행은 그대로 둘까요?"(mode_switch)를
# 여행당 한 번 묻는다. 답이 없으면 유지. POST /v1/trips는 모드도 travel로 바꾸고, 여행을 끝내면 daily가 된다.
# ===========================================================================


class SessionState(Contract):
    """GET /v1/sessions/{id} 응답. M6 세션 상태(Trip과 분리)."""

    session_id: ID
    mode: Mode  # 서버가 채운다. 처음 세션은 DEFAULT_MODE(daily)
    mode_version: int = Field(description="모드가 바뀔 때마다 1씩 오른다. 가진 것보다 낮은 mode.changed는 버린다.")
    active_trip_id: Optional[ID] = None  # 진행 중 여행. 모드가 travel이 아니어도 유지 중인 여행이 있을 수 있다
    updated_at: datetime = Field(description="모드가 마지막으로 바뀐 시각(질문이 바뀌어도 그대로).")
    pending_question: Optional[PendingQuestion] = Field(
        default=None,
        description=("지금 서버가 기다리는 질문(1.4). SessionState가 나가는 어디서나(GET 세션, PUT 모드 응답, "
                     "mode.changed의 session) 같은 값이다. 이벤트를 놓친 화면이 다시 붙었을 때 보기 버튼을 그리는 데도 "
                     "쓴다. 없거나 만료됐으면 null."))


class SessionSnapshot(Contract):
    """GET /v1/sessions/{id}/snapshot 응답(1.6.4, 읽기만). 새로고침·재접속한 화면이 지금 상태를 한 번에 받아 통째로 교체한다.

    지난 이벤트를 다시 보내지 않는다(이벤트 재전달 없음). 화면은 이 값으로 그린 뒤 seq가 이 값 이하인 WS 이벤트를 버린다.
    읽기는 아무것도 바꾸지 않는다: 질문을 다시 걸거나 유효 시간(60초)을 늘리지 않고, 확정 일정·변경안·후보도 그대로다.
    처음 보는 세션은 GET /v1/sessions/{id}처럼 daily로 등록한다."""

    session: SessionState = Field(description=(
        "GET /v1/sessions/{id}와 같은 값. pending_question은 지금 유효한 질문만 싣는다(60초 규칙 그대로). "
        "화면은 이 질문의 보기 버튼을 다시 그리되 문장을 다시 읽어 주지 않는다."))
    trip: Optional[Trip] = Field(default=None, description=(
        "진행 중 여행(session.active_trip_id). 없으면 null. 진행 상태(progress)와 버전(condition·list·itinerary)을 여기서 읽는다."))
    ledger: Optional[ConditionLedger] = Field(default=None, description="진행 중 여행의 조건 원장. 여행이 없으면 null.")
    itinerary: Optional[Itinerary] = Field(default=None, description=(
        "진행 중 여행의 확정 일정(trip.itinerary_version 버전, 방문 기록 Stop.visited 포함). 확정본이 없으면 null."))
    open_proposals: List[ChangeProposal] = Field(default_factory=list, description=(
        "진행 중 여행의 열린 변경안(status open). 승인·거절은 지금처럼 각 변경안 ID와 base_version으로 보낸다."))
    candidates: List[Candidate] = Field(default_factory=list, description=(
        "최신 후보 목록(trip.list_version 버전). 추천 전이면 빈 목록."))
    clock: DemoClock = Field(description="GET /v1/demo/clock과 같은 값(판단 기준 시각, 읽기만).")
    seq: int = Field(ge=0, description=(
        "이 상태까지 반영된 이 세션의 마지막 WS 이벤트 seq(아직 없으면 0). 화면은 seq가 이 값 이하인 이벤트를 버린다."))


class ModeChange(Contract):
    """PUT /v1/sessions/{id}/mode 본문. request_id 멱등(같은 요청은 같은 결과를 replayed=true로)."""

    request_id: ID
    mode: Mode


class ModeChangeResult(Contract):
    """PUT /v1/sessions/{id}/mode 응답."""

    session: SessionState
    trip: Optional[Trip] = None  # 진행 중(유지 중) 여행
    question: Optional[PendingQuestion] = Field(
        default=None, description="travel에서 나갈 때 진행 중 여행이 있으면 mode_switch 질문(여행당 한 번).")
    replayed: bool = False


# ===========================================================================
# 목적지 (1.4) [주인: A / M6, 장소 검색은 B / M7]
# 확정된 목적지만 조건 원장 destination에 들어간다. 음성(set_destination)과 버튼이 같은 "목적지 확정" 연산을 부른다.
# 화면 규칙: 목적지는 조건 PATCH로 보내지 않는다.
# ===========================================================================


class Destination(Contract):
    """조건 원장 destination 키의 값."""

    place_id: str  # 장소 검색 결과의 실제 장소(K-02: place_id만 저장)
    name: str
    area: DestinationArea = Field(description=(
        "추천을 어디서 찾을지. both=가는 길과 목적지 근처 모두, on_route=가는 길, near_destination=목적지 근처. "
        "서버가 항상 채운다(말이 없으면 both). set_destination 슬롯 area와 같은 값이다."))
    query: Optional[str] = Field(default=None, description="사용자가 말하거나 입력한 말(예: \"양평\"). 검색에 쓴 그대로.")
    lat: Optional[float] = None  # TBD: 좌표 저장 가능 여부는 개발 B 확인(K-02)
    lng: Optional[float] = None


class DestinationSet(Contract):
    """POST /v1/trips/{id}/destination 본문. query(검색할 말)와 place_id(보기에서 고른 장소) 중 하나만 보낸다.
    set의 조건(예: arrive_by)은 목적지와 한 번의 원장 반영으로 저장한다."""

    request_id: ID
    base_version: int  # 조건 원장 버전
    query: Optional[str] = None
    place_id: Optional[str] = None
    area: DestinationArea = "both"  # 음성 set_destination 슬롯 area와 같다
    set: List[TripConditionInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_of_query_or_place(self) -> DestinationSet:
        if (self.query is None) == (self.place_id is None):
            raise ValueError("query와 place_id 중 하나만 넣는다")
        return self


class DestinationResult(Contract):
    """POST /v1/trips/{id}/destination 응답.
    set=1곳이라 저장함, choose=2~3곳이라 destination_choice 질문, not_found=0곳(원장 그대로)."""

    status: Literal["set", "choose", "not_found"]
    ledger: ConditionLedger
    destination: Optional[Destination] = None  # status == set일 때
    question: Optional[PendingQuestion] = None  # status == choose일 때
    replayed: bool = False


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
    replaced_by: Optional[ID] = Field(
        default=None, description=("status == stale이고 초안 고치기(revise)로 닫혔으면 대신 연 새 초안의 변경안 ID(1.5). "
                                   "옛 초안의 늦은 승인은 받지 않는다."))


class ConditionUpdatedData(Contract):
    ledger: ConditionLedger = Field(
        description="trip_id, version 포함. 부분 갱신이 아니라 통째로 바꿔 끼운다. 가진 version보다 낮으면 버린다.")
    changed_keys: List[ConditionKey]


class SituationDetectedData(Contract):
    trip_id: ID
    kind: Literal["rain", "delay", "hours", "rest", "nearby", "clock"]
    simulated: bool
    itinerary_version: int  # 어느 확정 일정을 놓고 감지했는지
    basis_time: datetime
    details: Dict[str, Any] = Field(default_factory=dict)  # TBD(0일차): C(M5)가 확정


class ModeChangedData(Contract):
    """세션 모드가 바뀜(1.4). 말·버튼 어느 쪽으로 바꿔도 온다."""

    session: SessionState = Field(description="mode_version 포함. 가진 mode_version보다 낮으면 버린다.")
    previous_mode: Mode
    announce: Optional[TurnReply] = Field(
        default=None, description="사용자 턴 없이 읽어 주는 한 줄(예: mode_switch 질문). pending_question이 실릴 수 있다.")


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


class ModeChangedEvent(WsEnvelope):
    type: Literal["mode.changed"]
    data: ModeChangedData


WsEvent = Annotated[
    Union[
        TurnStateEvent, ContentJobEvent, CandidatesReadyEvent, ItineraryUpdatedEvent,
        ProposalOpenEvent, ProposalResolvedEvent, ConditionUpdatedEvent,
        SituationDetectedEvent, VehicleStateEvent, ModeChangedEvent,
    ],
    Field(discriminator="type"),
]
"""검증·스키마 생성은 TypeAdapter(WsEvent)로 한다. 화면 규칙: 모르는 type의 이벤트는 무시한다(1.4에서 mode.changed가 늘었다)."""


__all__ = [name for name in dir() if not name.startswith("_")]
