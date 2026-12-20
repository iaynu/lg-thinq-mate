"""시연 설정 값 읽기(TRAVEL_FIXTURE·TRAVEL_SIM_START·TRAVEL_SIM_FREEZE·TRAVEL_DEMO_VIA·TRAVEL_DEMO_FLOW·TRAVEL_LEGS_FALLBACK).

평소에는 os.environ 그대로다. 통합 시연 프로필(TRAVEL_DEMO_SCENARIO=unified, app/scenario.py)에서는 요청마다 "쪽"이 정해진다:
기본(경로 그대로, 216곳) 쪽은 ""이고 os.environ을 읽는다. /spec 쪽은 명세 시연 값을 덧씌운다(overlay).
쪽과 덧씌우기는 contextvars라 그 요청에서 만든 작업(asyncio 작업, 엔진 스레드 풀: app/core.py가 문맥을 넘긴다)에도 이어진다.
- 쪽은 세션·여행·변경안·턴의 주인을 가른다(app/core.py Work): 다른 쪽이 만든 것은 없는 것으로 본다(404, 두 서버와 같은 모양).
- 요청 밖(쪽이 없음)에서 시나리오 값을 읽으면 통합 서버에서는 기록한다(outside_reads). 서버 시작 때 만든 배경 작업이
  기본 값을 잘못 볼 길을 시험으로 막는다(tests/test_unified_profile.py).
"""

import contextvars
import os
from contextlib import contextmanager
from typing import Dict, Iterator, List, Mapping, Optional

_overlay: contextvars.ContextVar = contextvars.ContextVar("travel_demo_overlay", default=None)
_side: contextvars.ContextVar = contextvars.ContextVar("travel_demo_side", default=None)  # None = 요청 밖
_watching = False
outside_reads: List[str] = []


def get(key: str, default: str = "") -> str:
    """덧씌운 값이 있으면 그것(빈 값 = 끔/없음), 없으면 os.environ."""
    if _watching and _side.get() is None:
        outside_reads.append(key)
    values: Optional[Dict[str, str]] = _overlay.get()
    if values is not None and key in values:
        return values[key]
    return os.environ.get(key, default)


def current() -> Optional[Dict[str, str]]:
    return _overlay.get()


def side() -> str:
    """지금 요청의 쪽("" = 기본, "/spec" 등). 요청 밖이거나 통합 서버가 아니면 ""."""
    return _side.get() or ""


def watch_outside(on: bool) -> None:
    """요청 밖 읽기를 기록할지(통합 서버 시작 때 켠다). 켤 때 기록을 비운다."""
    global _watching
    _watching = on
    outside_reads.clear()


@contextmanager
def request_side(name: str, values: Optional[Mapping[str, str]] = None) -> Iterator[None]:
    """요청 하나(또는 서버 시작 점검) 동안 쪽과 덧씌우기를 켠다. values가 없으면 os.environ을 읽는다."""
    side_token = _side.set(name)
    overlay_token = _overlay.set(dict(values) if values is not None else None)
    try:
        yield
    finally:
        _overlay.reset(overlay_token)
        _side.reset(side_token)


@contextmanager
def overlay(values: Mapping[str, str], name: str = "/spec") -> Iterator[None]:
    """덧씌우기와 그 쪽을 함께 켠다(시험 몸체에서 core를 직접 부를 때)."""
    with request_side(name, values):
        yield
