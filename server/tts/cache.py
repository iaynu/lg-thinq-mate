"""만든 소리의 메모리 캐시(디스크에 쓰지 않는다). 바이트 크기 상한을 넘으면 가장 오래 안 쓴 것부터 버린다(LRU).
키는 speech_id이고 값은 소리 바이트뿐이다. 문장 글은 여기에 두지 않는다.

미리 만든 고정 소리(서버 시작 때 tts_pregen에서 올린 것, tts/pregen.py)는 LRU와 따로 둔다(pin). 동적 문장이 아무리
많이 만들어져도 밀려나지 않는다. 고정 소리 전체의 크기도 같은 상한(TTS_CACHE_MB)을 따로 넘지 않는다."""

import threading
from collections import OrderedDict
from typing import Dict, Optional


class SpeechCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, bytes]" = OrderedDict()
        self._size = 0
        self._pinned: Dict[str, bytes] = {}
        self._pinned_size = 0

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._size = 0
            self._pinned.clear()
            self._pinned_size = 0

    def get(self, speech_id: str) -> Optional[bytes]:
        with self._lock:
            pinned = self._pinned.get(speech_id)
            if pinned is not None:
                return pinned
            audio = self._items.get(speech_id)
            if audio is not None:
                self._items.move_to_end(speech_id)
            return audio

    def __contains__(self, speech_id: str) -> bool:
        with self._lock:
            return speech_id in self._pinned or speech_id in self._items

    def put(self, speech_id: str, audio: bytes, limit_bytes: int) -> bool:
        """넣고 상한에 맞춰 오래된 것을 버린다. 소리 하나가 상한보다 크면 넣지 않는다(False)."""
        if len(audio) > limit_bytes:
            return False
        with self._lock:
            if speech_id in self._pinned:
                return True  # 고정 소리가 이미 있다(LRU에 두 벌 두지 않는다)
            old = self._items.pop(speech_id, None)
            if old is not None:
                self._size -= len(old)
            self._items[speech_id] = audio
            self._size += len(audio)
            while self._size > limit_bytes:
                _, dropped = self._items.popitem(last=False)
                self._size -= len(dropped)
            return True

    def pin(self, speech_id: str, audio: bytes, limit_bytes: int) -> bool:
        """고정 소리로 넣는다(LRU가 버리지 않는다). 고정 소리 합이 상한을 넘으면 넣지 않는다(False)."""
        with self._lock:
            old = self._pinned.get(speech_id)
            size = self._pinned_size - (len(old) if old is not None else 0) + len(audio)
            if size > limit_bytes:
                return False
            self._pinned[speech_id] = audio
            self._pinned_size = size
            dynamic = self._items.pop(speech_id, None)  # 같은 소리가 LRU에 있었으면 고정 쪽만 둔다
            if dynamic is not None:
                self._size -= len(dynamic)
            return True

    def unpin_all(self) -> None:
        """고정 소리를 모두 뺀다(다시 올리기 전에)."""
        with self._lock:
            self._pinned.clear()
            self._pinned_size = 0

    @property
    def size(self) -> int:
        """LRU 쪽 크기(바이트). 고정 소리는 pinned_size."""
        with self._lock:
            return self._size

    @property
    def pinned_size(self) -> int:
        with self._lock:
            return self._pinned_size

    @property
    def pinned_count(self) -> int:
        with self._lock:
            return len(self._pinned)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items) + len(self._pinned)
