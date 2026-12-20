"""개발 C(M4·M5) 소유 계약 초안. 개정안 v0.3 4-3 기준.

스키마 원본은 개발 A의 schemas.py 하나다. 이 파일은 C가 자기 부분을 쓴 초안이며,
A 승인 후 그쪽으로 옮기고 여기서는 import로 바꾼다. 시각은 모두 오프셋 포함.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import AwareDatetime, BaseModel, Field, model_validator

CheckState = Literal["met", "violated", "unknown", "not_applicable"]
ClockKind = Literal["sim", "real"]
FactSource = Literal["api", "team_survey", "injected", "preloaded", "none"]
CandidateOrigin = Literal["saved_exact", "preference", "similar_to", "destination_search", "preloaded", "route_corridor",
                          "discover"]   # discover: 목적지 없이 출발 위치 주변에서 찾은 둘러보기 후보(계약 1.5)


class GeoPoint(BaseModel):
    lat: float
    lng: float


# ---- 조건 원장 (M6 저장, C 판정) ----------------------------------------------
class TripCondition(BaseModel):
    key: str                      # origin, return_by, max_distance, weather, hours, companions, parking, crowd, place_type, walking …
    value: Any = None             # None이면 '확인되지 않은 제한'
    scope: Literal["trip", "long_term"] = "trip"
    source: Literal["utterance", "touch", "location", "api", "injected", "profile"] = "utterance"
    stated_unlimited: bool = False  # 사용자가 '제한 없음'이라고 직접 말함
    margin_min: Optional[int] = None   # return_by·arrive_by 전용(C-2). None이면 정책 기본값 10
    updated_at: Optional[AwareDatetime] = None
    version: int = 1


class ConditionCheck(BaseModel):
    key: str
    state: CheckState
    reason_code: str
    evidence: Optional[str] = None
    data_source: str
    fetched_at: Optional[AwareDatetime] = None
    basis_time: AwareDatetime
    basis_clock: ClockKind
    flags: list[Literal["margin_short"]] = Field(default_factory=list)  # 충족이지만 귀가 여유 부족(C-2). 지표는 충족 집계
    slack_min: Optional[int] = None  # return_by·arrive_by: 조건 시각까지 남는 분(내림). 음수면 늦음
    place_id: Optional[str] = None   # 장소 단위 판정이면 그 장소


# ---- 출처가 있는 장소 정보 -----------------------------------------------------
class OpenInterval(BaseModel):
    open: AwareDatetime
    close: AwareDatetime


class Fact(BaseModel):
    """장소 정보 한 칸. value가 None이면 확인 불가다."""
    value: Any = None
    source: FactSource = "none"
    fetched_at: Optional[AwareDatetime] = None   # API 조회 시각 또는 팀 확인 시각


class HoursFact(Fact):
    value: Optional[list[OpenInterval]] = None   # 그날의 영업 구간. []는 휴무


class PlaceInfo(BaseModel):
    place_id: str
    name: Optional[str] = None
    category: Optional[str] = None
    location: Optional[GeoPoint] = None
    indoor: Fact = Field(default_factory=Fact)    # value: bool
    hours: HoursFact = Field(default_factory=HoursFact)
    parking: Fact = Field(default_factory=Fact)   # value: bool
    crowd: Fact = Field(default_factory=Fact)     # value: "low" | "medium" | "high"
    tags: list[str] = Field(default_factory=list)  # 속성 태그(바다 전망, pet_ok, walking_heavy …)
    source_kind: Optional[Literal["video_analysis", "preloaded", "search"]] = None  # C-11 출처
    address: Optional[str] = None  # 주소(장소 파일의 provenance.address). 화면 검색·카드용, 판정에는 쓰지 않는다
    region: Optional[str] = None   # 지역 이름(장소 파일의 provenance.region, places216만)

    @model_validator(mode="before")
    @classmethod
    def _from_provenance(cls, data: Any) -> Any:
        """장소 파일은 주소·지역을 provenance 안에 둔다. 칸이 따로 없으면 거기서 가져온다(다른 provenance 값은 읽지 않는다)."""
        if isinstance(data, dict) and isinstance(data.get("provenance"), dict):
            prov = data["provenance"]
            extra = {k: prov[k] for k in ("address", "region") if k not in data and isinstance(prov.get(k), str) and prov[k].strip()}
            if extra:
                data = {**data, **extra}
        return data


class WeatherSlot(BaseModel):
    area: GeoPoint
    start: AwareDatetime
    end: AwareDatetime
    precip_prob: Optional[int] = None   # 0~100. None이면 확인 불가
    source: FactSource = "api"
    fetched_at: Optional[AwareDatetime] = None


# ---- 판정 입력 -----------------------------------------------------------------
class CheckTarget(BaseModel):
    """조건을 검사할 대상 한 건. 장소 후보 또는 코스(일정) 전체."""
    kind: Literal["place", "itinerary"] = "place"
    place: Optional[PlaceInfo] = None
    arrive_max: Optional[AwareDatetime] = None   # 가장 늦은 도착 예상
    depart_max: Optional[AwareDatetime] = None   # 최대 체류 뒤 출발 예상
    return_eta_max: Optional[AwareDatetime] = None
    dest_eta_max: Optional[AwareDatetime] = None   # 목적지 도착 예상(최대 체류 기준). arrive_by 판정용
    one_way_m: Optional[int] = None
    round_trip_m: Optional[int] = None
    total_m: Optional[int] = None


class EngineSnapshot(BaseModel):
    """한 번의 판정에 쓰는 고정 입력. 같은 스냅샷이면 같은 결과."""
    trip_id: str
    conditions_version: int
    now: AwareDatetime
    basis_clock: ClockKind = "sim"
    conditions: list[TripCondition] = Field(default_factory=list)
    weather: list[WeatherSlot] = Field(default_factory=list)
    destination_place_id: Optional[str] = None   # 확정된 목적지. 코스에 이 장소가 있으면 그 도착 시각으로 arrive_by를 판정


# ---- 취향·추천 (D-4) -----------------------------------------------------------
class TasteProfile(BaseModel):
    category_weights: dict[str, float] = Field(default_factory=dict)   # 0~1
    tag_weights: dict[str, float] = Field(default_factory=dict)
    avoid_tags: list[str] = Field(default_factory=list)
    max_drive_min: Optional[int] = None


class TasteScore(BaseModel):
    score: float
    reasons: list[str] = Field(default_factory=list)


class CandidateInput(BaseModel):
    """M7 검색·찜에서 온 장소와 엔진이 계산한 이동 값."""
    place: PlaceInfo
    origin: CandidateOrigin
    similar_to: Optional[str] = None
    drive_s: Optional[int] = None            # 현재 위치에서 장소까지. 조회 실패면 None
    detour_s: Optional[int] = None           # 경로 주변 후보: 다음 방문지까지 늘어나는 주행(초)
    same_attrs: list[str] = Field(default_factory=list)   # 유사 대안: 원래 장소와 같은 속성
    diff_attrs: list[str] = Field(default_factory=list)   # 유사 대안: 다른 속성
    target: Optional[CheckTarget] = None     # 조건 검사용 시각·거리. 없으면 장소 정보만 검사


class Candidate(BaseModel):
    id: str
    list_version: int
    place_id: str
    rank: int
    origin: CandidateOrigin
    similar_to: Optional[str] = None
    checks: list[ConditionCheck] = Field(default_factory=list)
    taste: TasteScore
    drive_s: Optional[int] = None
    detour_s: Optional[int] = None
    same_attrs: list[str] = Field(default_factory=list)
    diff_attrs: list[str] = Field(default_factory=list)
    theme: Optional[str] = None              # 둘러보기 묶음 제목(policy.THEMES의 title). 묶음 없는 목록은 None


# ---- 일정 ----------------------------------------------------------------------
class Dwell(BaseModel):
    min: int
    max: int
    source: Literal["user", "estimate"] = "estimate"


class ItineraryStop(BaseModel):
    place_id: str
    arrive: AwareDatetime
    depart: AwareDatetime
    visited: bool = False
    dwell: Dwell
    required: bool = False         # "꼭 가야 해". 재계획이 빼거나 바꾸지 않는다


class Itinerary(BaseModel):
    id: str
    version: int
    status: Literal["draft", "confirmed", "superseded"] = "draft"
    stops: list[ItineraryStop] = Field(default_factory=list)
    return_eta: Optional[AwareDatetime] = None
    checks: list[ConditionCheck] = Field(default_factory=list)
    route_ref: Optional[str] = None


# ---- 시뮬레이션 런타임 ---------------------------------------------------------
class VehicleState(BaseModel):
    lat: float
    lng: float
    heading: float          # 진행 방위각(도, 북=0)
    progress: float         # 경로 진행률 0~1
    progress_m: float
    moving: bool            # 주행 화면 정보 위계 전환에만 쓴다. 승인 판단에는 쓰지 않는다
    speed_kmh: float
    t_sim: AwareDatetime


class SimTime(BaseModel):
    sim: datetime
    real: datetime
    basis_clock: ClockKind = "sim"


class SuggestDecision(BaseModel):
    suggest: bool
    reason: str


class SuggestState(BaseModel):
    """선제 제안 판단 입력(FR-15). M6가 보관한 대화·제안 상태의 사본."""
    now: AwareDatetime
    event_id: str                  # 제안 계기(같은 계기는 1회만)
    place_id: str
    recommendations_stopped: bool = False   # "추천 그만" 이후 재요청 전
    pending_approval: bool = False          # 열린 변경안이 있음
    last_suggested_at: Optional[AwareDatetime] = None
    seen_event_ids: list[str] = Field(default_factory=list)
    declined_place_ids: list[str] = Field(default_factory=list)
    has_violation: bool = False             # 제안할 장소가 조건을 위반함
    seconds_to_branch: Optional[int] = None    # 경로를 바꿔야 하는 지점까지 남은 시간. 모르면 None


class PlanStopInput(BaseModel):
    place: PlaceInfo
    dwell: Optional[Dwell] = None     # 없으면 정책 기본값(D-4)
    required: bool = False


class PlanLegInput(BaseModel):
    seconds: Optional[int] = None
    meters: Optional[int] = None
    error: Optional[str] = None


class PlanRequest(BaseModel):
    """순서가 정해진 코스. legs는 방문 수 + 1개(출발 → … → 귀가)이며 M7 route_matrix에서 온다."""
    itinerary_id: str
    version: int
    depart_at: AwareDatetime
    stops: list[PlanStopInput]
    legs: list[PlanLegInput]


class EngineError(Exception):
    """M6 공통 오류 코드로 옮길 실패. code는 대문자 스네이크."""
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}:{detail}" if detail else code)
        self.code, self.detail = code, detail


# ---- 코스 선택·재계획 (M5) ----------------------------------------------------
class TripPosition(BaseModel):
    """계획을 다시 세울 출발 상태. 방문지에 머무는 중이면 그 장소와 예정 출발 시각이다."""
    point: GeoPoint
    depart_at: AwareDatetime
    at_place_id: Optional[str] = None
    head_delay_s: int = 0          # 여기서 출발하는 첫 구간에 한 번 더하는 지연(주입·관측)


class CoursePlan(BaseModel):
    itinerary: Itinerary
    considered: int                # 계산한 방문 순서 수
    unverified_orders: int = 0     # 구간 조회 실패로 판정하지 못한 순서 수


class PlanDiff(BaseModel):
    removed_place_ids: list[str] = Field(default_factory=list)
    added_place_ids: list[str] = Field(default_factory=list)
    kept_place_ids: list[str] = Field(default_factory=list)
    order_changed: bool = False
    dwell_changed_place_ids: list[str] = Field(default_factory=list)
    return_eta_before: Optional[AwareDatetime] = None
    return_eta_after: Optional[AwareDatetime] = None
    return_delta_min: Optional[int] = None     # 양수는 더 늦어짐


class ProposalDraft(BaseModel):
    """변경안 초안. ID·상태·승인은 M6가 가진다. 위반은 숨기지 않고 violations에 남긴다."""
    base_version: int
    trigger: Literal["user", "rain", "delay", "hours", "rest", "revert"]
    option: Literal["reorder", "trim", "replace", "drop", "insert", "revert"]
    reason_code: str
    itinerary: Itinerary
    diff: PlanDiff
    violations: list[ConditionCheck] = Field(default_factory=list)
    unverified_orders: int = 0


class Geometry(BaseModel):
    points: list[GeoPoint]
    source: Literal["straight_line", "provider"] = "straight_line"   # straight_line은 도로 경로가 아니다


class ConditionMetrics(BaseModel):
    """C-5 두 기준. margin_short는 충족으로 집계하고 건수만 따로 센다."""
    total: int = 0
    met: int = 0
    violated: int = 0
    unknown: int = 0
    not_applicable: int = 0
    margin_short: int = 0
    rate_all: Optional[float] = None         # met / (met + violated + unknown): 확인 불가를 분모에 포함
    rate_decidable: Optional[float] = None   # met / (met + violated): 판정 가능한 조건 기준
    unknown_rate: Optional[float] = None
    by_key: dict[str, "ConditionMetrics"] = Field(default_factory=dict)
