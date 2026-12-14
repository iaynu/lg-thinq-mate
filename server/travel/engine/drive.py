"""M5 주행 시뮬레이터. 도로 좌표선 위를 구간 속도대로 실제로 달려 GPS 점을 만든다.

시각에 맞춰 위치를 끼워 넣지 않는다. 차는 "속도 × 시간"만큼만 나아가고, 정체(속도 제한)가 걸린 구간은
느리게 지난다. 늦어지는 것은 주입한 숫자가 아니라 주행의 결과다.

상태를 가지는 런타임 부품이다(K-01: 코드는 C, 실행·보관은 M6 프로세스). 같은 좌표선·정체·시드면 같은 궤적이 나온다.
엔진은 이 클래스를 모른다. 엔진이 받는 것은 GPS 점(GpsFix)뿐이라, 실제 차량 GPS로 바꿔도 엔진은 그대로다.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Literal, Optional

from pydantic import AwareDatetime, BaseModel

from . import road
from .road import RoadPath, SpeedCap
from .schemas import GeoPoint

Mode = Literal["idle", "driving", "arrived", "dwelling", "ready"]


class GpsFix(BaseModel):
    """앱 지도와 엔진이 받는 위치 한 점."""
    lat: float
    lng: float
    heading: float
    speed_kmh: float
    moving: bool
    t: AwareDatetime


class DriveEvent(BaseModel):
    kind: Literal["arrived", "dwell_done"]
    t: AwareDatetime
    target: Optional[str] = None


class DriveSimulator:
    def __init__(self, start: GeoPoint, t0: datetime, traffic: SpeedCap | None = None,
                 variation: float = 0.0, seed: int = 0):
        """variation: 구간마다 평소 속도에서 ±비율만큼 흔든다(운전 습관·신호). 0이면 좌표선 속도 그대로."""
        self.point, self.t, self.heading = start, t0, 0.0
        self.traffic, self.variation = traffic, variation
        self._rng = random.Random(seed)
        self.mode: Mode = "idle"
        self.target: str | None = None
        self.path: RoadPath | None = None
        self._cum: list[float] = []
        self._noise: list[float] = []
        self.dist = 0.0
        self.dwell_until: datetime | None = None
        self.odometer_m = 0.0

    # ---- 조작 ------------------------------------------------------------------
    def drive(self, target: str, path: RoadPath) -> None:
        """현재 위치에서 시작하는 좌표선을 따라 target으로 간다(출발·경로 재연결 모두 이것)."""
        self.target, self.path, self.dist, self.mode = target, path, 0.0, "driving"
        self._cum = road.cumulative(path)
        self._noise = [1 + self._rng.uniform(-self.variation, self.variation) for _ in path.speeds_kmh]

    def dwell(self, until: datetime) -> None:
        self.mode, self.dwell_until = "dwelling", until

    def park(self) -> None:
        self.mode, self.path, self.target = "idle", None, None

    # ---- 진행 ------------------------------------------------------------------
    def _speed_ms(self, i: int) -> float:
        return road.segment_speed_kmh(self.path, i, self.traffic) * self._noise[i] / 3.6

    def step(self, until: datetime) -> list[DriveEvent]:
        """until까지 진행한다. 도착·체류 끝 같은 사건이 생기면 그 시각에 멈추고 사건을 돌려준다."""
        while self.t < until:
            if self.mode == "driving":
                i = road.segment_at(self._cum, self.dist)
                v = self._speed_ms(i)
                need = (self._cum[i + 1] - self.dist) / v
                avail = (until - self.t).total_seconds()
                if need <= avail:
                    self.odometer_m += self._cum[i + 1] - self.dist
                    self.dist, self.t = self._cum[i + 1], self.t + timedelta(seconds=need)
                    self._place()
                    if self.dist >= self._cum[-1] - 1e-6:
                        self.mode = "arrived"
                        return [DriveEvent(kind="arrived", t=self.t, target=self.target)]
                else:
                    self.odometer_m += v * avail
                    self.dist, self.t = self.dist + v * avail, until
                    self._place()
            elif self.mode == "dwelling" and self.dwell_until is not None and self.dwell_until <= until:
                self.t, self.mode = max(self.t, self.dwell_until), "ready"
                return [DriveEvent(kind="dwell_done", t=self.t, target=self.target)]
            else:
                self.t = until
        return []

    def _place(self) -> None:
        self.point, self.heading = road.locate(self.path, self.dist, self._cum)

    # ---- 관측 ------------------------------------------------------------------
    def fix(self) -> GpsFix:
        moving = self.mode == "driving"
        speed = self._speed_ms(road.segment_at(self._cum, self.dist)) * 3.6 if moving else 0.0
        return GpsFix(lat=self.point.lat, lng=self.point.lng, heading=round(self.heading, 1),
                      speed_kmh=round(speed, 1), moving=moving, t=self.t)

    def remaining_m(self) -> float | None:
        return self._cum[-1] - self.dist if self.mode == "driving" else None
