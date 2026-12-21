"""연속 주행 시연. 시계를 건너뛰지 않고 차가 도로 좌표선 위를 실제로 달린다.

  python -m travel.drive_demo                      사건 기록을 출력
  python -m travel.drive_demo --trace trace.json   지도에 그릴 궤적·도로 좌표선을 JSON으로 저장
  python -m travel.drive_demo --seed 3 --variation 0.08
  python -m travel.drive_demo --fixture yangpyeong.json  합성 도로로(녹화 전 fixture)

진행자가 주입하는 것은 세상의 변화(비 예보, 앞쪽 도로 정체)뿐이다. 언제 몇 분 늦어지는지, 변경안이 나오는지는
주행과 엔진 판단의 결과다. 장면은 시각이 아니라 주행 상태(첫 도착, 두 번째 출발 등)를 계기로 넣는다.
기본 fixture는 yangpyeong_road.json: 카카오모빌리티 길찾기로 녹화한 실제 도로 좌표선과 예상 교통 속도다
(python -m travel.record_roads로 다시 녹화). 장소 이름·영업시간 등 속성은 팀 제작 더미다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta

from . import agent_tools as tools
from .drive_runtime import DriveRuntime
from .providers import FixtureProviders
from .providers.fixture import FIXTURE_DIR
from .engine import TasteProfile, condition_metrics
from .engine.road import length_m

KIND = {"course": "코스", "reorder": "순서 변경", "trim": "체류 단축", "replace": "장소 대체", "drop": "방문 제외",
        "insert": "추가", "revert": "복귀"}


def day(h: int, m: int = 0) -> datetime:
    return datetime.fromisoformat(f"2026-12-19T{h:02d}:{m:02d}:00+09:00")


def draft_line(d: tools.DraftView) -> str:
    stops = " → ".join(f"{s.name} {s.arrive}" for s in d.course.stops if not s.visited)
    change = "".join([f" 빠짐 {','.join(d.removed)}" if d.removed else "", f" 추가 {','.join(d.added)}" if d.added else ""])
    delta = f"({d.return_delta_min:+d}분)" if d.return_delta_min is not None else ""
    issues = f" | 남는 위반 {len(d.course.issues)}" if any(i.state == "violated" for i in d.course.issues) else ""
    return f"[{KIND.get(d.kind, d.kind)}] {stops} → 귀가 {d.course.return_eta}{delta}{change}{issues}"


def count(rt: DriveRuntime, kind: str) -> int:
    return sum(1 for e in rt.log if e["kind"] == kind)


DEFAULT_FIXTURE = "yangpyeong_road.json" if (FIXTURE_DIR / "yangpyeong_road.json").exists() else "yangpyeong.json"


def run(seed: int = 7, variation: float = 0.05, trace_path: str | None = None, quiet: bool = False,
        fixture: str = DEFAULT_FIXTURE) -> dict:
    say = (lambda *_: None) if quiet else print
    printed = 0

    def flush():
        nonlocal printed
        for e in rt.log[printed:]:
            say(f"  {e['t']:%H:%M} {e['text']}")
            result = e.get("result")
            if result is not None:
                for i, d in enumerate(result.drafts, start=1):
                    say(f"        {i}. {draft_line(d)}")
                for issue in result.issues:
                    say(f"        남는 위반: {issue.key} {issue.reason_code}")
        printed = len(rt.log)

    def accept_first(result: tools.ToolResult) -> str | None:   # 운전자: 첫 번째 안 승인
        return result.drafts[0].draft_id if result.drafts else None

    rt = DriveRuntime(day(10), [
        {"key": "return_by", "value": day(18).isoformat(), "source": "utterance"},
        {"key": "weather", "value": {"avoid": "rain"}, "source": "utterance"},
        {"key": "hours", "value": "open_during_visit", "source": "profile"},
        {"key": "parking", "value": True, "source": "profile"},
    ], FixtureProviders(fixture), variation=variation, seed=seed, decide=accept_first)
    rt.saved = [rt.places["fx-bakery"], rt.places["fx-gallery"]]
    rt.prefs = TasteProfile(category_weights={"전시": 0.8, "빵집": 0.6, "산책": 0.5, "카페": 0.3})
    rt.destination = rt.fx.points["yangpyeong"]

    say(f"[도로] {fixture} · {'실제 도로 녹화(카카오모빌리티)' if rt.fx.road_source == 'recorded' else '합성 좌표선(실제 도로 아님)'}")
    say(f"[10:00 집] 조건 18:00 귀가 · 비 피하기 · 영업 중 · 주차 | 주행 속도 흔들림 ±{variation:.0%} (시드 {seed})")
    rec = tools.recommend_places(rt, limit=5)
    for c in rec.candidates:
        say(f"  추천 {c.rank}. {c.name} " + (f"{c.drive_min}분" if c.drive_min is not None else "이동시간 확인 불가"))
    picks = ["fx-bakery", "fx-gallery", "fx-riverwalk"]   # 운전자가 고른 순서
    course = tools.build_course(rt, picks, keep_order=True)
    say(f"  코스 요청: {draft_line(course.drafts[0])}")
    rt.confirm(course.drafts[0].draft_id)
    flush()

    # 장면 A: 첫 방문지에 도착하면 비 예보가 바뀐다
    rt.run_until(day(20), stop=lambda r: count(r, "arrived") >= 1)
    flush()
    say("\n[장면 A] 방문 중 예보 변경")
    rt.inject_rain(day(13), day(16), 80)
    flush()

    # 장면 C': 두 번째 방문지를 떠난 뒤 앞쪽 도로가 막힌다. 지연은 주입하지 않고 주행에서 감지된다
    rt.run_until(day(20), stop=lambda r: count(r, "depart") >= 3)
    rt.advance(5 * 60)
    flush()
    say("\n[장면 C] 앞쪽 도로 정체 (지연 분은 넣지 않음)")
    ahead_km = min(10.0, (rt.sim.remaining_m() or 0) / 2000)
    if rt.ahead_point(ahead_km):
        rt.inject_congestion(rt.ahead_point(ahead_km), 4000, 12, "사고 처리")
    rt.run_until(day(20), stop=lambda r: count(r, "delay_detected") >= 1 or count(r, "arrived") >= 3)
    flush()

    # 장면 D: 주행 중 "좀 쉬었다 가고 싶어"
    rt.run_until(day(20), stop=lambda r: r.sim.mode == "driving")
    say("\n[장면 D] 주행 중 휴식 요청")
    rest = tools.propose_change(rt, "rest")
    for i, d in enumerate(rest.drafts, start=1):
        say(f"        {i}. {draft_line(d)}")
    if not rest.drafts:
        say(f"        변경안 없음({rest.status})")
    rt.decline_all()
    say("        보류(승인하지 않음)")

    rt.run_until(day(22))
    flush()

    final = rt.current
    checks = [c for v in rt.versions for c in v.checks]
    metrics = condition_metrics(checks)
    home = next((e for e in rt.log if e["kind"] == "home"), None)
    say(f"\n[종료] 일정 v{final.version} | 실제 귀가 {home['t']:%H:%M} · 주행 {home['odometer_km']}km" if home else "\n[종료] 귀가 전")
    say(f"  감시 {len(rt.trace)}회 · 지연 감지 {count(rt, 'delay_detected')}회 · 경로 변경 {count(rt, 'reroute')}회"
        f" · 조건 충족률(판정 가능 기준) {metrics.rate_decidable:.1%}")
    if trace_path:
        export(rt, trace_path)
        say(f"  궤적 저장: {trace_path}")
    return {"runtime": rt, "home_at": home["t"] if home else None, "versions": final.version,
            "delays": count(rt, "delay_detected"), "reroutes": count(rt, "reroute")}


def trace_data(rt: DriveRuntime) -> dict:
    """지도에 그릴 수 있는 형태: 궤적, 달린 도로선, 방문지, 정체 구역, 사건. 앱 지도도 이 형식을 받으면 된다."""
    name = lambda k: "집" if k == "home" else rt.places[k].name
    injected = [e["t"] for e in rt.log if e["kind"] == "inject" and "정체" in e["text"] and "해소" not in e["text"]]
    return {
        "road_source": rt.fx.road_source,
        "track": [{"t": f.t.isoformat(), "lat": f.lat, "lng": f.lng, "speed_kmh": f.speed_kmh,
                   "heading": f.heading, "moving": f.moving} for f in rt.track],
        "paths": [{"t": p["t"].isoformat(), "target": p["target"], "target_name": name(p["target"]),
                   "rerouted": p["rerouted"], "points": p["points"]} for p in rt.paths],
        "stops": [{"place_id": s.place_id, "name": rt.places[s.place_id].name, "visited": s.visited,
                   "arrive": s.arrive.isoformat(), "depart": s.depart.isoformat(),
                   "lat": rt.places[s.place_id].location.lat, "lng": rt.places[s.place_id].location.lng}
                  for s in rt.current.stops],
        "home": rt.home.model_dump(),
        "congestions": [{**c.model_dump(), "since": injected[i].isoformat() if i < len(injected) else None}
                        for i, c in enumerate(rt.fx.congestions)],
        "events": [{"t": e["t"].isoformat(), "kind": e["kind"], "text": e["text"]} for e in rt.log],
    }


def export(rt: DriveRuntime, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(trace_data(rt), f, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--variation", type=float, default=0.05)
    parser.add_argument("--trace")
    parser.add_argument("--fixture", default=DEFAULT_FIXTURE)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    run(args.seed, args.variation, args.trace, fixture=args.fixture)
    return 0


if __name__ == "__main__":
    sys.exit(main())
