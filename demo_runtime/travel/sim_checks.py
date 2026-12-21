"""주행 시뮬레이션 불변식 검사. 콘솔은 화면에 띄우고, 무작위 시험(test_sim_audit)은 오류가 없는지 확인한다.

오류(error)는 엔진·런타임 결함이고, 경고(warn)는 외부 조회 실패처럼 결함은 아니지만 사람이 봐야 하는 것이다.
"""
from __future__ import annotations

from datetime import timedelta

from .engine.conditions import haversine_m

MAX_KMH = 200          # 이보다 빠르게 움직였으면 위치가 튄 것
LATE_WARN_MIN = 15     # 확정 일정보다 이만큼 늦게 도착하면 알린다


def audit(rt) -> list[dict]:
    out: list[dict] = []

    def add(level: str, code: str, text: str, t=None) -> None:
        out.append({"level": level, "code": code, "text": text, "t": t.isoformat() if t else None})

    # 1. 버전: 1부터 하나씩 늘고, 마지막만 확정이다
    for i, v in enumerate(rt.versions, start=1):
        if v.version != i:
            add("error", "version_order", f"버전 번호가 {i} 자리에 v{v.version}")
        last = i == len(rt.versions)
        if (v.status == "confirmed") != last:
            add("error", "version_status", f"v{v.version} 상태가 {v.status}")

    cur = rt.current
    if cur is not None:
        stops = cur.stops
        # 2. 방문 완료는 앞에서부터 이어진다
        seen_open = False
        for s in stops:
            if not s.visited:
                seen_open = True
            elif seen_open:
                add("error", "visited_order", f"{_name(rt, s.place_id)}: 안 간 곳 뒤에 방문 완료가 있음")
        # 3. 시각 순서와 0분 구간
        for s in stops:
            if s.depart < s.arrive:
                add("error", "dwell_negative", f"{_name(rt, s.place_id)}: 출발이 도착보다 이름")
        for a, b in zip(stops, stops[1:]):
            if a.place_id != b.place_id and b.arrive <= a.depart and not b.visited:
                add("error", "zero_leg", f"{_name(rt, a.place_id)} → {_name(rt, b.place_id)} 이동이 0분 이하")
        if stops and cur.return_eta is not None and cur.return_eta <= stops[-1].depart:
            add("error", "zero_leg", f"{_name(rt, stops[-1].place_id)} → 집 이동이 0분 이하")
        if cur.return_eta is None:
            add("warn", "eta_unknown", "예상 귀가를 계산하지 못함(경로 조회 실패)")
        elif not rt._home() and cur.return_eta < rt.now - timedelta(minutes=1):
            add("error", "eta_past", f"예상 귀가 {cur.return_eta:%H:%M}가 지금({rt.now:%H:%M})보다 이름")
        for s in stops:
            if s.visited and s.arrive > rt.now + timedelta(seconds=1):
                add("error", "visit_future", f"{_name(rt, s.place_id)}: 아직 오지 않은 시각에 방문 완료")

    # 4. 궤적: 순간 이동이 없어야 한다
    for p, q in zip(rt.track, rt.track[1:]):
        dt = (q.t - p.t).total_seconds()
        d = haversine_m(p, q)
        if (dt <= 0 and d > 30) or (dt > 0 and d / dt * 3.6 > MAX_KMH):
            add("error", "gps_jump", f"{q.t:%H:%M:%S} 위치가 {d:.0f}m 튐({dt:.0f}초)", q.t)

    # 5. 사건 기록에서 보이는 것
    for e in rt.log:
        if e["kind"] == "route_fail":
            add("warn", "route_fail", e["text"], e["t"])
        elif e["kind"] == "unverified":
            add("warn", "unverified", e["text"], e["t"])
        elif e["kind"] == "arrived" and (e.get("late_min") or 0) >= LATE_WARN_MIN:
            add("info", "late_arrival", e["text"], e["t"])
        elif e["kind"] == "error":
            add("error", "exception", e["text"], e["t"])
    return out


def _name(rt, place_id: str) -> str:
    place = rt.places.get(place_id)
    return place.name if place and place.name else place_id
