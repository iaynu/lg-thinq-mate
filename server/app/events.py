"""WS 이벤트 발행. 세션마다 seq를 하나씩 올리고, 접속 중인 구독자 큐와 최근 기록에 넣는다.

녹화 재생(app/ws.py)과 실제 발행이 같은 seq를 쓰므로 한 세션의 순번은 섞이지 않는다.
"""

import asyncio
from collections import defaultdict, deque
from threading import RLock
from typing import Any, Deque, Dict, List, Optional, Set

from pydantic import TypeAdapter

from schemas import CONTRACT_VERSION, WsEvent

ws_event = TypeAdapter(WsEvent)
HISTORY = 500  # 세션별 최근 이벤트. 재연결 복구와 테스트 확인용


class EventBus:
    def __init__(self) -> None:
        self._lock = RLock()
        self.clear()

    def clear(self) -> None:
        self._seq: Dict[str, int] = defaultdict(int)
        self._history: Dict[str, Deque[Any]] = defaultdict(lambda: deque(maxlen=HISTORY))
        self._subscribers: Dict[str, Set[asyncio.Queue]] = defaultdict(set)

    def build(self, session_id: str, raw: Dict[str, Any]):
        """raw(type, data, request_id)에 session_id·seq·contract_version을 붙여 검증한다."""
        with self._lock:
            self._seq[session_id] += 1
            return ws_event.validate_python(
                {
                    **raw,
                    "session_id": session_id,
                    "seq": self._seq[session_id],
                    "contract_version": CONTRACT_VERSION,
                }
            )

    def publish(self, session_id: str, type_: str, data: Any, request_id: Optional[str] = None):
        with self._lock:
            event = self.build(
                session_id,
                {"type": type_, "data": data, "request_id": request_id},
            )
            self._history[session_id].append(event)
            for queue in self._subscribers[session_id]:
                queue.put_nowait(event)
            return event

    def last_seq(self, session_id: str) -> int:
        """이 세션에 마지막으로 낸 이벤트의 seq(아직 없으면 0). 읽기만 한다(세션 칸을 만들지 않는다)."""
        with self._lock:
            return self._seq.get(session_id, 0)

    def history(self, session_id: str) -> List[Any]:
        with self._lock:
            return list(self._history[session_id])

    def subscribe(self, session_id: str) -> "asyncio.Queue":
        queue: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subscribers[session_id].add(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: "asyncio.Queue") -> None:
        with self._lock:
            self._subscribers[session_id].discard(queue)


bus = EventBus()
