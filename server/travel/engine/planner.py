"""M5 일정 계산(1주차 골격). 순서가 정해진 코스의 도착·출발·귀가 ETA와 조건 판정.

2주차에 길목 gilmok/m4/course.py의 순서 탐색·필수 보존·최소/최대 체류 범위를 이식한다.
지금은 보수적으로 최대 체류로 시각을 잡는다. 구간 조회 실패는 0초가 아니라 ROUTE_FAIL이다.
"""
from __future__ import annotations

from datetime import timedelta

from .conditions import check
from .policy import DEFAULT_POLICY, TravelPolicy
from .schemas import (CheckTarget, Dwell, EngineError, EngineSnapshot, Itinerary, ItineraryStop, PlanRequest)

ITINERARY_KEYS = {"return_by", "arrive_by", "max_distance"}   # 코스 전체로 판정하는 조건. 나머지는 방문지마다


def plan(request: PlanRequest, snapshot: EngineSnapshot, policy: TravelPolicy = DEFAULT_POLICY) -> Itinerary:
    if not request.stops:
        raise EngineError("NO_STOPS")
    if len(request.legs) != len(request.stops) + 1:
        raise EngineError("SEGMENT_TIME_MISSING", f"legs={len(request.legs)} stops={len(request.stops)}")
    for i, leg in enumerate(request.legs):
        if leg.error or leg.seconds is None:
            raise EngineError("ROUTE_FAIL", f"leg {i}: {leg.error or 'no_seconds'}")

    t, stops, checks = request.depart_at, [], []
    for stop, leg in zip(request.stops, request.legs):
        dwell = stop.dwell
        if dwell is None:
            default = policy.dwell_for(stop.place.category)
            if default is None:
                raise EngineError("DWELL_MISSING", stop.place.place_id)
            dwell = Dwell(min=default.min, max=default.max, source="estimate")
        if dwell.min < 0 or dwell.max < dwell.min:
            raise EngineError("DWELL_INVALID", stop.place.place_id)
        arrive = t + timedelta(seconds=leg.seconds)
        depart = arrive + timedelta(minutes=dwell.max)
        stops.append(ItineraryStop(place_id=stop.place.place_id, arrive=arrive, depart=depart, dwell=dwell,
                                   required=stop.required))
        place_checks = check(CheckTarget(place=stop.place, arrive_max=arrive, depart_max=depart), snapshot, policy)
        checks += [c for c in place_checks if c.key not in ITINERARY_KEYS and c.key != "origin"]
        t = depart
    return_eta = t + timedelta(seconds=request.legs[-1].seconds)
    meters = [leg.meters for leg in request.legs]
    total = sum(meters) if all(m is not None for m in meters) else None
    # 목적지가 코스 안에 있을 때만 도착 시각을 안다. 없으면 지어내지 않고 unknown으로 둔다.
    dest_eta = next((s.arrive for s in stops if s.place_id == snapshot.destination_place_id), None)
    whole = check(CheckTarget(kind="itinerary", return_eta_max=return_eta, dest_eta_max=dest_eta, total_m=total),
                  snapshot, policy)
    checks += [c for c in whole if c.key in ITINERARY_KEYS]
    return Itinerary(id=request.itinerary_id, version=request.version, status="draft", stops=stops,
                     return_eta=return_eta, checks=checks)
