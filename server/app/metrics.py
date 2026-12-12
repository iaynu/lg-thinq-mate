"""MetricEvent 메모리 저장소. 서버를 다시 시작하면 비워진다."""

from collections import deque
from typing import Deque, List

from schemas import MetricEvent

MAX_EVENTS = 10000  # 오래 켜 둔 서버의 메모리가 계속 늘지 않게 한다


class MetricStore:
    def __init__(self) -> None:
        self._events: Deque[MetricEvent] = deque(maxlen=MAX_EVENTS)

    def add(self, event: MetricEvent) -> None:
        self._events.append(event)

    def all(self) -> List[MetricEvent]:
        return list(self._events)

    def clear(self) -> None:
        self._events.clear()


store = MetricStore()
