"""M4 조건 판정기. 조건 원장 한 항목마다 4상태(met/violated/unknown/not_applicable)와 사유 코드를 낸다.

- 데이터가 없으면 unknown이다. 충족으로 바꾸지 않는다.
- 사용자가 '제한 없음'이라고 말한 조건은 not_applicable, 값이 비어 있는 조건(확인되지 않은 제한)은 unknown.
- return_by는 집 도착 기준 여유(기본 10분, C-2)를 쓴다. 여유 안쪽이면 충족 + margin_short 표시.
- arrive_by는 목적지 도착 기준 여유(기본 10분)를 쓴다. 목적지나 도착 예상이 없으면 unknown이다.
- 판정 기준 시각은 스냅샷 now, 시계 종류는 스냅샷 basis_clock이다(R-10).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from math import asin, cos, floor, radians, sin, sqrt
from typing import Callable

from .policy import DEFAULT_POLICY, TravelPolicy
from .schemas import CheckTarget, ConditionCheck, EngineSnapshot, GeoPoint, TripCondition

ENGINE = "engine"


def haversine_m(a: GeoPoint, b: GeoPoint) -> float:
    dlat, dlng = radians(b.lat - a.lat), radians(b.lng - a.lng)
    h = sin(dlat / 2) ** 2 + cos(radians(a.lat)) * cos(radians(b.lat)) * sin(dlng / 2) ** 2
    return 2 * 6371000 * asin(sqrt(h))


def check(target: CheckTarget, snapshot: EngineSnapshot, policy: TravelPolicy = DEFAULT_POLICY) -> list[ConditionCheck]:
    """조건 원장의 모든 항목을 대상에 대해 판정한다. 결과는 키 순서로 정렬한다."""
    conditions = sorted(snapshot.conditions, key=lambda c: (c.key, c.version))
    return [_check_one(c, target, snapshot, policy) for c in conditions]


def _check_one(cond: TripCondition, target: CheckTarget, snap: EngineSnapshot, policy: TravelPolicy) -> ConditionCheck:
    def make(state, reason, *, source=ENGINE, evidence=None, fetched_at=None, flags=(), slack=None):
        return ConditionCheck(
            key=cond.key, state=state, reason_code=reason, evidence=evidence, data_source=source,
            fetched_at=fetched_at, basis_time=snap.now, basis_clock=snap.basis_clock,
            flags=list(flags), slack_min=slack, place_id=target.place.place_id if target.place else None)

    if cond.stated_unlimited:
        return make("not_applicable", "stated_unlimited", source="utterance")
    if cond.key == "origin":
        return make("not_applicable", "reference_point", source=cond.source)
    if cond.value is None:
        return make("unknown", "condition_unconfirmed", source=cond.source)
    checker = CHECKERS.get(cond.key)
    if checker is None:
        return make("unknown", "unsupported_condition", source=cond.source)
    return checker(cond, target, snap, policy, make)


# ---- 시각·거리 -----------------------------------------------------------------
def _as_time(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            t = datetime.fromisoformat(value)
        except ValueError:
            return None
        return t if t.tzinfo else None
    return None


def _return_by(cond, target, snap, policy, make):
    return_by = _as_time(cond.value)
    if return_by is None:
        return make("unknown", "invalid_condition_value", source=cond.source)
    eta = target.return_eta_max
    if eta is None:
        return make("unknown", "eta_unknown")
    margin = policy.return_margin_min if cond.margin_min is None else cond.margin_min
    slack = floor((return_by - eta).total_seconds() / 60)
    evidence = f"예상 귀가 {eta:%H:%M}, 귀가 조건 {return_by:%H:%M}, 여유 {margin}분"
    if eta > return_by:
        return make("violated", "return_late", evidence=evidence, slack=slack)
    if eta > return_by - timedelta(minutes=margin):
        return make("met", "return_margin_short", evidence=evidence, flags=["margin_short"], slack=slack)
    return make("met", "return_ok", evidence=evidence, slack=slack)


def _arrive_by(cond, target, snap, policy, make):
    arrive_by = _as_time(cond.value)
    if arrive_by is None:
        return make("unknown", "invalid_condition_value", source=cond.source)
    eta = target.dest_eta_max
    if eta is None:
        return make("unknown", "destination_eta_unknown")
    margin = policy.arrive_margin_min if cond.margin_min is None else cond.margin_min
    slack = floor((arrive_by - eta).total_seconds() / 60)
    evidence = f"목적지 도착 예상 {eta:%H:%M}, 도착 조건 {arrive_by:%H:%M}, 여유 {margin}분"
    if eta > arrive_by:
        return make("violated", "arrive_late", evidence=evidence, slack=slack)
    if eta > arrive_by - timedelta(minutes=margin):
        return make("met", "arrive_margin_short", evidence=evidence, flags=["margin_short"], slack=slack)
    return make("met", "arrive_ok", evidence=evidence, slack=slack)


def _max_distance(cond, target, snap, policy, make):
    value = cond.value if isinstance(cond.value, dict) else {}
    limit = value.get("m") if isinstance(value.get("m"), (int, float)) else (
        value["km"] * 1000 if isinstance(value.get("km"), (int, float)) else None)
    basis = value.get("basis")
    if limit is None:
        return make("unknown", "invalid_condition_value", source=cond.source)
    if basis not in ("one_way", "round_trip", "total"):
        return make("unknown", "distance_basis_unconfirmed", source=cond.source)  # R-22: M2가 되묻는다
    measured = {"one_way": target.one_way_m, "round_trip": target.round_trip_m, "total": target.total_m}[basis]
    if measured is None:
        return make("unknown", "distance_unknown")
    evidence = f"{basis} {measured / 1000:.1f}km / 제한 {limit / 1000:.1f}km"
    return make("violated" if measured > limit else "met",
                "distance_over" if measured > limit else "distance_ok", evidence=evidence)


# ---- 장소 사실 -----------------------------------------------------------------
def _hours(cond, target, snap, policy, make):
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    fact = place.hours
    kw = dict(source=fact.source, fetched_at=fact.fetched_at)
    if fact.value is None:
        return make("unknown", "hours_unknown", **kw)
    if target.arrive_max is None or target.depart_max is None:
        return make("unknown", "visit_time_unknown", **kw)
    if not fact.value:
        return make("violated", "closed_today", **kw)
    arrive, depart = target.arrive_max, target.depart_max
    covering = [i for i in fact.value if i.open <= arrive < i.close]
    if not covering:
        return make("violated", "closed_at_arrival", evidence=f"도착 {arrive:%H:%M}", **kw)
    close = max(i.close for i in covering)
    if depart > close:
        return make("violated", "closes_before_departure", evidence=f"출발 {depart:%H:%M}, 마감 {close:%H:%M}", **kw)
    return make("met", "open_during_visit", evidence=f"{arrive:%H:%M}~{depart:%H:%M} 영업", **kw)


def _weather(cond, target, snap, policy, make):
    wanted = cond.value.get("avoid") if isinstance(cond.value, dict) else (
        "rain" if cond.value == "avoid_rain" else None)
    if wanted != "rain":
        return make("unknown", "unsupported_condition", source=cond.source)
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    if place.indoor.value is True:
        return make("met", "indoor", source=place.indoor.source, fetched_at=place.indoor.fetched_at)
    if place.indoor.value is None:
        return make("unknown", "indoor_unknown", source=place.indoor.source)
    if place.location is None or target.arrive_max is None or target.depart_max is None:
        return make("unknown", "visit_time_unknown")
    start, end = target.arrive_max, target.depart_max
    slots = [s for s in snap.weather
             if s.start < end and start < s.end and haversine_m(s.area, place.location) <= policy.weather_match_radius_m]
    if not slots:
        return make("unknown", "forecast_missing")
    first = min(slots, key=lambda s: (s.start, s.fetched_at or s.start))
    kw = dict(source=first.source, fetched_at=first.fetched_at)
    if any(s.precip_prob is None for s in slots):
        return make("unknown", "forecast_missing", **kw)
    # 출처는 말하는 수치를 준 예보의 것이다(같으면 주입한 것: 시연용 비를 실제 예보로 보이지 않게)
    peak = max(slots, key=lambda s: (s.precip_prob, s.source == "injected"))
    kw = dict(source=peak.source, fetched_at=peak.fetched_at)
    worst = peak.precip_prob
    evidence = f"방문 시간대 강수확률 최대 {worst}%"
    if worst >= policy.rain_precip_prob:
        return make("violated", "rain_expected", evidence=evidence, **kw)
    return make("met", "no_rain_expected", evidence=evidence, **kw)


def _parking(cond, target, snap, policy, make):
    if cond.value is not True:
        return make("not_applicable", "not_required", source=cond.source)
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    fact = place.parking
    kw = dict(source=fact.source, fetched_at=fact.fetched_at)
    if fact.value is None:
        return make("unknown", "parking_unknown", **kw)
    return make("met", "parking_available", **kw) if fact.value else make("violated", "no_parking", **kw)


def _crowd(cond, target, snap, policy, make):
    if cond.value != "avoid":
        return make("unknown", "unsupported_condition", source=cond.source)
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    fact = place.crowd
    kw = dict(source=fact.source, fetched_at=fact.fetched_at)
    if fact.value not in ("low", "medium", "high"):
        return make("unknown", "crowd_unknown", **kw)
    return make("violated", "crowded", **kw) if fact.value == "high" else make("met", "not_crowded", **kw)


def _place_type(cond, target, snap, policy, make):
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    if not isinstance(cond.value, (str, list)):
        return make("unknown", "invalid_condition_value", source=cond.source)
    wanted = [cond.value] if isinstance(cond.value, str) else cond.value
    if place.category is None and not place.tags:
        return make("unknown", "category_unknown", source="api")
    hit = place.category in wanted or any(tag in wanted for tag in place.tags)
    return make("met", "type_match", source="api") if hit else make("violated", "type_mismatch", source="api")


def _companions(cond, target, snap, policy, make):
    if cond.value == "solo":
        return make("not_applicable", "solo", source=cond.source)
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    if f"no_{cond.value}" in place.tags:
        return make("violated", "companion_not_allowed", source="api")
    if f"{cond.value}_ok" in place.tags:
        return make("met", "companion_ok", source="api")
    return make("unknown", "companion_fit_unknown", source="api")


def _walking(cond, target, snap, policy, make):
    if cond.value != "avoid":
        return make("unknown", "unsupported_condition", source=cond.source)
    place = target.place
    if place is None:
        return make("not_applicable", "not_place_level")
    if "walking_heavy" in place.tags:
        return make("violated", "walking_heavy", source="api")
    if "walking_light" in place.tags:
        return make("met", "walking_light", source="api")
    return make("unknown", "walking_unknown", source="api")


CHECKERS: dict[str, Callable] = {
    "return_by": _return_by, "arrive_by": _arrive_by, "max_distance": _max_distance, "hours": _hours, "weather": _weather,
    "parking": _parking, "crowd": _crowd, "place_type": _place_type, "companions": _companions,
    "walking": _walking,
}
