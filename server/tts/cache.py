"""만든 소리의 메모리 캐시(디스크에 쓰지 않는다). 바이트 크기 상한을 넘으면 가장 오래 안 쓴 것부터 버린다(LRU).
키는 speech_id이고 값은 소리 바이트뿐이다. 문장 글은 여기에 두지 않는다."""

import threading
from collections import OrderedDict
from typing import Optional


class SpeechCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, bytes]" = OrderedDict()
        self._size = 0

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._size = 0

    def get(self, speech_id: str) -> Optional[bytes]:
        with self._lock:
            audio = self._items.get(speech_id)
            if audio is not None:
                self._items.move_to_end(speech_id)
            return audio

    def __contains__(self, speech_id: str) -> bool:
        with self._lock:
            return speech_id in self._items

    def put(self, speech_id: str, audio: bytes, limit_bytes: int) -> bool:
        """넣고 상한에 맞춰 오래된 것을 버린다. 소리 하나가 상한보다 크면 넣지 않는다(False)."""
        if len(audio) > limit_bytes:
            return False
        with self._lock:
            old = self._items.pop(speech_id, None)
            if old is not None:
                self._size -= len(old)
            self._items[speech_id] = audio
            self._size += len(audio)
            while self._size > limit_bytes:
                _, dropped = self._items.popitem(last=False)
                self._size -= len(dropped)
            return True

    @property
    def size(self) -> int:
        with self._lock:
            return self._size

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
