"""[목업] 개발 C의 M4 추천·조건 판정과 M5 일정·경로를 흉내 낸 stub입니다.

개발 B가 "목적지 양평" 관통 테스트(13-6 보완 5)를 혼자 끝까지 돌리려고, C의 개발이 끝났다고 가정하고 만든 것입니다.
시그니처는 개정안 4-5의 공개 인터페이스(recommend, check, plan)와 4-3 데이터 계약을 따랐습니다.
개발 C의 실제 구현이 나오면 그것으로 바꾸고, 이 파일은 지우지 않고 stub으로 남깁니다(통합 규칙 7).

지키는 원칙은 실제 엔진과 같습니다.
- 후보는 받은 장소(찜·검색 결과)에서만 고릅니다. 모자라면 모자란 대로 돌려줍니다.
- 숫자(시각·분)는 여기서만 만듭니다. 이동 시간은 providers.route_matrix 값만 쓰고, 없으면 '확인 불가'입니다.
- 받지 못한 데이터는 짐작하지 않고 unknown으로 판정합니다.
- 상태를 갖지 않습니다. 저장은 M6(개발 A)가 합니다.

목업이라 단순하게 만든 곳: 취향 점수는 카테고리 가중치 하나, 체류 시간은 카테고리별 고정값(D-4 출처 미정),
경로 주변 범위는 직선 근사입니다.
"""
import math
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..providers import Area, Location, PlaceHit, Point, RouteMatrix, TeamFact
from .schemas import ExtractedPlace

