"""시연 설정 값 읽기(TRAVEL_FIXTURE·TRAVEL_SIM_START·TRAVEL_SIM_FREEZE·TRAVEL_DEMO_VIA·TRAVEL_DEMO_FLOW·TRAVEL_LEGS_FALLBACK).

평소에는 os.environ 그대로다. 통합 시연 프로필(TRAVEL_DEMO_SCENARIO=unified, app/scenario.py)에서는 요청 하나 동안
다른 시나리오의 값을 덧씌울(overlay) 수 있다: 서버 하나가 기본(216곳)과 /spec 아래(명세 시연)를 함께 낸다.
덧씌우기는 contextvars라 그 요청에서 만든 작업(asyncio 작업, 엔진 스레드 풀: app/core.py가 문맥을 넘긴다)에도 이어진다.
"""

import contextvars
import os
from contextlib import contextmanager
from typing import Dict, Iterator, Mapping, Optional

_overlay: contextvars.ContextVar = contextvars.ContextVar("travel_demo_overlay", default=None)


def get(key: str, default: str = "") -> str:
    """덧씌운 값이 있으면 그것(빈 값 = 끔/없음), 없으면 os.environ."""
    values: Optional[Dict[str, str]] = _overlay.get()
    if values is not None and key in values:
        return values[key]
    return os.environ.get(key, default)


def current() -> Optional[Dict[str, str]]:
    return _overlay.get()


@contextmanager
def overlay(values: Mapping[str, str]) -> Iterator[None]:
    token = _overlay.set(dict(values))
    try:
        yield
    finally:
        _overlay.reset(token)
