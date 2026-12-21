"""에이전트(M2)가 부르는 개발 C 도구. 엔진(TravelEngine)을 얇게 감싼다.

설계: docs/travel_모듈간_협의_에이전트구조.md 2장.
- 인자는 작게 받는다(trip_id, 장소 ID, 종류). 일정·위치·스냅샷은 M6(TripContext)에서 꺼낸다.
- 실패는 예외가 아니라 status로 돌려준다. 경로 조회 실패를 0분으로 바꾸지 않는다.
- 숫자(시각·분)는 여기서 다 만들어 넣는다. LLM은 받은 값을 문장에 끼우기만 한다.
- 승인은 하지 않는다. 초안을 M6에 맡기고 draft_id만 돌려준다(승인 도구는 A 몫).
- 특정 에이전트 프레임워크에 묶지 않는다. make_tools()가 주는 함수는 타입 힌트와 독스트링을 가진
  평범한 함수라, 함수를 도구로 등록하는 프레임워크(예: ADK)에 그대로 넘길 수 있다(실제 등록은 미검증).
"""
from __future__ import annotations

from datetime import datetime
from math import ceil
from typing import Callable, Literal, Protocol

from pydantic import BaseModel, Field

from .engine import TravelEngine
from .engine.schemas import (ConditionCheck, EngineError, EngineSnapshot, GeoPoint, Itinerary, PlaceInfo,
                             PlanStopInput, ProposalDraft, TasteProfile, TripPosition)
from .providers.interface import ProviderError

Status = Literal["ok", "no_result", "no_itinerary", "unknown_trip", "unknown_place", "invalid_argument",
                 "route_fail", "place_search_fail", "place_location_missing", "provider_error"]
Outcome = Literal["drafts", "no_impact", "retimed", "unresolved", "unverified"]


class TripContext(Protocol):
    """도구가 M6에서 읽고 맡기는 것. 실제 구현은 A의 M6, 지금은 travel.mvp.TripRuntime이 대역이다."""
    engine: TravelEngine
    places: dict[str, PlaceInfo]
    home: GeoPoint
    saved: list[PlaceInfo]
    prefs: TasteProfile
    destination: GeoPoint | None
    versions: list[Itinerary]           # 확정 일정 이력. 마지막이 현재

    def snapshot(self) -> EngineSnapshot: ...
    def position(self) -> TripPosition: ...
    def hold(self, itinerary: Itinerary, base_version: int) -> str: ...   # 초안 보관 → draft_id


# ---- 결과 형식 (A에게 JSON 스키마로 넘긴다) ------------------------------------
class Issue(BaseModel):
    """충족이 아닌 조건. 문구는 M2가 reason_code로 고른다."""
    key: str
    state: Literal["violated", "unknown", "met"]
    reason_code: str
    place_id: str | None = None
    slack_min: int | None = None
    margin_short: bool = False         # 충족이지만 귀가 여유가 모자람


class StopView(BaseModel):
    place_id: str
    name: str | None = None
    arrive: str                        # "HH:MM"
    depart: str
    visited: bool = False
    required: bool = False


class CourseView(BaseModel):
    stops: list[StopView]
    return_eta: str | None = None      # "HH:MM". 계산하지 못하면 None
    return_eta_at: datetime | None = None
    return_slack_min: int | None = None
    issues: list[Issue] = Field(default_factory=list)


class InsertOptionView(BaseModel):
    """삽입안에서 계산해 본 자리. 고른 자리와 비교한 귀가 차이(분)는 엔진 시각에서만 계산한다."""
    after: str                         # 이 자리 바로 앞(장소 이름, 맨 앞이면 "지금 위치")
    before: str                        # 이 자리 바로 뒤(장소 이름, 맨 뒤면 "집")
    return_eta: str | None = None
    vs_chosen_min: int | None = None   # 고른 자리보다 귀가가 몇 분 늦은지(음수면 빠름)
    violations: int = 0
    chosen: bool = False


