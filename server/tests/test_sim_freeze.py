"""시연 시계 고정 스위치(TRAVEL_SIM_FREEZE, 시연 전용, 기본 꺼짐, travel/context.sim_from_env).

켜면 시연 시계가 TRAVEL_SIM_START 시각에 멈춘다(코스를 만든 뒤 몇 초 만에 귀가 예정이 15:37 → 15:38로 바뀌는 것을 막는다).
꺼져 있으면 예전처럼 1배속으로 흐른다. 실제 시각은 가짜 시계로 옮겨 잠자지 않는다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from travel import context
from travel.engine import SimClock

KST = timezone(timedelta(hours=9))
START = datetime(2026, 12, 19, 10, 30, tzinfo=KST)


class FakeReal:
    """SimClock에 넣는 실제 시각. tick으로 흐르게 한다."""

    def __init__(self):
        self.value = datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def tick(self, **delta):
        self.value += timedelta(**delta)


@pytest.fixture
def real(monkeypatch):
    """sim_from_env가 만드는 시연 시계에 가짜 실제 시각을 넣는다(다른 인자는 그대로)."""
    fake = FakeReal()
    monkeypatch.setattr(context, "SimClock", lambda start, speed: SimClock(start, speed=speed, real_now=fake))
    monkeypatch.setenv(context.SIM_START_ENV, START.isoformat())
    return fake


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", "on", "2", "11"])
def test_off_keeps_the_clock_running_as_before(monkeypatch, real, value):
    if value is None:
        monkeypatch.delenv(context.SIM_FREEZE_ENV, raising=False)
    else:
        monkeypatch.setenv(context.SIM_FREEZE_ENV, value)
    sim = context.sim_from_env()
    assert (sim.paused, sim.speed, sim.now().sim) == (False, 1.0, START)
    real.tick(seconds=40)
    assert sim.now().sim == START + timedelta(seconds=40)  # 예전 동작: 1배속으로 흐른다


@pytest.mark.parametrize("value", ["1", " 1 "])
def test_on_stops_the_clock_at_the_start(monkeypatch, real, value):
    monkeypatch.setenv(context.SIM_FREEZE_ENV, value)
    sim = context.sim_from_env()
    assert sim.paused and sim.now().sim == START
    real.tick(seconds=40)
    assert sim.now().sim == START
    real.tick(hours=3)
    assert sim.now().sim == START


def test_on_holds_the_trip_clock_across_reads(monkeypatch, real):
    """여행 문맥의 판단 시각(엔진이 귀가 예정을 계산하는 기준)이 실제 시각이 흘러도 그대로다."""
    monkeypatch.setenv(context.SIM_FREEZE_ENV, "1")
    contexts = context.TripContexts()
    assert contexts.now("t-freeze") == START  # 문맥을 만들기 전
    ctx = contexts.get("t-freeze")
    assert ctx.now() == (START, "sim") and ctx.trip_date == START.date()
    real.tick(seconds=5)
    assert ctx.now() == (START, "sim") and contexts.now("t-freeze") == START
    real.tick(minutes=30)
    assert contexts.now("t-freeze") == START


def test_off_trip_clock_still_runs(monkeypatch, real):
    monkeypatch.delenv(context.SIM_FREEZE_ENV, raising=False)
    ctx = context.TripContexts().get("t-run")
    real.tick(minutes=1)
    assert ctx.now() == (START + timedelta(minutes=1), "sim")


def test_freeze_without_a_start_does_nothing(monkeypatch):
    """시작 시각이 없으면 시연 시계가 없다(실제 시각). 스위치만으로는 시계를 만들지 않는다."""
    monkeypatch.delenv(context.SIM_START_ENV, raising=False)
    monkeypatch.setenv(context.SIM_FREEZE_ENV, "1")
    assert context.sim_from_env() is None


def test_bad_start_is_still_an_error_when_frozen(monkeypatch):
    monkeypatch.setenv(context.SIM_START_ENV, "2026-12-19T10:30")  # 시간대 없음
    monkeypatch.setenv(context.SIM_FREEZE_ENV, "1")
    with pytest.raises(context.ApiError):
        context.sim_from_env()
