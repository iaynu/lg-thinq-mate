"""개발 C 어댑터의 계약 1.5.1 맞춤: similar·route 인자. 외부 연결은 없다."""

import inspect
import itertools
from datetime import datetime

import pytest

import schemas as s
import stubs
from app.core import apply_patch
from app.errors import ApiError
from stubs import m4 as stub_m4
from stubs import m5 as stub_m5
from travel.context import KST

_ids = itertools.count(1)


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


@pytest.fixture(autouse=True)
def real_engine(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00:00+09:00")


def planner():
    return stubs.load("m5")


def new_trip_id():
    return "c151-%d" % next(_ids)


def said(now, **values):
    """서버가 저장하는 모양의 원장: apply_patch가 now 기준으로 due_at을 정한다."""
    sets = [s.TripConditionInput(key=k, value=v, scope="trip", source="utterance") for k, v in values.items()]
    empty = s.ConditionLedger(trip_id=new_trip_id(), version=1, conditions=[])
    return apply_patch(empty, sets, [], now)


# --- 3. 인자 모양 -------------------------------------------------------------------


@pytest.mark.parametrize("slot, name, stub", [("m4", "similar", stub_m4), ("m5", "route", stub_m5)])
def test_signature_matches_the_stub(slot, name, stub):
    real = getattr(stubs.load(slot), name)
    assert list(inspect.signature(real).parameters) == list(inspect.signature(getattr(stub, name)).parameters)


@pytest.mark.parametrize("call", [
    lambda ledger: stubs.load("m4").similar(None, [], ledger), lambda ledger: planner().route(None, ledger),
])
def test_unconnected_functions_still_fail_clearly(call):
    with pytest.raises(ApiError) as failed:
        call(said(at(19, 10)))
    assert failed.value.code == s.ErrorCode.INVALID_STATE
    assert "원장" not in failed.value.message and "여행 ID" not in failed.value.message
