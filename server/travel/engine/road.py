"""도로 경로 좌표선과 그 위의 위치 계산. 상태가 없는 순수 함수다.

- RoadPath: 길찾기 응답의 도로 좌표선과 구간별 속도(교통 반영). 실제로는 M7이 길찾기 API에서 받아 온다.
- locate / project: 좌표선 위 거리 ↔ 좌표. GPS 점을 좌표선에 맞춰 "얼마나 왔는지"를 구한다.
- travel_seconds: 좌표선의 일부를 지나는 데 걸리는 시간. 정체 구간(Congestion)이 있으면 그만큼 느리게 센다.
거리 계산은 짧은 구간이라 국소 평면 근사를 쓴다.
"""
from __future__ import annotations

from math import atan2, cos, degrees, radians, sin
from typing import Callable, Literal

from pydantic import BaseModel

from .conditions import haversine_m
from .schemas import GeoPoint

SpeedCap = Callable[[GeoPoint], "float | None"]   # 좌표의 최고 속도(km/h). 제한이 없으면 None


class RoadPath(BaseModel):
    points: list[GeoPoint]
    speeds_kmh: list[float]          # 구간 i(points[i] → points[i+1])의 평소 속도. 길이는 len(points) - 1
    source: Literal["provider", "recorded", "synthetic"] = "provider"


class Congestion(BaseModel):
    """시뮬레이션 상황 주입: 이 원 안의 도로는 speed_kmh보다 빨리 달릴 수 없다."""
    center: GeoPoint
    radius_m: float
    speed_kmh: float
    label: str = ""


def cumulative(path: RoadPath) -> list[float]:
    out = [0.0]
    for a, b in zip(path.points, path.points[1:]):
        out.append(out[-1] + haversine_m(a, b))
    return out


def length_m(path: RoadPath) -> float:
    return cumulative(path)[-1]


def bearing(a: GeoPoint, b: GeoPoint) -> float:
    la, lb, dl = radians(a.lat), radians(b.lat), radians(b.lng - a.lng)
    x = sin(dl) * cos(lb)
    y = cos(la) * sin(lb) - sin(la) * cos(lb) * cos(dl)
    return (degrees(atan2(x, y)) + 360) % 360


def segment_at(cum: list[float], dist: float) -> int:
    """거리 dist가 속한 구간 번호."""
    for i in range(len(cum) - 1):
        if dist < cum[i + 1]:
            return i
    return len(cum) - 2


def locate(path: RoadPath, dist: float, cum: list[float] | None = None) -> tuple[GeoPoint, float]:
    """좌표선 시작에서 dist 미터 지점의 좌표와 진행 방위각."""
    cum = cum or cumulative(path)
    d = min(max(dist, 0.0), cum[-1])
    i = segment_at(cum, d)
    a, b = path.points[i], path.points[i + 1]
    span = cum[i + 1] - cum[i]
    t = 0.0 if span == 0 else (d - cum[i]) / span
    return GeoPoint(lat=a.lat + (b.lat - a.lat) * t, lng=a.lng + (b.lng - a.lng) * t), bearing(a, b)


def _xy(p: GeoPoint, ref: GeoPoint) -> tuple[float, float]:
    return (p.lng - ref.lng) * 111_320 * cos(radians(ref.lat)), (p.lat - ref.lat) * 110_540


def project(path: RoadPath, point: GeoPoint, cum: list[float] | None = None) -> tuple[float, float]:
    """GPS 점을 좌표선에 맞춘다. (좌표선 위 거리, 좌표선에서 떨어진 거리) 미터."""
    cum = cum or cumulative(path)
    best = (float("inf"), 0.0)
    for i, (a, b) in enumerate(zip(path.points, path.points[1:])):
        bx, by = _xy(b, a)
        px, py = _xy(point, a)
        span2 = bx * bx + by * by
        t = 0.0 if span2 == 0 else min(max((px * bx + py * by) / span2, 0.0), 1.0)
        off = ((px - bx * t) ** 2 + (py - by * t) ** 2) ** 0.5
        if off < best[0]:
            best = (off, cum[i] + (cum[i + 1] - cum[i]) * t)
    return best[1], best[0]


def _segment_speed(path: RoadPath, i: int, cap: SpeedCap | None) -> float:
    v = path.speeds_kmh[i]
    if cap is not None:
        a, b = path.points[i], path.points[i + 1]
        limit = cap(GeoPoint(lat=(a.lat + b.lat) / 2, lng=(a.lng + b.lng) / 2))
        if limit is not None:
            v = min(v, limit)
    return max(v, 1.0)


def segment_speed_kmh(path: RoadPath, i: int, cap: SpeedCap | None = None) -> float:
    return _segment_speed(path, i, cap)


def travel_seconds(path: RoadPath, from_m: float = 0.0, cap: SpeedCap | None = None,
                   cum: list[float] | None = None) -> float:
    """from_m 지점부터 좌표선 끝까지 걸리는 초. cap이 있으면 정체를 반영한다."""
    cum = cum or cumulative(path)
    total = 0.0
    for i in range(len(path.points) - 1):
        start, end = max(cum[i], from_m), cum[i + 1]
        if end > start:
            total += (end - start) / (_segment_speed(path, i, cap) / 3.6)
    return total


def tail(path: RoadPath, from_m: float, cum: list[float] | None = None) -> RoadPath:
    """from_m 지점부터 끝까지의 좌표선."""
    cum = cum or cumulative(path)
    i = segment_at(cum, from_m)
    here, _ = locate(path, from_m, cum)
    return RoadPath(points=[here, *path.points[i + 1:]], speeds_kmh=path.speeds_kmh[i:], source=path.source)


def join(first: RoadPath, second: RoadPath) -> RoadPath:
    """끝점이 이어지는 두 좌표선을 잇는다."""
    return RoadPath(points=[*first.points, *second.points[1:]], speeds_kmh=[*first.speeds_kmh, *second.speeds_kmh],
                    source=first.source)
