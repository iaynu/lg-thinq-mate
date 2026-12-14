"""서버의 시각 출처. 다른 파일은 datetime.now()를 부르지 않고 now()만 쓴다.

M5의 clock.now()를 그대로 부른다. STUB_MODE에 따라 stub이나 진짜 M5가 된다.

예외(dev-a-rules 5번): 구간 길이(지연) 측정에는 단조 시계 monotonic()·elapsed_ms()를 쓴다.
이 값은 길이를 재는 데만 쓰고 시각으로 저장하거나 판단에 쓰지 않는다(가상 시계와 무관하다).
"""

import time
from datetime import datetime
from typing import Optional

import stubs


def now() -> datetime:
    return stubs.load("m5").clock.now()


def trip_now(trip_id: Optional[str]) -> datetime:
    """이 여행을 판단하는 시각. 말한 시각의 오전·오후를 정할 때만 쓰고 기록에는 now()를 쓴다.
    여행별 시각이 없는 M5(stub)면 now()와 같다."""
    read = getattr(stubs.load("m5").clock, "trip_now", None)
    return now() if read is None else read(trip_id)


def monotonic() -> float:
    """길이 측정 전용 단조 시계(초). 두 값의 차이만 의미가 있다."""
    return time.perf_counter()


def elapsed_ms(start: float, end: Optional[float] = None) -> int:
    """start(monotonic 값)부터 end(없으면 지금)까지의 길이(ms)."""
    return int(round(((monotonic() if end is None else end) - start) * 1000))