class DraftView(BaseModel):
    draft_id: str
    base_version: int
    kind: str                          # course / reorder / trim / replace / drop / insert / revert
    reason_code: str
    course: CourseView
    removed: list[str] = Field(default_factory=list)   # 장소 이름(없으면 ID)
    added: list[str] = Field(default_factory=list)
    return_delta_min: int | None = None                 # 양수면 귀가가 늦어짐
    unverified_orders: int = 0
    insert_options: list[InsertOptionView] = Field(default_factory=list)   # 삽입안: 다른 자리였다면


class CandidateView(BaseModel):
    place_id: str
    name: str | None = None
    rank: int
    origin: str
    drive_min: int | None = None       # None이면 이동시간 확인 불가
    detour_min: int | None = None
    same_attrs: list[str] = Field(default_factory=list)
    diff_attrs: list[str] = Field(default_factory=list)
    taste_reasons: list[str] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)


class ToolResult(BaseModel):
    status: Status = "ok"
    detail: str = ""
    outcome: Outcome | None = None
    candidates: list[CandidateView] = Field(default_factory=list)
    drafts: list[DraftView] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)          # 현재 코스의 남는 위반(unresolved일 때)
    warnings: list[str] = Field(default_factory=list)
    list_version: int | None = None
    eta_update: Itinerary | None = Field(default=None, exclude=True)   # 이벤트 경로 전용. M6가 적용(LLM에 안 감)


def result_schema() -> dict:
    """도구 결과의 JSON 스키마. M2가 도구 설명을 쓸 때 쓴다. M6 전용 필드(eta_update)는 뺀다."""
    schema = ToolResult.model_json_schema()
    schema["properties"].pop("eta_update", None)
    schema.get("$defs", {}).pop("Itinerary", None)
    return schema


