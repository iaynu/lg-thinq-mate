"""M5 시뮬레이션 시계. 시연 시각(sim)과 실제 시각(real)을 함께 돌려준다(R-10).

상태를 가지는 런타임 부품이다. 실행·보관은 M6 프로세스 안 단일 인스턴스(K-01).
실제 시각 함수는 주입받아 테스트에서 고정할 수 있다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from .schemas import SimTime


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SimClock:
    def __init__(self, sim_start: datetime, speed: float = 30.0, real_now: Callable[[], datetime] = _utc_now):
        if sim_start.tzinfo is None:
            raise ValueError("sim_start에 시간대가 필요합니다")
        if speed <= 0:
            raise ValueError("speed는 0보다 커야 합니다")
        self._real_now = real_now
        self._anchor_real, self._anchor_sim = real_now(), sim_start
        self._speed, self._paused = speed, False

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def paused(self) -> bool:
        return self._paused

    def _sim_at(self, real: datetime) -> datetime:
        if self._paused:
            return self._anchor_sim
        return self._anchor_sim + (real - self._anchor_real) * self._speed

    def now(self) -> SimTime:
        real = self._real_now()
        return SimTime(sim=self._sim_at(real), real=real, basis_clock="sim")

    def _reanchor(self) -> None:
        real = self._real_now()
        self._anchor_sim, self._anchor_real = self._sim_at(real), real

    def pause(self) -> None:
        """입력 중 정지 등. 시연 시각이 멈춘다."""
        self._reanchor()
        self._paused = True

    def resume(self) -> None:
        self._anchor_real = self._real_now()
        self._paused = False

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError("speed는 0보다 커야 합니다")
        self._reanchor()
        self._speed = speed

    def jump(self, sim: datetime) -> None:
        """시작 상태 복원·장면 바로가기. 시연 시각만 옮긴다."""
        if sim.tzinfo is None:
            raise ValueError("sim에 시간대가 필요합니다")
        self._anchor_sim, self._anchor_real = sim, self._real_now()

    def advance(self, minutes: float) -> None:
        """시연 조작판 '시간 앞으로'."""
        self._reanchor()
        self._anchor_sim += timedelta(minutes=minutes)
