"""귀가 시각을 넘긴 추천 코스의 대안. 화면에서 실도로를 받은 뒤 같은 순서로 다시 검증한다."""
from itertools import combinations

from app.errors import ApiError
from planner import region_extra
from travel.engine.conditions import haversine_m
from travel.engine.schemas import Dwell


def calculate(call, ids, trim=False, fixed=False):
    stops = [region_extra.stop_input(place) for place in call.find(ids)]
    if trim:
        for stop in stops:
            default = call.engine.policy.dwell_for(stop.place.category)
            if not default or (stop.dwell and stop.dwell.source != "estimate"):
                continue
            duration = min(default.min, stop.dwell.max) if stop.dwell else default.min
            stop.dwell = Dwell(min=duration, max=duration, source="estimate")
    with call.errors():
        return call.engine.plan_best(stops, call.position, call.ctx.home, call.snapshot,
                                     "itinerary-draft", 1, fixed_order=fixed).itinerary


def eligible(plan):
    return (any(c.key == "return_by" and c.state == "met" for c in plan.checks)
            and not any(c.state == "violated" for c in plan.checks))


def alternatives(call, ids, pool):
    """pool은 M4에서 조건 위반을 걸러 낸 추천 순서다."""
    places = call.find(ids)
    protected = {call.snapshot.destination_place_id}
    removable = [p for p in places if p.place_id not in protected]
    rank = {key: i for i, key in enumerate(pool)}
    removable.sort(key=lambda p: rank.get(p.place_id, -1), reverse=True)
    original = calculate(call, ids, fixed=True)
    original_stay = sum(s.dwell.max for s in original.stops)
    candidates = []

    def add(kind, keys, removed=(), replacement=None):
        try:
            plan = calculate(call, keys, trim=kind == "trim")
        except ApiError:
            return
        saved = original_stay - sum(s.dwell.max for s in plan.stops)
        if kind == "trim" and saved <= 0:
            return
        candidates.append(dict(kind=kind, order=[s.place_id for s in plan.stops],
                               removed=list(removed), replacement=replacement,
                               saved=saved if kind == "trim" else 0,
                               estimated_ok=eligible(plan)))

    add("trim", ids)
    others = [p for p in call.find(pool) if p.place_id not in ids and p.location]
    for old in removable:
        similar = [p for p in others if p.category and p.category == old.category]
        anchors = [call.ctx.home] + [p.location for p in places if p != old and p.location]
        # 15km 안의 같은 업종을 우선하고, 실제 우회 시간은 도로 재계산에서 검증한다.
        def distance(place):
            return min(haversine_m(place.location, point) for point in anchors)
        for new in sorted(similar, key=distance)[:2]:
            if distance(new) <= 15000:
                add("replace", [new.place_id if i == old.place_id else i for i in ids],
                    [old.place_id], new.place_id)
    for count in range(1, len(ids)):
        for subset in combinations(removable, count):
            removed = [p.place_id for p in subset]
            add("drop" if count == 1 else "multi", [i for i in ids if i not in removed], removed)
    return candidates