# ---- 변환 ---------------------------------------------------------------------
def _hm(t: datetime | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def _minutes(seconds: int | None) -> int | None:
    return None if seconds is None else ceil(seconds / 60)


def _issues(checks: list[ConditionCheck]) -> list[Issue]:
    return [Issue(key=c.key, state=c.state, reason_code=c.reason_code, place_id=c.place_id, slack_min=c.slack_min,
                  margin_short="margin_short" in c.flags)
            for c in checks if c.state in ("violated", "unknown") or "margin_short" in c.flags]


def _name(trip: TripContext, place_id: str) -> str | None:
    place = trip.places.get(place_id)
    return place.name if place else None


def _course(trip: TripContext, it: Itinerary) -> CourseView:
    slack = next((c.slack_min for c in it.checks if c.key == "return_by"), None)
    return CourseView(stops=[StopView(place_id=s.place_id, name=_name(trip, s.place_id), arrive=_hm(s.arrive),
                                      depart=_hm(s.depart), visited=s.visited, required=s.required) for s in it.stops],
                      return_eta=_hm(it.return_eta), return_eta_at=it.return_eta, return_slack_min=slack,
                      issues=_issues(it.checks))


def _insert_options(trip: TripContext, draft: ProposalDraft) -> list[InsertOptionView]:
    opts = draft.insert_options
    chosen = next((o for o in opts if o.chosen), None)
    if len(opts) < 2 or chosen is None:
        return []
    order = [s.place_id for s in draft.itinerary.stops if not s.visited and s.place_id not in draft.diff.added_place_ids]
    out = []
    for o in opts:
        prev = order[o.index - 1] if o.index > 0 else None
        delta = None
        if o.return_eta and chosen.return_eta:
            delta = round((o.return_eta - chosen.return_eta).total_seconds() / 60)
        out.append(InsertOptionView(after=(_name(trip, prev) or prev) if prev else "지금 위치",
                                    before=(_name(trip, o.before_place_id) or o.before_place_id) if o.before_place_id else "집",
                                    return_eta=_hm(o.return_eta), vs_chosen_min=delta, violations=o.violations, chosen=o.chosen))
    return out


def _hold(trip: TripContext, draft: ProposalDraft) -> DraftView:
    names = lambda ids: [_name(trip, p) or p for p in ids]
    return DraftView(draft_id=trip.hold(draft.itinerary, draft.base_version), base_version=draft.base_version,
                     kind=draft.option, reason_code=draft.reason_code, course=_course(trip, draft.itinerary),
                     removed=names(draft.diff.removed_place_ids), added=names(draft.diff.added_place_ids),
                     return_delta_min=draft.diff.return_delta_min, unverified_orders=draft.unverified_orders,
                     insert_options=_insert_options(trip, draft))


def _candidates(trip: TripContext, cands) -> list[CandidateView]:
    return [CandidateView(place_id=c.place_id, name=_name(trip, c.place_id), rank=c.rank, origin=c.origin,
                          drive_min=_minutes(c.drive_s), detour_min=_minutes(c.detour_s), same_attrs=c.same_attrs,
                          diff_attrs=c.diff_attrs, taste_reasons=c.taste.reasons, issues=_issues(c.checks))
            for c in cands]


def _current(trip: TripContext) -> Itinerary | None:
    return trip.versions[-1] if trip.versions else None


def _guard(fn: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
    """엔진·공급자 실패를 status로 바꾼다. 그 밖의 예외(코드 결함)는 숨기지 않고 올린다."""
    def wrapped(*args, **kwargs) -> ToolResult:
        try:
            return fn(*args, **kwargs)
        except EngineError as exc:
            code = exc.code.lower()
            status = code if code in Status.__args__ else "invalid_argument"
            return ToolResult(status=status, detail=exc.code)
        except ProviderError as exc:   # detail은 구현체 메시지일 수 있어 종류만 싣는다
            return ToolResult(status="provider_error", detail=exc.kind)
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped


# ---- 도구 본체 (trip을 받는 형태. 에이전트용은 make_tools가 trip_id로 감싼다) ------
@_guard
def recommend_places(trip: TripContext, limit: int = 5) -> ToolResult:
    snap, pos = trip.snapshot(), trip.position()
    cands, pool, warnings = trip.engine.recommend_for(snap, pos.point, trip.home, trip.saved, trip.prefs,
                                                      destination=trip.destination)
    for entry in pool:   # 검색으로 처음 본 장소도 이후 코스 요청에서 ID로 찾을 수 있게 M6에 남긴다
        trip.places.setdefault(entry.place.place_id, entry.place)
    views = _candidates(trip, cands[:max(limit, 0)])
    return ToolResult(status="ok" if views else "no_result", candidates=views, warnings=warnings,
                      list_version=cands[0].list_version if cands else None)


@_guard
def find_similar(trip: TripContext, place_id: str, keep_attrs: list[str], limit: int = 5) -> ToolResult:
    place = trip.places.get(place_id)
    if place is None:
        return ToolResult(status="unknown_place", detail=place_id)
    if not keep_attrs:
        return ToolResult(status="invalid_argument", detail="keep_attrs")
    current = _current(trip)
    exclude = [s.place_id for s in current.stops] if current else [place_id]
    cands, warnings = trip.engine.similar_for(place, keep_attrs, trip.snapshot(), trip.position().point, trip.home,
                                              trip.prefs, exclude_ids=exclude)
    views = _candidates(trip, cands[:max(limit, 0)])
    return ToolResult(status="ok" if views else "no_result", candidates=views, warnings=warnings,
                      list_version=cands[0].list_version if cands else None)


@_guard
def build_course(trip: TripContext, place_ids: list[str], keep_order: bool = False,
                 required_ids: list[str] | None = None) -> ToolResult:
    if not place_ids:
        return ToolResult(status="invalid_argument", detail="place_ids")
    missing = [p for p in place_ids if p not in trip.places]
    if missing:
        return ToolResult(status="unknown_place", detail=",".join(missing))
    required = set(required_ids or [])
    current = _current(trip)
    base = current.version if current else 0
    stops = [PlanStopInput(place=trip.places[p], required=p in required) for p in dict.fromkeys(place_ids)]
    plan = trip.engine.plan_best(stops, trip.position(), trip.home, trip.snapshot(),
                                 current.id if current else f"it-{trip.snapshot().trip_id}", base + 1,
                                 fixed_order=keep_order)
    draft = DraftView(draft_id=trip.hold(plan.itinerary, base), base_version=base, kind="course",
                      reason_code="course_requested", course=_course(trip, plan.itinerary),
                      unverified_orders=plan.unverified_orders)
    return ToolResult(outcome="drafts", drafts=[draft])


@_guard
def propose_change(trip: TripContext, kind: str, place_id: str | None = None, placement: str = "best") -> ToolResult:
    current = _current(trip)
    if current is None:
        return ToolResult(status="no_itinerary")
    snap, pos = trip.snapshot(), trip.position()
    if kind == "rest":
        drafts = trip.engine.replan("rest", current, trip.places, pos, trip.home, snap, list(trip.places.values()))
    elif kind == "add_place":
        place = trip.places.get(place_id or "")
        if place is None:
            return ToolResult(status="unknown_place", detail=place_id or "")
        try:
            found = trip.engine.propose_insert(place, current, trip.places, pos, trip.home, snap, placement=placement)
        except EngineError as exc:
            if exc.code != "INVALID_PLACEMENT":
                raise
            return ToolResult(status="invalid_argument", detail=f"placement={placement}")
        if found is None:   # 구간 조회 실패. 0분으로 계산하지 않는다
            return ToolResult(status="route_fail", outcome="unverified")
        drafts = [found]
    else:
        return ToolResult(status="invalid_argument", detail=f"kind={kind}")
    if not drafts:
        return ToolResult(status="no_result")
    return ToolResult(outcome="drafts", drafts=[_hold(trip, d) for d in drafts])


@_guard
def revert_course(trip: TripContext, to_version: int | None = None) -> ToolResult:
    current = _current(trip)
    if current is None:
        return ToolResult(status="no_itinerary")
    if to_version is None:
        previous = trip.versions[-2] if len(trip.versions) >= 2 else None
    else:
        previous = next((v for v in trip.versions[:-1] if v.version == to_version), None)
    if previous is None:
        return ToolResult(status="no_result", detail="no_previous_version")
    visited = [s.place_id for s in current.stops if s.visited]
    draft = trip.engine.revert(previous, current, visited, trip.places, trip.position(), trip.home, trip.snapshot())
    if draft is None:
        return ToolResult(status="route_fail", outcome="unverified")
    return ToolResult(outcome="drafts", drafts=[_hold(trip, draft)])


# ---- 이벤트 경로 (LLM 없이 M6가 직접 부른다) ------------------------------------
@_guard
def handle_event(trip: TripContext, trigger: Literal["rain", "delay", "hours"]) -> ToolResult:
    """상황 변화 하나를 판단한다. 결과 outcome:
    drafts(변경안) / retimed(계획 유지, 예상 시각만 바뀜: eta_update를 M6가 적용) / no_impact /
    unresolved(위반이 남는데 해결안 없음) / unverified(구간 조회 실패로 판단 못 함)."""
    current = _current(trip)
    if current is None:
        return ToolResult(status="no_itinerary")
    snap, pos = trip.snapshot(), trip.position()
    drafts = trip.engine.replan(trigger, current, trip.places, pos, trip.home, snap, list(trip.places.values()))
    if drafts:
        return ToolResult(outcome="drafts", drafts=[_hold(trip, d) for d in drafts])
    left = trip.engine.current_violations(current, trip.places, pos, trip.home, snap)
    if left is None:
        return ToolResult(status="route_fail", outcome="unverified")
    if left:
        return ToolResult(outcome="unresolved", issues=_issues(left))
    updated = trip.engine.retime(current, trip.places, pos, trip.home, snap)
    if updated is not None and updated.return_eta != current.return_eta:
        return ToolResult(outcome="retimed", eta_update=updated)
    return ToolResult(outcome="no_impact")


# ---- 에이전트 등록용 ----------------------------------------------------------
def make_tools(get_trip: Callable[[str], TripContext | None]) -> list[Callable[..., dict]]:
    """trip_id로 M6 상태를 찾아 도구를 부르는 함수 다섯 개. 반환값은 JSON으로 바로 보낼 수 있는 dict다."""

    def call(trip_id: str, fn, **kwargs) -> dict:
        trip = get_trip(trip_id)
        result = fn(trip, **kwargs) if trip is not None else ToolResult(status="unknown_trip")
        return result.model_dump(mode="json", exclude_none=True)

    def travel_recommend_places(trip_id: str, limit: int = 5) -> dict:
        """여행 조건(귀가 시각·날씨·영업시간 등)과 찜·취향으로 갈 만한 장소를 최대 limit곳 추천한다.
        candidates의 순서가 추천 순위다. 순위를 바꾸지 말고, issues가 있으면 그 조건을 함께 알린다."""
        return call(trip_id, recommend_places, limit=limit)

    def travel_find_similar(trip_id: str, place_id: str, keep_attrs: list[str], limit: int = 5) -> dict:
        """place_id 장소와 keep_attrs(예: ["실내", "전시"]) 속성이 같은 근처 장소를 찾는다.
        same_attrs는 같은 점, diff_attrs는 다른 점이다."""
        return call(trip_id, find_similar, place_id=place_id, keep_attrs=keep_attrs, limit=limit)

    def travel_build_course(trip_id: str, place_ids: list[str], keep_order: bool = False,
                            required_ids: list[str] | None = None) -> dict:
        """place_ids 장소들로 방문 코스 초안을 만든다. keep_order=True면 말한 순서 그대로,
        아니면 조건을 가장 잘 지키는 순서를 고른다. required_ids는 '꼭 가야 하는' 장소다.
        결과는 승인 전 초안이다. 운전자가 승인해야 적용된다."""
        return call(trip_id, build_course, place_ids=place_ids, keep_order=keep_order, required_ids=required_ids)

    def travel_propose_change(trip_id: str, kind: str, place_id: str | None = None, placement: str = "best") -> dict:
        """현재 코스의 변경안을 만든다. kind="rest"는 쉬어 갈 곳 추가, kind="add_place"는 place_id 장소를 끼운다.
        placement는 add_place에서 끼울 자리다: "best"(가는 길에·근처에, 귀가가 가장 이른 자리) · "now"(지금 바로, 다음 방문 앞)
        · "last"(마지막에, 집 가기 전) · "before:<place_id>" · "after:<place_id>". 남은 방문지 순서는 바꾸지 않는다.
        변경안마다 귀가 시각 변화(return_delta_min)와 다른 자리였을 때의 비교(insert_options)가 있다. 승인 전 초안이다."""
        return call(trip_id, propose_change, kind=kind, place_id=place_id, placement=placement)

    def travel_revert_course(trip_id: str, to_version: int | None = None) -> dict:
        """'아까 코스로' 요청. 이전 코스(to_version이 없으면 바로 앞 버전)를 지금 위치·시각에서 다시 계산한
        초안을 만든다. 이미 들른 곳은 빠진다. 남는 조건 위반은 issues에 그대로 있다."""
        return call(trip_id, revert_course, to_version=to_version)

    return [travel_recommend_places, travel_find_similar, travel_build_course, travel_propose_change,
            travel_revert_course]
