"""M4·M5 공개 진입점. M7 공급자로 계산 입력을 준비해 순수 함수(check·recommend·plan)에 넘긴다.

상태를 갖지 않는다. 일정 버전·방문 여부·조건 원장·주입된 상황은 M6가 보관해 인자로 넘긴다.
구간 조회에 실패한 순서는 버리지 않고 '판정하지 못한 순서 수'로 센다.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from itertools import permutations
from math import ceil

from ..providers.interface import Area, ProviderError, Providers, RouteCell
from .conditions import check, haversine_m
from .planner import ITINERARY_KEYS, plan
from .policy import DEFAULT_POLICY, TravelPolicy
from .recommend import recommend, recommend_themed, similar
from .schemas import (Candidate, CandidateInput, CheckTarget, ConditionCheck, CoursePlan, Dwell, EngineError,
                      EngineSnapshot, Geometry, GeoPoint, Itinerary, PlaceInfo, PlanDiff, PlanLegInput,
                      PlanRequest, PlanStopInput, ProposalDraft, TasteProfile, TripPosition)


def violations(itinerary: Itinerary) -> list[ConditionCheck]:
    return [c for c in itinerary.checks if c.state == "violated"]


def _signature(itinerary: Itinerary) -> tuple:
    return tuple((s.place_id, s.dwell.min, s.dwell.max) for s in itinerary.stops if not s.visited)


class _RouteTable:
    """요청 한 번 안에서만 쓰는 구간표. 같은 구간을 다시 조회하지 않게 한다.

    요청이 끝나면 버린다. 교통은 시각에 따라 달라지므로 요청 사이에는 재사용하지 않는다.
    실패한 칸도 실패 그대로 담아 둔다(다시 불러 0으로 바뀌는 일이 없다).
    """

    def __init__(self, fetch):
        self._fetch, self._cells, self.calls = fetch, {}, 0

    def ensure(self, points: list[GeoPoint]) -> None:
        unique = list({(p.lat, p.lng): p for p in points}.values())
        keys = [(p.lat, p.lng) for p in unique]
        if all((a, b) in self._cells for a in keys for b in keys):
            return
        cells = self._fetch(unique)
        self.calls += 1
        for i, a in enumerate(keys):
            for j, b in enumerate(keys):
                self._cells[(a, b)] = cells[i][j]

    def matrix(self, points: list[GeoPoint]) -> list[list[RouteCell]]:
        self.ensure(points)
        keys = [(p.lat, p.lng) for p in points]
        return [[self._cells[(a, b)] for b in keys] for a in keys]


class TravelEngine:
    def __init__(self, providers: Providers, policy: TravelPolicy = DEFAULT_POLICY):
        self.providers, self.policy = providers, policy

    def _matrix(self, points: list[GeoPoint]) -> list[list[RouteCell]]:
        try:
            return self.providers.route_matrix(points).cells
        except ProviderError as exc:  # 전체 실패. 모든 칸을 실패로 두고 0으로 채우지 않는다
            return [[RouteCell(error=exc.kind) for _ in points] for _ in points]

    # ---- 추천 (FR-08, C-12) -------------------------------------------------
    def build_pool(self, snapshot: EngineSnapshot, origin: GeoPoint, home: GeoPoint, saved: list[PlaceInfo],
                   destination: GeoPoint | None = None, query: str = "",
                   area: str = "near_destination") -> tuple[list[CandidateInput], list[str]]:
        """찜 + 목적지 기준 검색 결과에 이동 값을 붙인다. 검색 실패는 경고로 남기고 찜만으로 계속한다.

        area: near_destination(목적지 주변), on_route(가는 길, 우회 한도 안), both(둘 다). 이름 없는 장소는 뺀다.
        목적지가 없으면 출발 위치(origin) 주변 policy.discover_radius_m 안을 찾는다(둘러보기, 출처 discover).
        """
        warnings, entries = [], {}
        for place in saved:
            entries[place.place_id] = (place, "preloaded" if place.source_kind == "preloaded" else "saved_exact")
        searches = []
        if destination is not None and area in ("near_destination", "both"):
            searches.append(("destination_search", Area(center=destination, radius_m=self.policy.destination_radius_m)))
        if destination is not None and area in ("on_route", "both"):
            searches.append(("route_corridor", Area(path=[origin, destination], buffer_m=self.policy.corridor_buffer_m)))
        if destination is None:
            searches.append(("discover", Area(center=origin, radius_m=self.policy.discover_radius_m)))
        for kind, where in searches:
            try:
                hits = self.providers.search_places(query, where)
            except ProviderError as exc:
                hits = []
                warnings.append(f"PLACE_SEARCH_FAIL:{exc.kind}")
            for hit in hits:
                entries.setdefault(hit.place.place_id, (hit.place, kind))
        named = [(p, kind) for p, kind in entries.values() if p.name and p.name.strip()]
        pool = self.inputs(snapshot, origin, home, named, dest=destination)
        corridor = [c for c in pool if c.origin == "route_corridor"]
        unknown = sum(c.detour_s is None for c in corridor)
        if unknown:   # 우회를 모르는 가는 길 후보는 내지 않는다(corridor_for와 같은 규칙)
            warnings.append(f"DETOUR_UNKNOWN:{unknown}")
        limit = self.policy.corridor_detour_min * 60
        return [c for c in pool if c.origin != "route_corridor" or (c.detour_s is not None and c.detour_s <= limit)], warnings

    def inputs(self, snapshot: EngineSnapshot, origin: GeoPoint, home: GeoPoint, entries: list[tuple[PlaceInfo, str]],
                via: GeoPoint | None = None, dest: GeoPoint | None = None) -> list[CandidateInput]:
        """장소마다 이동시간·거리와 조건 검사용 시각을 붙인다. via가 있으면 그 지점까지 늘어나는 주행도 계산한다.
        dest(목적지)는 via처럼 우회를 계산하고, 들렀다 갈 때의 목적지 도착 예상(arrive_by 판정용)도 붙인다."""
        onward = via or dest
        located = [(p, o) for p, o in entries if p.location is not None]
        cells = self._matrix([origin, *(p.location for p, _ in located), home, *([onward] if onward else [])])
        home_i = len(located) + 1
        base = cells[0][-1].seconds if onward else None
        pool = []
        for i, (place, kind) in enumerate(located, start=1):
            out, back = cells[0][i], cells[i][home_i]
            target = CheckTarget(place=place, one_way_m=out.meters)
            if out.seconds is not None:
                target.arrive_max = snapshot.now + timedelta(seconds=out.seconds)
                default = self.policy.dwell_for(place.category)
                if default:
                    target.depart_max = target.arrive_max + timedelta(minutes=default.max)
                    # 경유·가는 길 후보의 귀가 시각은 코스에 넣어 봐야 안다
                    if back.seconds is not None and via is None and kind != "route_corridor":
                        target.return_eta_max = target.depart_max + timedelta(seconds=back.seconds)
                    if dest is not None and cells[i][-1].seconds is not None:
                        target.dest_eta_max = target.depart_max + timedelta(seconds=cells[i][-1].seconds)
                if dest is not None and place.place_id == snapshot.destination_place_id:
                    target.dest_eta_max = target.arrive_max   # 이 후보가 목적지 자체다
            if out.meters is not None and back.meters is not None:
                target.round_trip_m = target.total_m = out.meters + back.meters
            detour = None
            if onward and None not in (base, out.seconds, cells[i][-1].seconds):
                detour = out.seconds + cells[i][-1].seconds - base
            pool.append(CandidateInput(place=place, origin=kind, drive_s=out.seconds, target=target, detour_s=detour))
        return pool

    def corridor_for(self, snapshot: EngineSnapshot, origin: GeoPoint, next_point: GeoPoint, home: GeoPoint,
                     prefs: TasteProfile, exclude_ids=(), list_version: int = 1) -> tuple[list[Candidate], list[str]]:
        """[C-12] 다음 방문지로 가는 길 주변에서 우회 한도 안에 드는 실제 검색 결과. 우회를 모르면 내지 않는다."""
        try:
            hits = self.providers.search_places("", Area(path=[origin, next_point], buffer_m=self.policy.corridor_buffer_m))
        except ProviderError as exc:
            return [], [f"PLACE_SEARCH_FAIL:{exc.kind}"]
        entries = [(h.place, "route_corridor") for h in hits if h.place.place_id not in set(exclude_ids)]
        pool = self.inputs(snapshot, origin, home, entries, via=next_point)
        limit = self.policy.corridor_detour_min * 60
        unknown = sum(c.detour_s is None for c in pool)
        pool = [c for c in pool if c.detour_s is not None and c.detour_s <= limit]
        cands = recommend(snapshot, pool, prefs, list_version, self.policy)
        for c in cands:   # 귀가 시각은 코스에 넣어 보기 전이라 판정하지 않는다
            c.checks = [k for k in c.checks if k.key != "return_by"]
        return cands, ([f"DETOUR_UNKNOWN:{unknown}"] if unknown else [])

    def similar_for(self, place: PlaceInfo, keep_attrs: list[str], snapshot: EngineSnapshot, origin: GeoPoint,
                    home: GeoPoint, prefs: TasteProfile, exclude_ids=(), list_version: int = 1) -> tuple[list[Candidate], list[str]]:
        """[FR-09] 유지할 속성으로 원래 장소 주변을 실제 검색해 비슷한 곳을 낸다. 없으면 빈 목록."""
        if place.location is None or not keep_attrs:
            return [], []
        try:
            hits = self.providers.search_places(keep_attrs[0], Area(center=place.location, radius_m=self.policy.destination_radius_m))
        except ProviderError as exc:
            return [], [f"PLACE_SEARCH_FAIL:{exc.kind}"]
        entries = [(h.place, "similar_to") for h in hits if h.place.place_id not in set(exclude_ids)]
        pool = similar(place, keep_attrs, self.inputs(snapshot, origin, home, entries))
        return recommend(snapshot, pool, prefs, list_version, self.policy), []

    def recommend_for(self, snapshot, origin, home, saved, prefs: TasteProfile, destination=None,
                      list_version: int = 1, area: str = "near_destination",
                      mood: str | Iterable[str] | None = None) -> tuple[list[Candidate], list[CandidateInput], list[str]]:
        """목적지가 있으면 묶음 없는 목록(최대 policy.max_candidates), 없으면 둘러보기 묶음 목록(recommend_themed)."""
        pool, warnings = self.build_pool(snapshot, origin, home, saved, destination, area=area)
        if not pool and warnings:
            raise EngineError("PLACE_SEARCH_FAIL", warnings[0])   # 후보를 지어내지 않는다
        if destination is not None:
            return recommend(snapshot, pool, prefs, list_version, self.policy), pool, warnings
        return recommend_themed(snapshot, pool, prefs, list_version, self.policy, mood=mood), pool, warnings

    # ---- 코스 (FR-11) --------------------------------------------------------
    def plan_best(self, stops: list[PlanStopInput], position: TripPosition, home: GeoPoint, snapshot: EngineSnapshot,
                  itinerary_id: str, version: int, fixed_order: bool = False, table: _RouteTable | None = None) -> CoursePlan:
        """방문 순서별로 계산해 조건 위반이 가장 적고 귀가가 가장 이른 코스를 고른다. 경로 조회는 한 번이다."""
        table = table or _RouteTable(self._matrix)
        if not stops:
            return CoursePlan(itinerary=self._go_home(position, home, snapshot, itinerary_id, version, table), considered=1)
        if any(s.place.location is None for s in stops):
            raise EngineError("PLACE_LOCATION_MISSING")
        cells = table.matrix([position.point, *(s.place.location for s in stops), home])
        n = len(stops)
        orders = [tuple(range(n))] if fixed_order or n > self.policy.max_course_stops else list(permutations(range(n)))
        best, unverified = None, 0
        for order in orders:
            chain = [0, *(i + 1 for i in order), n + 1]
            legs = [PlanLegInput(seconds=c.seconds, meters=c.meters, error=c.error)
                    for c in (cells[a][b] for a, b in zip(chain, chain[1:]))]
            if legs[0].seconds is not None:
                legs[0].seconds += position.head_delay_s
            request = PlanRequest(itinerary_id=itinerary_id, version=version, depart_at=position.depart_at,
                                  stops=[stops[i] for i in order], legs=legs)
            try:
                itinerary = plan(request, snapshot, self.policy)
            except EngineError as exc:
                if exc.code != "ROUTE_FAIL":
                    raise
                unverified += 1
                continue
            key = (len(violations(itinerary)), sum("margin_short" in c.flags for c in itinerary.checks),
                   itinerary.return_eta, [s.place_id for s in itinerary.stops])
            if best is None or key < best[0]:
                best = (key, itinerary)
        if best is None:
            raise EngineError("ROUTE_FAIL", f"{unverified}개 순서 모두 구간 조회 실패")
        return CoursePlan(itinerary=best[1], considered=len(orders), unverified_orders=unverified)

    def _go_home(self, position, home, snapshot, itinerary_id, version, table: _RouteTable) -> Itinerary:
        cell = table.matrix([position.point, home])[0][1]
        if cell.seconds is None:
            raise EngineError("ROUTE_FAIL", cell.error or "no_seconds")
        eta = position.depart_at + timedelta(seconds=cell.seconds + position.head_delay_s)
        checks = check(CheckTarget(kind="itinerary", return_eta_max=eta, total_m=cell.meters), snapshot, self.policy)
        return Itinerary(id=itinerary_id, version=version, return_eta=eta,
                         checks=[c for c in checks if c.key in ITINERARY_KEYS])

    def route(self, itinerary: Itinerary, places: dict[str, PlaceInfo], origin: GeoPoint, home: GeoPoint) -> Geometry:
        """지도용 좌표. 지금은 방문지를 잇는 직선이며 도로 경로가 아니다(S5 뒤 공급자 경로로 교체)."""
        return Geometry(points=[origin, *(places[s.place_id].location for s in itinerary.stops), home])

    def closest(self, places: Iterable[PlaceInfo], anchors: list[GeoPoint]) -> list[PlaceInfo]:
        """anchors 중 하나에서 policy.suggest_radius_m 안에 있는 곳을 가까운 순으로. 좌표가 없으면 뺀다(거리를 지어내지 않는다)."""
        near = [(min(haversine_m(a, p.location) for a in anchors), i, p) for i, p in enumerate(places) if p.location]
        return [p for d, _, p in sorted(near, key=lambda x: x[:2]) if d <= self.policy.suggest_radius_m]

    # ---- 재계획 (FR-16, 17) --------------------------------------------------
    def replan(self, trigger: str, itinerary: Itinerary, places: dict[str, PlaceInfo], position: TripPosition,
               home: GeoPoint, snapshot: EngineSnapshot, pool: list[PlaceInfo] = ()) -> list[ProposalDraft]:
        """상황(비·지연·영업시간)이나 휴식 요청에 대한 변경안 초안들. 영향이 없으면 빈 목록.

        places·snapshot에는 주입·갱신된 최신 값이 들어 있어야 한다. 승인 전에는 아무것도 바꾸지 않는다.
        경로 조회는 보통 1번, 대체 장소를 찾아야 할 때만 1번 더 한다(선택지마다 부르지 않는다).
        """
        remaining = self._remaining(itinerary, places)
        ids = {s.place.place_id for s in remaining} | {s.place_id for s in itinerary.stops}
        required = {s.place.place_id for s in remaining if s.required}
        table = _RouteTable(self._matrix)
        core = [position.point, *(s.place.location for s in remaining if s.place.location), home]
        rests = self.closest([p for p in pool if p.category in self.policy.rest_categories and p.place_id not in ids],
                             [position.point, *(s.place.location for s in remaining if s.place.location)])[:2]
        if trigger == "rest":
            table.ensure([*core, *(p.location for p in rests)])
        _try = lambda stops, fixed=False: self._try(stops, position, home, snapshot, itinerary, fixed, table)
        current = _try(remaining, fixed=True)
        base = len(violations(current.itinerary)) if current else 10 ** 6
        drafts, seen = [], {_signature(current.itinerary)} if current else set()

        def add(option: str, reason: str, found: CoursePlan | None, only_if_better: bool = True) -> None:
            if found is None or _signature(found.itinerary) in seen:
                return
            if only_if_better and len(violations(found.itinerary)) >= base:
                return
            seen.add(_signature(found.itinerary))
            drafts.append(self._draft(trigger, option, reason, itinerary, found))

        if trigger == "rest":
            for place in rests:
                draft = self.propose_insert(place, itinerary, places, position, home, snapshot, "rest",
                                            dwell=Dwell(min=self.policy.rest_dwell[0], max=self.policy.rest_dwell[1]), table=table)
                if draft:
                    drafts.append(draft)
        else:
            if current and base == 0:
                return []
            failed = violations(current.itinerary) if current else []
            reason = failed[0].reason_code if failed else "route_fail"
            bad = list(dict.fromkeys(c.place_id for c in failed if c.place_id))
            add("reorder", reason, _try(remaining))
            if any(s.dwell and s.dwell.min < s.dwell.max for s in remaining):
                short = [s.model_copy(update={"dwell": Dwell(min=s.dwell.min, max=s.dwell.min, source=s.dwell.source)})
                         if s.dwell else s for s in remaining]
                add("trim", reason, _try(short))
            bad = [b for b in bad if b not in required]   # 필수 방문은 빼거나 바꾸지 않는다
            if bad:
                options = []
                spot = next((s.place.location for s in remaining if s.place.place_id == bad[0]), None)
                substitutes = self.closest([p for p in pool if p.place_id not in ids],
                                           [spot or position.point])[: self.policy.replace_tries]
                if substitutes:   # 대체 후보까지 포함한 구간표를 한 번에 받는다
                    table.ensure([*core, *(p.location for p in substitutes)])
                for place in substitutes:
                    swapped = [PlanStopInput(place=place) if s.place.place_id == bad[0] else s for s in remaining]
                    try:
                        found = _try(swapped)
                    except EngineError:   # 체류 기본값이 없는 업종 등
                        continue
                    if found:
                        options.append(found)
                if options:
                    add("replace", reason, min(options, key=lambda f: (len(violations(f.itinerary)), f.itinerary.return_eta)))
                add("drop", reason, _try([s for s in remaining if s.place.place_id not in bad]),
                    only_if_better=current is not None)
            else:   # 코스 전체의 위반(귀가 시각·거리)이거나 필수 방문만 걸린 경우: 필수가 아닌 방문을 하나 뺀다
                drops = [_try(remaining[:i] + remaining[i + 1:]) for i in range(len(remaining)) if not remaining[i].required]
                drops = [d for d in drops if d]
                if drops:
                    add("drop", reason, min(drops, key=lambda f: (len(violations(f.itinerary)), f.itinerary.return_eta)),
                        only_if_better=current is not None)
        # 위반이 적은 안 → 방문을 덜 빼는 안 → 체류를 덜 줄이는 안 → 귀가가 이른 안
        return sorted(drafts, key=lambda d: (len(d.violations), len(d.diff.removed_place_ids),
                                             len(d.diff.dwell_changed_place_ids), d.itinerary.return_eta))

    def propose_insert(self, place: PlaceInfo, itinerary: Itinerary, places: dict[str, PlaceInfo], position: TripPosition,
                       home: GeoPoint, snapshot: EngineSnapshot, trigger: str = "user", dwell: Dwell | None = None,
                       required: bool = False, table: _RouteTable | None = None) -> ProposalDraft | None:
        """장소 하나를 다음 방문 앞에 끼워 넣은 변경안. 위반이 생기면 숨기지 않고 함께 돌려준다."""
        stop = PlanStopInput(place=place, dwell=dwell, required=required)
        found = self._try([stop, *self._remaining(itinerary, places)], position, home, snapshot, itinerary, True, table)
        reason = "rest_requested" if trigger == "rest" else "user_requested"
        return self._draft(trigger, "insert", reason, itinerary, found) if found else None

    def current_violations(self, itinerary: Itinerary, places: dict[str, PlaceInfo], position: TripPosition,
                           home: GeoPoint, snapshot: EngineSnapshot) -> list[ConditionCheck] | None:
        """지금 상황에서 현재 코스가 어기는 조건. 구간을 조회하지 못하면 None(미확인)이다."""
        found = self._try(self._remaining(itinerary, places), position, home, snapshot, itinerary, fixed=True)
        return None if found is None else violations(found.itinerary)

    @staticmethod
    def _remaining(itinerary: Itinerary, places: dict[str, PlaceInfo]) -> list[PlanStopInput]:
        return [PlanStopInput(place=places[s.place_id], dwell=s.dwell, required=s.required)
                for s in itinerary.stops if not s.visited]

    def retime(self, itinerary: Itinerary, places: dict[str, PlaceInfo], position: TripPosition, home: GeoPoint,
               snapshot: EngineSnapshot) -> Itinerary | None:
        """방문 순서는 그대로 두고 현재 위치·지연으로 시각만 다시 계산한다. 계획 변경이 아니라 ETA 갱신이다."""
        found = self._try(self._remaining(itinerary, places), position, home, snapshot, itinerary, fixed=True)
        if found is None:
            return None
        return found.itinerary.model_copy(update={
            "version": itinerary.version, "status": itinerary.status,
            "stops": [s for s in itinerary.stops if s.visited] + found.itinerary.stops})

    def revert(self, previous: Itinerary, current: Itinerary, visited_place_ids: list[str], places: dict[str, PlaceInfo],
               position: TripPosition, home: GeoPoint, snapshot: EngineSnapshot) -> ProposalDraft | None:
        """'아까 코스로': 이전 코스에서 지난 방문을 빼고 현재 위치·시각에서 다시 계산한다."""
        stops = [PlanStopInput(place=places[s.place_id], dwell=s.dwell, required=s.required) for s in previous.stops
                 if s.place_id not in set(visited_place_ids)]
        found = self._try(stops, position, home, snapshot, current, fixed=True)   # 이전 순서 그대로. 위반이 생기면 알린다
        return self._draft("revert", "revert", "revert_requested", current, found) if found else None

    def _try(self, stops, position, home, snapshot, itinerary: Itinerary, fixed: bool = False,
             table: _RouteTable | None = None) -> CoursePlan | None:
        try:
            return self.plan_best(stops, position, home, snapshot, itinerary.id, itinerary.version + 1, fixed, table)
        except EngineError as exc:
            if exc.code == "ROUTE_FAIL":
                return None
            raise

    def _draft(self, trigger, option, reason, before: Itinerary, found: CoursePlan) -> ProposalDraft:
        after = found.itinerary
        old = {s.place_id: s for s in before.stops if not s.visited}
        new = {s.place_id: s for s in after.stops}
        kept = [p for p in old if p in new]
        delta = None
        if before.return_eta and after.return_eta:
            seconds = (after.return_eta - before.return_eta).total_seconds()
            delta = ceil(seconds / 60) if seconds >= 0 else -ceil(-seconds / 60)
        diff = PlanDiff(
            removed_place_ids=[p for p in old if p not in new], added_place_ids=[p for p in new if p not in old],
            kept_place_ids=kept, order_changed=kept != [p for p in new if p in old],
            dwell_changed_place_ids=[p for p in kept if (old[p].dwell.min, old[p].dwell.max) != (new[p].dwell.min, new[p].dwell.max)],
            return_eta_before=before.return_eta, return_eta_after=after.return_eta, return_delta_min=delta)
        after = after.model_copy(update={"stops": [s for s in before.stops if s.visited] + after.stops})
        return ProposalDraft(base_version=before.version, trigger=trigger, option=option, reason_code=reason,
                             itinerary=after, diff=diff, violations=violations(after),
                             unverified_orders=found.unverified_orders)
