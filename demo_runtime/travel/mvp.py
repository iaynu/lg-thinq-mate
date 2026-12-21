"""개발 C(M4·M5) 엔진 MVP 시연. 키 없이 fixture 공급자로 처음부터 끝까지 돈다.

  python -m travel.mvp          대표 시나리오 "혼자 떠나는 토요일 나들이"의 엔진 구간
  python -m travel.mvp --json   마지막 확정 일정과 지표를 JSON으로

여기의 TripRuntime은 M6(상태·버전·승인)를 흉내 낸 대역이다. 대화 해석(M2)과 화면은 없다.
장소·주행값·예보는 팀 제작 더미이고, 상황은 진행자가 주입한다(주입값은 source=injected).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from datetime import datetime, timedelta
from math import ceil

from .engine import (EngineSnapshot, SimClock, SuggestState, TasteProfile, TravelEngine, TripCondition,
                     TripPosition, acceptance_by_origin, condition_metrics, fallback_rate, should_suggest,
                     vehicle_on_itinerary)
from .engine.schemas import GeoPoint, Itinerary, OpenInterval, PlaceInfo, PlanStopInput, ProposalDraft, WeatherSlot
from .providers import FixtureProviders

STATE = {"met": "충족", "violated": "위반", "unknown": "확인 불가", "not_applicable": "해당 없음"}
OPTION = {"reorder": "순서 변경", "trim": "체류 단축", "replace": "장소 대체", "drop": "방문 제외",
          "insert": "휴식 추가", "revert": "이전 코스 복귀"}
ORIGIN = {"saved_exact": "찜", "preloaded": "찜(미리 등록된 장소)", "destination_search": "목적지 주변 추천",
          "similar_to": "비슷한 곳", "route_corridor": "가는 길 추천", "preference": "취향 추천"}


class TripRuntime:
    """M6 대역: 조건 원장, 주입된 상황, 확정 일정 버전, 방문 여부, 시계를 가진다."""

    def __init__(self, start: datetime, conditions: list[dict], fixture: FixtureProviders | None = None):
        self.fx = fixture or FixtureProviders()
        self.engine = TravelEngine(self.fx)
        self.clock = SimClock(start, speed=30)
        self.clock.pause()   # 시연 스크립트는 jump로만 시각을 옮긴다
        self.clock.jump(start)   # 생성~정지 사이에 흐른 시간을 지워 결과를 고정한다
        self.conditions = [TripCondition(**c) for c in conditions]
        self.weather = list(self.fx._weather)
        self.places = {p.place_id: p for p in self.fx.places}
        self.origin = self.home = self.fx.points["home"]
        self.depart_at = start
        self.versions: list[Itinerary] = []
        self.delay: tuple[str | None, float] = (None, 0)   # (지연 구간의 출발 지점, 구간 전체에 걸리는 초)
        self.anchor = None   # 주행 중에 일정이 바뀐 지점: (좌표, 시각, (구간 출발, 구간 도착, 진행률))
        # 에이전트 도구(travel.agent_tools)가 쓰는 M6 몫: 찜·취향·목적지와 승인 대기 초안
        self.saved: list[PlaceInfo] = []
        self.prefs = TasteProfile()
        self.destination: GeoPoint | None = None
        self.held: dict[str, tuple[int, Itinerary]] = {}   # draft_id → (기반 버전, 초안 일정)

    @property
    def now(self) -> datetime:
        return self.clock.now().sim

    @property
    def current(self) -> Itinerary:
        return self.versions[-1]

    def snapshot(self) -> EngineSnapshot:
        return EngineSnapshot(trip_id="trip-demo", conditions_version=len(self.conditions), now=self.now,
                              basis_clock="sim", conditions=self.conditions, weather=self.weather)

    def jump(self, t: datetime) -> None:
        self.clock.jump(t)
        if self.versions:   # 도착한 방문지는 방문으로 표시한다
            stops = [s.model_copy(update={"visited": s.visited or s.arrive <= t}) for s in self.current.stops]
            self.versions[-1] = self.current.model_copy(update={"stops": stops})

    def _driving(self):
        """주행 중이면 (좌표, 구간 출발 키, 구간 도착 키, 구간 진행률). 녹화 구간 위가 아니면 키가 None이다."""
        now, stops = self.now, self.current.stops
        ahead = next((s for s in stops if s.arrive > now), None)
        end = ahead.arrive if ahead else self.current.return_eta
        to_key = ahead.place_id if ahead else "home"
        since = self.anchor[1] if self.anchor else self.depart_at
        behind = [s for s in stops if since <= s.depart <= now]
        v = self.vehicle()
        point = GeoPoint(lat=v.lat, lng=v.lng)
        if end is None or now >= end:
            return point, None, None, 1.0
        if behind:
            start, frm, f0 = behind[-1].depart, behind[-1].place_id, 0.0
        elif self.anchor:
            start, (frm, anchor_to, f0) = self.anchor[1], self.anchor[2]
            if anchor_to != to_key:      # 구간 도중에 행선지를 바꿨다: fixture로는 남은 길을 알 수 없다
                frm = None
        else:
            start, frm, f0 = self.depart_at, "home", 0.0
        f = (now - start).total_seconds() / (end - start).total_seconds()
        return point, frm, to_key, f0 + (1 - f0) * f

    def position(self) -> TripPosition:
        now = self.now
        if not self.versions:   # 확정 일정 전: 출발지에서 지금 출발
            return TripPosition(point=self.origin, depart_at=now)
        for stop in self.current.stops:
            if stop.arrive <= now < stop.depart:
                delay = self.delay[1] if self.delay[0] == stop.place_id else 0
                return TripPosition(point=self.places[stop.place_id].location, depart_at=stop.depart,
                                    at_place_id=stop.place_id, head_delay_s=ceil(delay))
        point, frm, to, f = self._driving()
        if frm == "home" and f <= 0 and not self.anchor:   # 아직 출발 전: 구간 위가 아니라 출발지다
            return TripPosition(point=self.origin, depart_at=now)
        if frm is None:
            self.fx.clear_enroute()      # 구간을 모르면 조회가 실패하고, 엔진은 '미확인'으로 처리한다
            return TripPosition(point=point, depart_at=now)
        self.fx.set_enroute(point, frm, to, f)   # 실제 공급자라면 이 좌표로 바로 조회한다
        delay = self.delay[1] * (1 - f) if self.delay[0] == frm else 0
        return TripPosition(point=point, depart_at=now, head_delay_s=ceil(delay))

    def vehicle(self):
        locations = {k: p.location for k, p in self.places.items() if p.location}
        if self.anchor is None:
            return vehicle_on_itinerary(self.current, locations, self.origin, self.home, self.depart_at, self.now)
        point, since, _ = self.anchor
        rest = self.current.model_copy(update={"stops": [s for s in self.current.stops if s.arrive > since]})
        return vehicle_on_itinerary(rest, locations, point, self.home, since, self.now)

    def _mark_anchor(self) -> None:
        """주행 중에 일정 시각이 바뀌면 차량이 지도에서 튀지 않도록 지금 위치를 새 기준점으로 삼는다."""
        if not self.versions or self.position().at_place_id:
            return
        point, frm, to, f = self._driving()
        if frm == "home" and f <= 0 and not self.anchor:   # 출발 전이면 기준점이 필요 없다
            return
        self.anchor = (point, self.now, (frm, to, f))

    def approve(self, itinerary: Itinerary) -> Itinerary:
        self._mark_anchor()
        if self.versions:
            self.versions[-1] = self.current.model_copy(update={"status": "superseded"})
        self.versions.append(itinerary.model_copy(update={"status": "confirmed", "version": len(self.versions) + 1}))
        return self.current

    # ---- 승인 대기 초안 (M6 몫의 대역) -----------------------------------------
    @property
    def current_version(self) -> int:
        return self.current.version if self.versions else 0

    def hold(self, itinerary: Itinerary, base_version: int) -> str:
        """초안을 보관하고 ID를 준다. 실제 M6에서는 만료·폐기 규칙이 붙는다."""
        draft_id = f"draft-{len(self.held) + 1}"
        self.held[draft_id] = (base_version, itinerary)
        return draft_id

    def confirm(self, draft_id: str) -> Itinerary | None:
        """초안 승인. 없는 초안이거나 그사이 일정 버전이 바뀌었으면 적용하지 않고 None."""
        held = self.held.pop(draft_id, None)
        if held is None or held[0] != self.current_version:
            return None
        return self.approve(held[1])

    # ---- 상황 주입 (simulated) ----------------------------------------------
    def inject_rain(self, start: datetime, end: datetime, prob: int) -> None:
        self.weather.append(WeatherSlot(area=self.fx.points["yangpyeong"], start=start, end=end, precip_prob=prob,
                                        source="injected", fetched_at=self.clock.now().real))

    def inject_hours(self, place_id: str, close: datetime) -> None:
        place = self.places[place_id]
        hours = place.hours.model_copy(update={
            "value": [OpenInterval(open=i.open, close=min(i.close, close)) for i in place.hours.value or []],
            "source": "injected", "fetched_at": self.clock.now().real})
        self.places[place_id] = place.model_copy(update={"hours": hours})

    def inject_delay(self, minutes: int) -> None:
        """지금 위치에서 다음 방문지까지 minutes분이 더 걸리게 한다."""
        pos = self.position()
        if pos.at_place_id:
            self.delay = (pos.at_place_id, minutes * 60)
            return
        _, frm, _, f = self._driving()
        self.delay = (frm, minutes * 60 / (1 - f)) if frm and f < 1 else (None, 0)

    def retime(self) -> Itinerary | None:
        """계획은 그대로, 예상 시각만 갱신한다(버전은 올리지 않는다)."""
        updated = self.engine.retime(self.current, self.places, self.position(), self.home, self.snapshot())
        if updated:
            self._mark_anchor()
            self.versions[-1] = updated
        return updated

    def impact(self) -> list | None:
        return self.engine.current_violations(self.current, self.places, self.position(), self.home, self.snapshot())

    def replan(self, trigger: str) -> list[ProposalDraft]:
        pool = [p for p in self.places.values()]
        return self.engine.replan(trigger, self.current, self.places, self.position(), self.home, self.snapshot(), pool)


def hm(t: datetime | None) -> str:
    return t.strftime("%H:%M") if t else "--:--"


def describe(rt: TripRuntime, itinerary: Itinerary) -> str:
    parts = [f"{rt.places[s.place_id].name} {hm(s.arrive)}~{hm(s.depart)}{'(방문)' if s.visited else ''}" for s in itinerary.stops]
    return " → ".join(parts + [f"귀가 {hm(itinerary.return_eta)}"])


def check_line(rt: TripRuntime, checks) -> str:
    out = []
    for c in checks:
        if c.state == "not_applicable":
            continue
        where = f"@{rt.places[c.place_id].name}" if c.place_id else ""
        flag = "·여유 부족" if "margin_short" in c.flags else ""
        slack = f"·{c.slack_min}분 남음" if c.slack_min is not None else ""
        if c.state != "met" or flag or c.key == "return_by":
            out.append(f"{c.key}{where}={STATE[c.state]}({c.reason_code}{slack}{flag})")
    return ", ".join(out) or "위반·확인 불가 없음"


def show_drafts(rt: TripRuntime, title: str, drafts: list[ProposalDraft], impact="skip") -> None:
    if drafts:
        print(f"  {title}: 변경안 {len(drafts)}개")
    elif impact is None:
        print(f"  {title}: 구간을 조회하지 못해 판정하지 못함(미확인), 변경안 없음")
    elif impact and impact != "skip":
        print(f"  {title}: 현재 코스 위반 {len(impact)}건, 조건을 지키는 변경안을 찾지 못함 | {check_line(rt, impact)}")
    else:
        print(f"  {title}: 현재 코스에 영향 없음, 변경안 없음")
    for i, d in enumerate(drafts, start=1):
        names = lambda ids: ",".join(rt.places[p].name for p in ids) or "없음"
        print(f"   {i}. [{OPTION[d.option]}] {describe(rt, d.itinerary)}")
        print(f"      이유 {d.reason_code} | 빠짐 {names(d.diff.removed_place_ids)} | 추가 {names(d.diff.added_place_ids)}"
              f" | 귀가 {hm(d.diff.return_eta_before)}→{hm(d.diff.return_eta_after)}({d.diff.return_delta_min:+d}분)"
              f" | 남는 위반 {len(d.violations)}건" + (f" | 미확인 순서 {d.unverified_orders}" if d.unverified_orders else ""))
        if d.violations:
            print(f"      위반: {check_line(rt, d.violations)}")


def run(as_json: bool = False) -> dict:
    if as_json:   # 설명 출력은 버리고 결과만 JSON으로
        with contextlib.redirect_stdout(io.StringIO()):
            result = run()
        print(json.dumps({k: v for k, v in result.items() if k != "runtime"}, ensure_ascii=False, indent=1))
        return result
    day = lambda h, m=0: datetime.fromisoformat(f"2026-12-19T{h:02d}:{m:02d}:00+09:00")
    rt = TripRuntime(day(10), [
        {"key": "return_by", "value": day(18).isoformat(), "source": "utterance"},
        {"key": "weather", "value": {"avoid": "rain"}, "source": "utterance"},
        {"key": "hours", "value": "open_during_visit", "source": "profile"},
        {"key": "parking", "value": True, "source": "profile"},
    ])
    prefs = TasteProfile(category_weights={"전시": 0.8, "빵집": 0.6, "산책": 0.5, "카페": 0.3})
    saved = [rt.places["fx-bakery"], rt.places["fx-gallery"]]
    shown, all_checks = [], []
    say = print

    say("[10:00 집] 조건: 18:00 귀가(여유 10분), 비 피하기, 영업 중, 주차 필요 · 목적지 양평 · 찜 2곳(1곳은 미리 등록된 장소)")
    cands, pool, warnings = rt.engine.recommend_for(rt.snapshot(), rt.origin, rt.home, saved, prefs,
                                                    destination=rt.fx.points["yangpyeong"])
    for c in cands:
        place = rt.places[c.place_id]
        drive = f"{round(c.drive_s / 60)}분" if c.drive_s is not None else "이동시간 확인 불가"
        say(f"  {c.rank}. {place.name} [{ORIGIN[c.origin]}] {drive}, 취향 {c.taste.score} | {check_line(rt, c.checks)}")
        all_checks += c.checks
    say(f"  후보 풀 {len(pool)}곳 중 {len(cands)}곳 제시" + (f", 경고 {warnings}" if warnings else ""))

    picks = ["fx-bakery", "fx-gallery", "fx-riverwalk"]
    course = rt.engine.plan_best([PlanStopInput(place=rt.places[p]) for p in picks],
                                 TripPosition(point=rt.origin, depart_at=rt.now), rt.home, rt.snapshot(), "it-demo", 1,
                                 fixed_order=True)   # 운전자가 말한 순서 그대로
    say(f"\n[10:03 코스] 빵집 → 전시 → 강변 산책 순서로 요청 → {describe(rt, course.itinerary)}")
    say(f"  {check_line(rt, course.itinerary.checks)}")
    v1 = rt.approve(course.itinerary)
    shown += [(c.origin, c.place_id in picks) for c in cands]
    say(f"  승인 → 일정 v{v1.version} 확정, 지도 좌표 {len(rt.engine.route(v1, rt.places, rt.origin, rt.home).points)}점(직선, 도로 경로 아님)")

    rt.jump(day(10, 30))
    v = rt.vehicle()
    say(f"\n[10:30 주행] 위치 ({v.lat:.4f}, {v.lng:.4f}) 진행 {v.progress:.0%} moving={v.moving} {v.speed_kmh}km/h")

    first = rt.current.stops[0]
    rt.jump(first.arrive + timedelta(minutes=5))
    say(f"\n[{hm(rt.now)} 장면 A · {rt.places[first.place_id].name} 방문 중] 비 예보 주입: 13:00~16:00 강수확률 80%")
    rt.inject_rain(day(13), day(16), 80)
    drafts = rt.replan("rain")
    show_drafts(rt, "비", drafts, rt.impact())
    if drafts:
        say(f"  1번 승인 → 일정 v{rt.approve(drafts[0].itinerary).version}")

    nxt = next(s for s in rt.current.stops if not s.visited)
    rt.jump(nxt.arrive + timedelta(minutes=5))
    pos, upcoming = rt.position(), next(s for s in rt.current.stops if not s.visited)
    say(f"\n[{hm(rt.now)} 장면 B · {rt.places[nxt.place_id].name} 방문 중] {rt.places[upcoming.place_id].name} 가는 길 주변 추천(우회 5분 이내)")
    along, warnings = rt.engine.corridor_for(rt.snapshot(), pos.point, rt.places[upcoming.place_id].location, rt.home,
                                             prefs, exclude_ids=[s.place_id for s in rt.current.stops])
    for c in along:
        all_checks += c.checks
        state = SuggestState(now=rt.now, event_id=f"corridor:{c.place_id}", place_id=c.place_id,
                             has_violation=any(k.state == "violated" for k in c.checks),
                             seconds_to_branch=int((pos.depart_at - rt.now).total_seconds()))
        for label, extra in (("선제 제안", {}), ("\"추천 그만\" 이후", {"recommendations_stopped": True})):
            d = should_suggest(state.model_copy(update=extra))
            say(f"  {rt.places[c.place_id].name} 우회 +{ceil(c.detour_s / 60)}분 | {check_line(rt, c.checks)}"
                f" → {label}: {'제안' if d.suggest else '제안 안 함'} ({d.reason})")
        if should_suggest(state).suggest:   # 실제로 제안한 것만 수락률 분모에 넣는다
            shown.append((c.origin, False))
    if not along:
        say("  우회 한도 안의 장소 없음")
    if warnings:
        say(f"  경고 {warnings} (우회를 계산하지 못한 장소는 내지 않음)")

    say(f"\n[{hm(rt.now)} 장면 C · {rt.places[nxt.place_id].name} 방문 중] 다음 구간 지연 40분 주입")
    rt.inject_delay(40)
    before = rt.current.return_eta
    drafts = rt.replan("delay")
    show_drafts(rt, "지연", drafts, rt.impact())
    if not drafts and rt.retime():
        say(f"  예상 시각만 갱신: 귀가 {hm(before)}→{hm(rt.current.return_eta)} (일정 v{rt.current.version} 유지)")
    target = next((s for s in rt.current.stops if not s.visited and s.place_id == "fx-gallery"), None)
    if target:
        close = target.depart - timedelta(minutes=30)   # 지연된 도착 기준으로 최대 체류는 못 채우고 최소 체류는 되는 시각
        say(f"  영업시간 주입: {rt.places['fx-gallery'].name} 오늘 {hm(close)} 마감")
        rt.inject_hours("fx-gallery", close)
        drafts = rt.replan("hours")
        show_drafts(rt, "지연 + 영업시간", drafts, rt.impact())
        alike, _ = rt.engine.similar_for(rt.places["fx-gallery"], ["실내", "전시"], rt.snapshot(), rt.position().point,
                                         rt.home, prefs, exclude_ids=[s.place_id for s in rt.current.stops])
        for c in alike:
            all_checks += c.checks
            say(f"  비슷한 곳(실내·전시 유지): {rt.places[c.place_id].name} | 같은 점 {c.same_attrs} | 다른 점 {c.diff_attrs}"
                f" | {check_line(rt, c.checks)}")
        if not alike:
            say("  비슷한 곳(실내·전시 유지): 검색 결과 없음")
        if drafts:
            say(f"  1번 승인 → 일정 v{rt.approve(drafts[0].itinerary).version}")

    say(f"\n[{hm(rt.now)} 장면 E] 복귀")
    visited = [s.place_id for s in rt.current.stops if s.visited]
    back = rt.engine.revert(rt.versions[0], rt.current, visited, rt.places, rt.position(), rt.home, rt.snapshot())
    say("  \"아까 코스로\" → 처음 코스(v1)에서 지난 방문을 빼고 현재 위치·시각에서 재계산")
    show_drafts(rt, "복귀", [back] if back else [])
    say("  승인하지 않음 → 일정 그대로")

    nxt = next((s for s in rt.current.stops if not s.visited), None)
    if nxt:
        rt.jump(nxt.arrive - timedelta(minutes=20))
    v = rt.vehicle()
    say(f"\n[{hm(rt.now)} 장면 D · 주행 중 moving={v.moving}] \"좀 쉬었다 가고 싶어\"")
    drafts = rt.replan("rest")
    show_drafts(rt, "휴식", drafts, rt.impact())
    say("  보류(승인하지 않음) → 일정 그대로")
    rt.jump(rt.current.return_eta)

    for it in rt.versions:
        all_checks += it.checks
    metrics = condition_metrics(all_checks)
    say(f"\n[종료] 최종 일정 v{rt.current.version}: {describe(rt, rt.current)}")
    say(f"[지표] 조건 판정 {metrics.total}건: 충족 {metrics.met}, 위반 {metrics.violated}, 확인 불가 {metrics.unknown}, 해당 없음 {metrics.not_applicable}")
    say(f"  충족률(확인 불가 포함) {metrics.rate_all:.1%} / 충족률(판정 가능 기준) {metrics.rate_decidable:.1%} / 확인 불가율 {metrics.unknown_rate:.1%}")
    say(f"  영상 찜 대체율 {fallback_rate(saved):.0%} · 추천 근거별 수락 {acceptance_by_origin(shown)}")
    result = {"final": rt.current.model_dump(mode="json"), "versions": len(rt.versions),
              "metrics": metrics.model_dump(mode="json"), "runtime": rt}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    run(args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
