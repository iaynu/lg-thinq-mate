"""stub 시그니처(4-5 모듈 표), STUB_MODE 전환, stub 반환값 계약 테스트."""

import asyncio
import inspect
import sys
from datetime import timedelta
from types import SimpleNamespace
from typing import List

import pytest
from pydantic import TypeAdapter

import schemas as s
import stubs
from app import clock
from app.fixtures import load

# 4-5 모듈 표의 이름과 인자 순서
SIGNATURES = {
    "m2": {"understand": ["text", "ctx"], "render": ["template_id", "values"]},
    "m3": {"analyze": ["content_id"]},
    "m4": {
        "recommend": ["snapshot", "saved", "prefs"],
        "check": ["target", "snapshot"],
        "similar": ["place", "keep_attrs", "snapshot"],  # 1.5.1: snapshot(개발 C C-7)
        "should_suggest": ["state"],
    },
    "m5": {
        "plan": ["stops", "snapshot"],
        "route": ["itinerary", "snapshot"],  # 1.5.1: snapshot(개발 C C-7)
        "replan": ["event", "itinerary", "snapshot"],
        "resolve_destination": ["trip_id", "query", "place_id"],
        "vehicle_stream": [],
    },
    "m7": {
        "search_places": ["query", "area"],
        "route_matrix": ["points"],
        "weather": ["area", "t"],
        "preloaded": ["video_id"],
    },
}


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "1")  # stub 계약을 본다(기본값은 M2가 진짜)


@pytest.mark.parametrize(
    "module,name,params",
    [(m, n, p) for m, functions in SIGNATURES.items() for n, p in functions.items()],
)
def test_signature(module, name, params):
    function = getattr(stubs.load(module), name)
    # 표의 인자(위치 인자) 순서를 본다. 기본값이 있는 키워드 전용 인자(예: 1.6.7 recommend의 include_place_ids)는 표 밖의 선택 인자다
    shown = [n for n, p in inspect.signature(function).parameters.items()
             if not (p.kind is p.KEYWORD_ONLY and p.default is not p.empty)]
    assert shown == params


def test_clock_signature():
    assert not inspect.signature(stubs.load("m5").clock.now).parameters


def valid(kind, value):
    TypeAdapter(kind).validate_python(value)


def test_stub_results_match_schema():
    m2, m3, m4, m5, m7 = (stubs.load(n) for n in ("m2", "m3", "m4", "m5", "m7"))
    ledger = load("ledger", s.ConditionLedger, version=4)
    place = load("place", s.ExtractedPlace)
    itinerary = load("itinerary", s.Itinerary)

    assert m2.understand("추천해 줘", s.UnderstandContext(session_id="s1")).source == "rule"
    valid(s.Intent, m2.understand("추천해 줘", s.UnderstandContext(session_id="s1")))
    assert isinstance(m2.render("stub.recommend", {}), str)
    [analyzed] = asyncio.run(m3.analyze("content-9"))
    assert analyzed.content_ids == ["content-9"]

    candidates = m4.recommend(ledger, [place], [])
    valid(List[s.Candidate], candidates)
    assert 0 < len(candidates) <= 5
    valid(List[s.ConditionCheck], m4.check(itinerary, ledger))
    valid(List[s.Candidate], m4.similar(place, ["조용함"], ledger))
    assert m4.should_suggest({}) is False

    assert m5.plan(["stub-place-1"], ledger).condition_version == 4
    assert m5.route(itinerary, ledger)["points"]
    draft = m5.replan({"kind": "rain"}, itinerary, ledger)
    assert (draft["proposed"].version, draft["proposed"].status) == (itinerary.version, "draft")
    assert (itinerary.version, itinerary.condition_version) == (1, 1)  # 입력은 바꾸지 않는다

    async def first():
        async for state in m5.vehicle_stream():
            return state

    valid(s.VehicleState, asyncio.run(first()))

    assert m7.search_places("카페", "양평")[0]["place_id"]
    assert len(m7.route_matrix([{"lat": 0, "lng": 0}] * 3)["durations_min"]) == 3
    assert m7.weather("양평", clock.now())["condition"]
    assert m7.preloaded("v1")[0].source == "preloaded"


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, set(stubs.REAL_MODULES) - {"m2"}),  # 기본: 진짜 구현이 있는 m2만 진짜
        ("", set(stubs.REAL_MODULES) - {"m2"}),
        ("1", set(stubs.REAL_MODULES)),
        ("TRUE", set(stubs.REAL_MODULES)),
        ("0", set()),
        ("false", set()),
        ("m4, m5", {"m4", "m5"}),
    ],
)
def test_stub_mode_values(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("STUB_MODE", raising=False)
    else:
        monkeypatch.setenv("STUB_MODE", value)
    assert stubs.stubbed() == expected


def test_default_mode_uses_real_m2_and_stub_rest(monkeypatch):
    monkeypatch.delenv("STUB_MODE", raising=False)
    assert stubs.load("m2").__name__ == "nlu"
    assert stubs.load("m5").__name__ == "stubs.m5"


def test_stub_mode_rejects_unknown_value(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m9")
    with pytest.raises(ValueError):
        stubs.load("m2")


def test_stub_mode_switches_to_real_module(monkeypatch):
    """진짜 구현 자리에 가짜를 끼워 전환을 확인한다. app.clock도 따라 바뀐다."""
    fixed = load("ledger", s.ConditionLedger).conditions[0].updated_at + timedelta(days=1)
    real = SimpleNamespace(clock=SimpleNamespace(now=lambda: fixed))
    monkeypatch.setitem(sys.modules, "planner", real)
    monkeypatch.setenv("STUB_MODE", "0")
    assert stubs.load("m5") is real
    assert clock.now() == fixed
    monkeypatch.setenv("STUB_MODE", "m5")
    assert stubs.load("m5").__name__ == "stubs.m5"


def test_missing_real_module_is_not_silently_stubbed(monkeypatch):
    monkeypatch.setitem(sys.modules, "nlu", None)
    monkeypatch.setenv("STUB_MODE", "0")
    with pytest.raises(ImportError):
        stubs.load("m2")
