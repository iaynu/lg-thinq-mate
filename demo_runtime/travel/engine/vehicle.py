"""M5 가상 GPS. 경로 좌표를 일정 속도로 따라가고 방문지에서 정차한다.

위치는 시각의 순수 함수다(같은 경로·출발·정차·시각이면 같은 위치). 런타임은 시계의
now()로 이 함수를 불러 vehicle 스트림을 만든다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import atan2, cos, degrees, radians, sin

from .conditions import haversine_m
from .schemas import GeoPoint, VehicleState


@dataclass(frozen=True)
class TrackStop:
    progress_m: float   # 경로 시작부터의 거리
    dwell_s: float


class Track:
    def __init__(self, points: list[GeoPoint]):
        if len(points) < 2:
            raise ValueError("경로에는 점이 2개 이상 필요합니다")
        self.points = points
        self.cumulative = [0.0]
        for a, b in zip(points, points[1:]):
            self.cumulative.append(self.cumulative[-1] + haversine_m(a, b))
        self.length_m = self.cumulative[-1]

    def locate(self, progress_m: float) -> tuple[GeoPoint, float]:
        """경로상 거리의 좌표와 진행 방위각."""
        d = min(max(progress_m, 0.0), self.length_m)
        for i in range(len(self.points) - 1):
            a, b = self.points[i], self.points[i + 1]
            start, end = self.cumulative[i], self.cumulative[i + 1]
            if d <= end or i == len(self.points) - 2:
                t = 0.0 if end == start else (d - start) / (end - start)
                return GeoPoint(lat=a.lat + (b.lat - a.lat) * t, lng=a.lng + (b.lng - a.lng) * t), _bearing(a, b)
        raise AssertionError("unreachable")

    def progress_of(self, point: GeoPoint) -> float:
        """경로 꼭짓점 중 가장 가까운 점의 진행 거리. 방문지 정차 위치 지정용."""
        i = min(range(len(self.points)), key=lambda k: haversine_m(self.points[k], point))
        return self.cumulative[i]


def _bearing(a: GeoPoint, b: GeoPoint) -> float:
    la, lb, dl = radians(a.lat), radians(b.lat), radians(b.lng - a.lng)
    x = sin(dl) * cos(lb)
    y = cos(la) * sin(lb) - sin(la) * cos(lb) * cos(dl)
    return (degrees(atan2(x, y)) + 360) % 360


def vehicle_state(track: Track, departed_at: datetime, speed_kmh: float, t: datetime,
                  stops: list[TrackStop] = ()) -> VehicleState:
    if speed_kmh <= 0:
        raise ValueError("speed_kmh는 0보다 커야 합니다")
    v = speed_kmh / 3.6
    remaining = (t - departed_at).total_seconds()
    pos, moving = 0.0, False
    if remaining > 0:
        moving = None
        for stop in sorted(stops, key=lambda s: s.progress_m):
            target = min(max(stop.progress_m, pos), track.length_m)
            drive = (target - pos) / v
            if remaining < drive:
                pos, moving = pos + remaining * v, True
                break
            remaining -= drive
            pos = target
            if remaining < stop.dwell_s:
                moving = False   # 방문 중 정차
                break
            remaining -= stop.dwell_s
        if moving is None:
            drive = (track.length_m - pos) / v
            if remaining < drive:
                pos, moving = pos + remaining * v, True
            else:
                pos, moving = track.length_m, False   # 도착
    point, heading = track.locate(pos)
    return VehicleState(lat=point.lat, lng=point.lng, heading=round(heading, 1),
                        progress=0.0 if track.length_m == 0 else pos / track.length_m, progress_m=round(pos, 1),
                        moving=moving, speed_kmh=speed_kmh if moving else 0.0, t_sim=t)


def vehicle_on_itinerary(itinerary, locations: dict[str, GeoPoint], origin: GeoPoint, home: GeoPoint,
                         depart_at: datetime, t: datetime) -> VehicleState:
    """확정 일정의 도착·출발 시각을 그대로 따르는 차량 위치. 일정과 지도 위치가 한 출처를 쓴다."""
    segments, point, clock = [], origin, depart_at   # (시작, 끝, 출발점, 도착점)
    for stop in itinerary.stops:
        here = locations[stop.place_id]
        segments.append((clock, stop.arrive, point, here))
        segments.append((stop.arrive, stop.depart, here, here))
        point, clock = here, stop.depart
    if itinerary.return_eta is not None:
        segments.append((clock, itinerary.return_eta, point, home))
    lengths = [haversine_m(a, b) for _, _, a, b in segments]
    total, done = sum(lengths), 0.0
    at, heading, moving, speed = origin, 0.0, False, 0.0
    for (start, end, a, b), length in zip(segments, lengths):
        if length:
            heading = _bearing(a, b)
        if t >= end:
            done, at = done + length, b
            continue
        if t >= start:   # 구간 시작 시각부터 그 구간에 있다(출발 순간은 주행)
            f = (t - start).total_seconds() / (end - start).total_seconds()
            at = GeoPoint(lat=a.lat + (b.lat - a.lat) * f, lng=a.lng + (b.lng - a.lng) * f)
            done += length * f
            moving = length > 0
            speed = length / (end - start).total_seconds() * 3.6 if moving else 0.0
        break
    return VehicleState(lat=at.lat, lng=at.lng, heading=round(heading, 1), progress=done / total if total else 0.0,
                        progress_m=round(done, 1), moving=moving, speed_kmh=round(speed, 1), t_sim=t)
