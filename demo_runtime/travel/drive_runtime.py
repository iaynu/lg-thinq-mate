"""연속 주행 런타임: M6 대역 + 시뮬레이션 런타임(시계·주행·상황 감지).

travel.mvp.TripRuntime은 시계를 장면마다 건너뛰고 지연을 숫자로 넣는다. 이 런타임은 다르다.
- 시계는 연속으로 흐르고, 차는 도로 좌표선 위를 구간 속도대로 달린다(DriveSimulator).
- 방문지에 도착하면 계획한 체류만큼 머문 뒤 다음 방문지로 경로를 받아 출발한다.
- 진행자는 정체·비·영업시간 같은 "세상의 변화"만 주입한다. 몇 분 늦어질지는 주행 결과로 나온다.
- 감시: 일정 간격마다 지금 GPS 위치에서 예상 귀가를 다시 계산하고, 기준 이상 늦어지면 지연 이벤트를 낸다.
- 승인된 새 일정은 현재 GPS 위치에서 경로를 다시 받아 이어 달린다(가상 GPS 재연결).

에이전트 도구(travel.agent_tools)의 TripContext를 구현하므로 도구를 그대로 부를 수 있다.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from contextlib import nullcontext
from math import ceil
from typing import Callable

from . import agent_tools
from .engine import EngineSnapshot, SimClock, TasteProfile, TravelEngine, TripCondition, TripPosition
from .engine.drive import DriveSimulator, GpsFix
from .engine.road import Congestion
from .engine.service import violations
from .engine.schemas import GeoPoint, Itinerary, OpenInterval, PlaceInfo, WeatherSlot
from .providers import FixtureProviders
from .providers.interface import ProviderError


TRIGGER = {"rain": "비 예보", "delay": "지연", "hours": "영업시간"}


class DriveRuntime:
    def __init__(self, start: datetime, conditions: list[dict], fixture: FixtureProviders | None = None,
                 variation: float = 0.0, seed: int = 0, check_every_s: int = 120, delay_threshold_min: int = 5,
                 decide: Callable[[agent_tools.ToolResult], str | None] | None = None):
        """decide: 변경안이 나왔을 때 운전자 응답을 흉내 내는 함수(draft_id 또는 None=보류). 없으면 보류."""
        self.fx = fixture or FixtureProviders()
        self.engine = TravelEngine(self.fx)
        self.clock = SimClock(start, speed=30)
        self.clock.pause()
        self.clock.jump(start)
        self.conditions = [TripCondition(**c) for c in conditions]
        self.weather = list(self.fx._weather)
        self.places = {p.place_id: p for p in self.fx.places}
        self.origin = self.home = self.fx.points["home"]
        self.saved: list[PlaceInfo] = []
        self.prefs = TasteProfile()
        self.destination: GeoPoint | None = None
        self.versions: list[Itinerary] = []
        self.held: dict[str, tuple[int, Itinerary]] = {}
        self.confirm_refusal: str | None = None     # 마지막 승인 거절 이유: stale · drift · route_fail
        self.confirm_redraft: str | None = None     # drift로 대신 만든 변경안 ID
        self.held_at: dict[str, datetime] = {}       # 변경안을 만든 시각(계산 기준 시각)
        self._drafts_made = 0
        self._promised: dict[str, datetime] = {}
        self.sim = DriveSimulator(self.origin, start, traffic=self.fx.speed_cap, variation=variation, seed=seed)
        self.check_every = timedelta(seconds=check_every_s)
        self.threshold = timedelta(minutes=delay_threshold_min)
        self.decide = decide
        self._next_check = start + self.check_every
        self._alerted_eta: datetime | None = None
        self.log: list[dict] = []        # 사건 기록(시연 출력·지표용)
        self.trace: list[GpsFix] = []    # 감시할 때의 위치(감시 간격마다 한 점)
        self.track: list[GpsFix] = []    # 지도용 궤적(30초마다 한 점 + 사건 시점)
        self.paths: list[dict] = []      # 실제로 받아 달린 도로 좌표선(출발·경로 변경마다)
        self.track_every = timedelta(seconds=30)
        self._next_track = start
        self.draft_views: dict[str, agent_tools.DraftView] = {}   # 보관 중인 변경안의 화면용 요약
        self.version_notes: dict[int, dict] = {}   # 버전마다 왜·언제 바뀌었는지
        self.eta_log: list[tuple[datetime, datetime]] = []   # (감시 시각, 그때 예상 귀가)

    # ---- 읽기 -------------------------------------------------------------------
    @property
    def now(self) -> datetime:
        return self.clock.now().sim

    @property
    def current(self) -> Itinerary | None:
        return self.versions[-1] if self.versions else None

    @property
    def current_version(self) -> int:
        return self.current.version if self.current else 0

    def snapshot(self) -> EngineSnapshot:
        return EngineSnapshot(trip_id="trip-demo", conditions_version=len(self.conditions), now=self.now,
                              basis_clock="sim", conditions=self.conditions, weather=self.weather)

    def gps(self) -> GpsFix:
        return self.sim.fix()

    def position(self) -> TripPosition:
        """엔진 입력. 주행 중이면 GPS 좌표 그대로(공급자가 그 좌표에서 길을 찾는다), 방문 중이면 그 장소."""
        sim = self.sim
        if sim.mode in ("dwelling", "arrived", "ready") and sim.target in self.places:
            depart = sim.dwell_until if sim.mode == "dwelling" else self.now
            return TripPosition(point=self.places[sim.target].location, depart_at=max(depart, self.now),
                                at_place_id=sim.target)
        return TripPosition(point=sim.point, depart_at=self.now)

    def _note(self, kind: str, text: str, **data) -> None:
        self.log.append({"t": self.now, "kind": kind, "text": text, **data})

    # ---- 일정·승인 (M6 몫) --------------------------------------------------------
    def hold(self, itinerary: Itinerary, base_version: int) -> str:
        self._drafts_made += 1
        draft_id = f"draft-{self._drafts_made}"
        self.held[draft_id] = (base_version, itinerary)
        self.held_at[draft_id] = self.now
        return draft_id

    def remember(self, result: agent_tools.ToolResult) -> agent_tools.ToolResult:
        """변경안의 요약(종류·이유·차이)을 남겨 둔다. 승인되면 버전 기록에 이유로 붙는다."""
        for d in result.drafts:
            self.draft_views[d.draft_id] = d
        return result

    def add_place(self, place: PlaceInfo) -> None:
        """검색·지도로 고른 장소를 상태에 넣는다(M6 장소 목록 + 공급자)."""
        self.places[place.place_id] = place
        if hasattr(self.fx, "add_place"):
            self.fx.add_place(place)

    def pending(self) -> bool:
        return any(base == self.current_version for base, _ in self.held.values())

    def decline_all(self) -> None:
        self.held.clear()
        self.draft_views.clear()

    def confirm(self, draft_id: str) -> Itinerary | None:
        """승인. 변경안은 만든 순간의 위치·시각 기준이므로, 주행 중이면 지금 위치로 다시 계산해 본 뒤 확정한다.

        - 다시 계산한 귀가가 변경안과 approve_drift_min 이내이고 새 위반이 없으면 다시 계산한 시각으로 확정한다.
        - 차이가 크거나 위반이 늘었으면 확정하지 않고 같은 내용의 새 변경안(지금 기준)으로 바꿔 다시 묻는다.
        - 다시 계산하지 못하면(구간 조회 실패) 확정하지 않는다. 0분으로 계산하지 않는다.
        거절 이유는 confirm_refusal에, 대신 만든 변경안 ID는 confirm_redraft에 남긴다.
        """
        self.confirm_refusal, self.confirm_redraft = None, None
        held = self.held.get(draft_id)
        if held is None or held[0] != self.current_version:
            self.held.pop(draft_id, None)
            self.confirm_refusal = "stale"
            return None
        checked = self._reanchor(draft_id, held[1])
        if checked is None:
            return None
        held = self.held.pop(draft_id)
        held = (held[0], checked)
        self.held = {k: v for k, v in self.held.items() if v[0] != held[0]}   # 같은 기반의 다른 안은 폐기
        view = self.draft_views.pop(draft_id, None)
        self.draft_views = {k: v for k, v in self.draft_views.items() if k in self.held}
        note = {"kind": view.kind, "reason": view.reason_code, "added": view.added, "removed": view.removed,
                "return_delta_min": view.return_delta_min} if view else {}
        return self.approve(held[1], note)

    def _reanchor(self, draft_id: str, draft: Itinerary) -> Itinerary | None:
        """변경안을 지금 위치·시각으로 다시 계산한다. 확정해도 되면 다시 계산한 일정, 아니면 None(이유는 confirm_refusal)."""
        if self.current is None or self._home() or self.sim.mode in ("idle", "ready"):
            return draft                                    # 출발 전: 계획 시각 그대로
        made = self.held_at.get(draft_id)
        if made is not None and self.now - made < timedelta(seconds=self.engine.policy.approve_fresh_s):
            return draft                                    # 방금 만든 안: 다시 계산할 만큼 움직이지 않았다
        done = {s.place_id for s in self.current.stops if s.visited}
        trimmed = draft.model_copy(update={"stops": [s for s in draft.stops if s.visited or s.place_id not in done]})
        precise = self.fx.precise() if hasattr(self.fx, "precise") else nullcontext()
        with precise:                                       # 지금 GPS 지점에서 길을 찾는다(승인 때 한 번)
            again = self.engine.retime(trimmed, self.places, self.position(), self.home, self.snapshot())
        if again is None:
            self.confirm_refusal = "route_fail"
            self._note("unverified", "승인 직전 다시 계산하지 못해 확정하지 않음(경로 조회 실패)")
            return None
        drift = None
        if again.return_eta and draft.return_eta:
            drift = (again.return_eta - draft.return_eta).total_seconds() / 60
        more_violations = len(violations(again)) > len(violations(draft))
        if drift is not None and drift <= self.engine.policy.approve_drift_min and not more_violations:
            return again                                    # 귀가가 빨라진 것은 다시 묻지 않는다
        # 상황이 바뀌었다: 같은 내용을 지금 기준으로 다시 보여 주고 다시 묻는다
        base, _ = self.held.pop(draft_id)
        new_id = self.hold(again, base)
        view = self.draft_views.pop(draft_id, None)
        if view is not None:
            before = self.current.return_eta
            delta = None
            if before and again.return_eta:
                sec = (again.return_eta - before).total_seconds()
                delta = ceil(sec / 60) if sec >= 0 else -ceil(-sec / 60)
            self.draft_views[new_id] = view.model_copy(update={
                "draft_id": new_id, "course": agent_tools._course(self, again), "return_delta_min": delta})
        self.confirm_refusal, self.confirm_redraft = "drift", new_id
        why = "위반이 늘어" if more_violations else (f"귀가가 {drift:+.0f}분 달라져" if drift is not None else "귀가를 확인할 수 없어")
        self._note("redraft", f"승인 직전 지금 위치로 다시 계산하니 {why} 새 변경안으로 바꿈", draft_id=new_id,
                   drift_min=None if drift is None else round(drift))
        return None

    def approve(self, itinerary: Itinerary, note: dict | None = None) -> Itinerary:
        visited = [s for s in self.current.stops if s.visited] if self.current else []
        stops = visited + [s for s in itinerary.stops if not s.visited]
        if self.current:
            self.versions[-1] = self.current.model_copy(update={"status": "superseded"})
        self.versions.append(itinerary.model_copy(update={"stops": stops, "status": "confirmed",
                                                          "version": len(self.versions) + 1}))
        self._alerted_eta = None
        self._promised = {s.place_id: s.arrive for s in stops if not s.visited}   # 승인 때 약속한 도착 시각
        self.version_notes[self.current_version] = {"t": self.now, "before": self.versions[-2].return_eta if len(self.versions) > 1 else None,
                                                    **(note or {})}
        self._note("approved", f"일정 v{self.current_version} 확정", version=self.current_version)
        self._route()
        return self.current

    def _next_target(self) -> str:
        return next((s.place_id for s in self.current.stops if not s.visited), "home")

    def _point_of(self, key: str) -> GeoPoint:
        return self.home if key == "home" else self.places[key].location

    def _route(self) -> None:
        """다음 목적지로 가는 길을 받아 달린다. 출발할 때, 주행 중 목적지가 바뀌었을 때 부른다."""
        if self.current is None or self.sim.mode in ("dwelling", "arrived"):
            return
        target = self._next_target()
        if self.sim.mode == "driving" and self.sim.target == target:
            return
        try:   # 주행 중이면 지금 GPS 좌표에서 길을 찾는다(가상 GPS 재연결)
            path = self.fx.route_path([self.sim.point, self._point_of(target)], self.now)
        except ProviderError as exc:   # 0분으로 두지 않는다. 다음 감시 때 다시 시도
            self._note("route_fail", f"경로를 받지 못함({exc.kind}), 다음 확인 때 다시 시도")
            return
        rerouted = self.sim.mode == "driving"
        self.sim.drive(target, path)
        self.paths.append({"t": self.now, "target": target, "rerouted": rerouted,
                           "points": [[p.lat, p.lng] for p in path.points]})
        name = "집" if target == "home" else self.places[target].name
        self._note("reroute" if rerouted else "depart", f"{name}(으)로 {'경로 변경' if rerouted else '출발'}",
                   target=target)

    # ---- 진행 -------------------------------------------------------------------
    def advance(self, seconds: float) -> None:
        self.run_until(self.now + timedelta(seconds=seconds))

    def run_until(self, end: datetime, stop: Callable[["DriveRuntime"], bool] | None = None) -> None:
        """end까지 시계를 흘린다. stop(rt)이 참이 되면 그 시점에 멈춘다(사건 직후마다 확인)."""
        while self.now < end:
            events = self.sim.step(min(end, self._next_check, self._next_track))
            self.clock.jump(self.sim.t)
            for ev in events:
                self._on_event(ev)
                self.track.append(self.gps())
            if self.now >= self._next_track:
                self._next_track += self.track_every
                self.track.append(self.gps())
            if self.now >= self._next_check:
                self._next_check += self.check_every
                self.trace.append(self.gps())
                self._watch()
            if self._home() or (stop and stop(self)):
                return

    def _home(self) -> bool:
        return any(e["kind"] == "home" for e in self.log)

    def _on_event(self, ev) -> None:
        if ev.kind == "arrived" and ev.target == "home":
            self.sim.park()
            self._note("home", "집 도착", odometer_km=round(self.sim.odometer_m / 1000, 1))
            return
        if ev.kind == "arrived":
            stop = next(s for s in self.current.stops if s.place_id == ev.target and not s.visited)
            stay = stop.depart - stop.arrive
            stops = [s.model_copy(update={"visited": True, "arrive": ev.t, "depart": ev.t + stay}) if s is stop else s
                     for s in self.current.stops]
            self.versions[-1] = self.current.model_copy(update={"stops": stops})
            self.sim.dwell(ev.t + stay)
            late = round((ev.t - self._promised.get(ev.target, stop.arrive)).total_seconds() / 60)
            self._note("arrived", f"{self.places[ev.target].name} 도착(확정 일정 대비 {late:+d}분), {int(stay.total_seconds() // 60)}분 체류",
                       place_id=ev.target, late_min=late)
            self._retime(silent=True)
        elif ev.kind == "dwell_done":
            self._route()

    def _retime(self, silent: bool) -> Itinerary | None:
        updated = self.engine.retime(self.current, self.places, self.position(), self.home, self.snapshot())
        if updated is None:
            self._note("unverified", "예상 시각을 계산하지 못함(경로 조회 실패)")
            return None
        if silent:
            self.versions[-1] = updated
        return updated

    def _watch(self) -> None:
        """감시: 지금 위치에서 예상 귀가를 다시 계산한다. 기준 이상 늦어졌으면 지연 이벤트를 낸다."""
        if self.current is None or self._home():
            return
        if self.sim.mode in ("idle", "ready"):
            self._route()       # 출발·재연결을 못 했으면 다시 시도
            return
        if self.pending():
            return
        updated = self._retime(silent=False)
        if updated is None or updated.return_eta is None or self.current.return_eta is None:
            return
        self.eta_log.append((self.now, updated.return_eta))
        base = self._alerted_eta or self.current.return_eta
        if updated.return_eta - base < self.threshold:
            self.versions[-1] = updated      # 작은 변화는 예상 시각만 조용히 갱신
            return
        slip = round((updated.return_eta - self.current.return_eta).total_seconds() / 60)
        self._alerted_eta = updated.return_eta
        self._note("delay_detected", f"예상 귀가 {slip:+d}분 (주행 상황에서 감지)", slip_min=slip)
        self._event("delay")

    def _event(self, trigger: str) -> agent_tools.ToolResult:
        result = self.remember(agent_tools.handle_event(self, trigger))
        if result.outcome == "retimed" and result.eta_update is not None:
            self.versions[-1] = result.eta_update
        what = {"drafts": f"변경안 {len(result.drafts)}개", "retimed": "계획 유지, 예상 시각만 갱신",
                "no_impact": "현재 일정에 영향 없음", "unresolved": "위반이 남지만 해결안 없음",
                "unverified": "경로를 조회하지 못해 판단 못 함"}.get(result.outcome, result.status)
        self._note("event", f"{TRIGGER.get(trigger, trigger)} 판단: {what}", trigger=trigger, result=result)
        if result.outcome == "drafts" and self.decide:
            choice = self.decide(result)
            if choice:
                self.confirm(choice)
            else:
                self.decline_all()
                self._note("declined", "변경안 보류")
        return result

    # ---- 상황 주입 (진행자) ---------------------------------------------------------
    def inject_congestion(self, center: GeoPoint, radius_m: float, speed_kmh: float, label: str = "") -> None:
        self.fx.congestions.append(Congestion(center=center, radius_m=radius_m, speed_kmh=speed_kmh, label=label))
        self._note("inject", f"정체 주입: 반경 {radius_m / 1000:.1f}km 시속 {speed_kmh:.0f}km 이하" + (f" ({label})" if label else ""))

    def clear_congestion(self) -> None:
        self.fx.congestions.clear()
        self._note("inject", "정체 해소")

    def inject_rain(self, start: datetime, end: datetime, prob: int) -> agent_tools.ToolResult:
        self.weather.append(WeatherSlot(area=self.fx.points["yangpyeong"], start=start, end=end, precip_prob=prob,
                                        source="injected", fetched_at=self.clock.now().real))
        self._note("inject", f"비 예보 주입: {start:%H:%M}~{end:%H:%M} 강수확률 {prob}%")
        return self._event("rain")

    def inject_hours(self, place_id: str, close: datetime) -> agent_tools.ToolResult:
        place = self.places[place_id]
        hours = place.hours.model_copy(update={
            "value": [OpenInterval(open=i.open, close=min(i.close, close)) for i in place.hours.value or []],
            "source": "injected", "fetched_at": self.clock.now().real})
        self.places[place_id] = place.model_copy(update={"hours": hours})
        self._note("inject", f"영업시간 주입: {place.name} {close:%H:%M} 마감")
        return self._event("hours")

    def ahead_point(self, km: float) -> GeoPoint | None:
        """정체를 넣을 자리: 지금 달리는 좌표선에서 km 앞의 좌표. 주행 중이 아니면 None."""
        if self.sim.mode != "driving":
            return None
        from .engine import road
        return road.locate(self.sim.path, self.sim.dist + km * 1000)[0]
