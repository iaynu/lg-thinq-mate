"""개발 C 병합(2026-12-14): 시각 조건의 날짜(due_at)와 도착·귀가 순서 검사의 "지금"은 그 여행을 판단하는 시각
(clock.trip_now, 시연 시계)이다. 기록 시각(updated_at)은 clock.now() 그대로다.
"""

from datetime import datetime

import pytest

import schemas as s
from app import clock
from app.errors import ApiError
from test_time_core import KST, at, ledger_values, now, patch, say, time_intent, world  # noqa: F401 (now: 픽스처)


def ledger_by_key(core, trip):
    return {c.key: c for c in core.get_ledger(trip.id).conditions}


@pytest.fixture
def trip_clock(monkeypatch):
    def set_(hour, minute=0):
        monkeypatch.setattr(clock, "trip_now", lambda _trip_id: at(hour, minute))
    return set_


def test_rest_due_at_uses_trip_clock(now, trip_clock):
    """실제 시각 14:00, 시연 시각 16:00. 도착 15:00은 시연 시각으로 이미 지나 내일 15:00이다."""
    now(14, 0)
    trip_clock(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    arrive = ledger_by_key(core, trip)["arrive_by"]
    assert arrive.due_at == datetime(2026, 12, 16, 15, 0, tzinfo=KST)
    assert arrive.updated_at == at(14, 0)  # 기록은 실제 시각


def test_rest_order_check_uses_trip_clock(now, trip_clock):
    """시연 시각 16:00에 도착 17:00(오늘)·귀가 15:00(내일)은 순서가 맞다. 실제 시각(14:00)으로 정했다면
    귀가가 오늘 15:00이 되어 거절했을 것이다."""
    now(14, 0)
    trip_clock(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "17:00"))
    ledger = patch(core, trip, ("return_by", "15:00"))
    assert {c.key: c.value for c in ledger.conditions} == {"arrive_by": "17:00", "return_by": "15:00"}
    assert ledger_by_key(core, trip)["return_by"].due_at == datetime(2026, 12, 16, 15, 0, tzinfo=KST)


def test_rest_order_violation_by_trip_clock_is_refused(now, trip_clock):
    now(14, 0)
    trip_clock(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "18:00"))
    with pytest.raises(ApiError) as failed:
        patch(core, trip, ("return_by", "17:00"))  # 시연 시각 기준 오늘 17:00 < 오늘 18:00
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR


def test_voice_due_at_uses_trip_clock(now, trip_clock):
    now(14, 0)
    trip_clock(16, 0)
    core, trip = world()
    record = say(core, time_intent("arrive_by", "3:00", "pm"))
    assert record.reply.template_id.startswith("cond.applied")
    assert ledger_values(core, trip)["arrive_by"] == "15:00"
    assert ledger_by_key(core, trip)["arrive_by"].due_at == datetime(2026, 12, 16, 15, 0, tzinfo=KST)


def test_voice_order_check_uses_trip_clock(now, trip_clock):
    now(14, 0)
    trip_clock(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "18:00"))
    record = say(core, time_intent("return_by", "5:00", "pm"))
    assert record.reply.template_id == "cond.time_order"
    assert "return_by" not in ledger_values(core, trip)