KST = timezone(timedelta(hours=9))
CheckState = Literal["met", "violated", "unknown", "not_applicable"]
# 13-5의 origin 값. 4-3의 origin(saved_exact/preference/similar_to)과 이름이 다르니 0일차 회의에서 하나로 맞춰야 합니다.
Origin = Literal["wishlist", "preloaded", "destination_search"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# [목업] 장소 종류별 체류 시간(분). D-4에서 출처(지도 서비스 정보 또는 팀 합의)를 정해 바꿉니다.
DWELL_MIN = {"베이커리": 30, "카페": 40, "음식점": 60, "관광명소": 60, "문화시설": 75}
DEFAULT_DWELL_MIN = 45


class ConditionCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    place_id: str | None = None  # [목업 추가] 코스 판정에서 어느 방문지의 판정인지. 4-3에는 없는 필드입니다.
    state: CheckState
    reason_code: str
    evidence: str | None = None
    data_source: str
    fetched_at: datetime | None = None
    basis_time: datetime
    basis_clock: Literal["sim", "real"] = "sim"
    flags: list[Literal["margin_short"]] = Field(default_factory=list)  # C-2: 충족이지만 여유 부족


class Taste(BaseModel):
    score: float
    reasons: list[str]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    list_version: int
    place_id: str
    name: str  # 화면 표시용. 저장은 place_id만 합니다.
    category: str
    rank: int
    origin: Origin
    checks: list[ConditionCheck] = Field(default_factory=list)
    taste: Taste  # 취향과 조건은 분리합니다


class Dwell(BaseModel):
    min: int
    max: int
    source: Literal["user", "estimate"]


class Stop(BaseModel):
    place_id: str
    arrive: datetime
    depart: datetime
    dwell: Dwell


class Itinerary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    version: int = 1
    status: Literal["draft", "confirmed", "superseded"] = "draft"
    stops: list[Stop]
    return_eta: datetime | None  # 이동 시간을 못 받으면 None, 귀가 판정은 unknown
    checks: list[ConditionCheck]


# ---- M5: 검색 범위(C-12) ----

def destination_area(destination: Location, radius_m: int = 10000) -> Area:
    """목적지 반경. 기본 10km는 개정안 13-5의 예시값이며 S 실험 뒤 정합니다."""
    return Area(lat=destination.lat, lng=destination.lng, radius_m=radius_m, label="")


def corridor(origin: Point, destination: Point, step_km: float = 10, radius_m: int = 3000) -> list[Area]:
    """[목업] 출발지→목적지 직선을 step_km마다 끊은 검색 범위. 실제 구현은 경로 좌표를 따라가야 합니다."""
    km = haversine_km(origin, destination)
    count = max(1, math.ceil(km / step_km))
    return [Area(lat=origin.lat + (destination.lat - origin.lat) * i / count,
                 lng=origin.lng + (destination.lng - origin.lng) * i / count, radius_m=radius_m)
            for i in range(1, count)]


def haversine_km(a: Point, b: Point) -> float:
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat, dlng = lat2 - lat1, math.radians(b.lng - a.lng)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


# ---- M4: 추천·조건 판정 ----

def taste(category: str, prefs: dict[str, float]) -> Taste:
    weight = prefs.get(category, 0.0)
    return Taste(score=round(weight, 2), reasons=[f"{category} 선호"] if weight > 0 else [])


def recommend(wishlist: list[ExtractedPlace], nearby: list[PlaceHit], prefs: dict[str, float],
              checks: dict[str, list[ConditionCheck]] | None = None, limit: int = 5, list_version: int = 1) -> list[Candidate]:
    """후보 최대 5개. 순서: 필수 조건 위반 없는 찜 → 목적지 주변 검색, 각 묶음 안에서는 취향 점수 순(7장 후보 정렬).
    확정되지 않은 찜(미확정·거절)은 넣지 않습니다. 위반이 있는 후보는 숨기지 않고 맨 뒤로 보냅니다."""
    checks = checks or {}
    pool: list[tuple[int, str, str, str, Origin]] = []
    seen: set[str] = set()
    for place in wishlist:
        if place.status in ("confirmed", "user_confirmed") and place.place_id and place.place_id not in seen:
            seen.add(place.place_id)
            pool.append((0, place.place_id, place.name, place.category, "preloaded" if place.source == "preloaded" else "wishlist"))
    for hit in nearby:
        if hit.place_id not in seen:
            seen.add(hit.place_id)
            pool.append((1, hit.place_id, hit.name, hit.category, "destination_search"))

    def order(item):
        group, place_id, _, category, _ = item
        violated = any(check.state == "violated" for check in checks.get(place_id, []))
        return (violated, group, -taste(category, prefs).score)

    ranked = sorted(pool, key=order)[:limit]
    return [Candidate(id=uuid4().hex, list_version=list_version, place_id=place_id, name=name, category=category,
                      rank=index + 1, origin=origin, checks=checks.get(place_id, []), taste=taste(category, prefs))
            for index, (_, place_id, name, category, origin) in enumerate(ranked)]


def _span(day: datetime, text: str) -> tuple[datetime, datetime]:
    opens, closes = (time.fromisoformat(part) if part != "24:00" else time(0) for part in text.split("-"))
    start, end = datetime.combine(day.date(), opens, day.tzinfo), datetime.combine(day.date(), closes, day.tzinfo)
    return start, end if end > start else end + timedelta(days=1)


def check_hours(fact: TeamFact | None, arrive: datetime, depart: datetime) -> ConditionCheck:
    base = {"key": "hours", "basis_time": arrive, "data_source": "team_survey" if fact else "none",
            "fetched_at": datetime.combine(fact.verified_on, time(0), KST) if fact else None}
    day = WEEKDAYS[arrive.weekday()]
    if not fact or day not in fact.hours:
        return ConditionCheck(state="unknown", reason_code="no_hours_data", **base)
    if fact.hours[day] is None:
        return ConditionCheck(state="violated", reason_code="closed_day", evidence=f"{day} 휴무", **base)
    opens, closes = _span(arrive, fact.hours[day])
    met = opens <= arrive and depart <= closes
    return ConditionCheck(state="met" if met else "violated", reason_code="open" if met else "outside_hours",
                          evidence=fact.hours[day], **base)


def check_parking(fact: TeamFact | None, required: bool, basis: datetime) -> ConditionCheck:
    base = {"key": "parking", "basis_time": basis, "data_source": "team_survey" if fact else "none",
            "fetched_at": datetime.combine(fact.verified_on, time(0), KST) if fact else None}
    if not required:
        return ConditionCheck(state="not_applicable", reason_code="not_required", **base)
    if not fact or fact.parking == "unknown":
        return ConditionCheck(state="unknown", reason_code="no_parking_data", **base)
    if fact.parking == "none":
        return ConditionCheck(state="violated", reason_code="no_parking", **base)
    return ConditionCheck(state="met", reason_code=f"parking_{fact.parking}", evidence=fact.note or None, **base)


def check_return(return_eta: datetime | None, return_by: datetime | None, margin_min: int = 10) -> ConditionCheck:
    """귀가 조건과 여유(C-2). 여유 안쪽이면 충족이되 margin_short 표시만 붙입니다."""
    base = {"key": "return_by", "basis_time": return_eta or return_by or datetime.now(KST), "data_source": "engine"}
    if return_by is None:
        return ConditionCheck(state="unknown", reason_code="return_by_not_set", **base)
    if return_eta is None:
        return ConditionCheck(state="unknown", reason_code="no_route_time", **base)
    if return_eta > return_by:
        return ConditionCheck(state="violated", reason_code="late", evidence=f"{int((return_eta - return_by).total_seconds() // 60)}분 늦음", **base)
    spare = int((return_by - return_eta).total_seconds() // 60)
    flags = ["margin_short"] if spare < margin_min else []
    return ConditionCheck(state="met", reason_code="on_time", evidence=f"{spare}분 여유", flags=flags, **base)


# ---- M5: 코스 ----

def plan(origin: Point, stops: list[tuple[str, str]], matrix: RouteMatrix, depart_at: datetime,
         facts: dict[str, TeamFact | None], return_by: datetime | None = None, margin_min: int = 10,
         need_parking: bool = True) -> Itinerary:
    """stops는 (place_id, category) 순서대로, matrix.points는 [출발지, 방문지...]입니다. 귀가는 출발지로 돌아오는 것으로 봅니다.
    planned_departure(depart_at) 하나에서 모든 시각을 계산합니다(길목 ETA 규칙)."""
    if len(matrix.points) != len(stops) + 1 or (matrix.points[0].lat, matrix.points[0].lng) != (origin.lat, origin.lng):
        raise ValueError("matrix.points는 [출발지, 방문지...] 순서여야 합니다.")
    now, here, legs, checks = depart_at, 0, [], []
    for index, (place_id, category) in enumerate(stops, start=1):
        seconds = matrix.durations_sec[here][index]
        if seconds is None:
            return Itinerary(id=uuid4().hex, stops=legs, return_eta=None,
                             checks=checks + [check_return(None, return_by, margin_min)])
        arrive = now + timedelta(seconds=seconds)
        minutes = DWELL_MIN.get(category, DEFAULT_DWELL_MIN)
        depart = arrive + timedelta(minutes=minutes)
        legs.append(Stop(place_id=place_id, arrive=arrive, depart=depart, dwell=Dwell(min=minutes, max=minutes + 15, source="estimate")))
        fact = facts.get(place_id)
        checks += [check.model_copy(update={"place_id": place_id})
                   for check in (check_hours(fact, arrive, depart), check_parking(fact, need_parking, arrive))]
        now, here = depart, index
    back = matrix.durations_sec[here][0]
    return_eta = None if back is None else now + timedelta(seconds=back)
    return Itinerary(id=uuid4().hex, stops=legs, return_eta=return_eta, checks=checks + [check_return(return_eta, return_by, margin_min)])
