"""서버 TTS 한 번의 흐름과 그 상태(메모리). docs/iaynu/tts-server-design.md.

순서: 꺼짐 → 빈 문장·글자 상한 → 캐시 적중 → 하루 한도(호출 수·글자 수) → 엔진(제한 시간 0.6초) → 캐시에 넣기.
- speech_id는 (엔진, 문장)으로 정해진다(프로세스마다 새 비밀값을 섞은 HMAC). 같은 문장이면 같은 ID라서 고정 대사
  (templates의 닫힌 문장)는 처음 요청 때 한 번 만들고 그 뒤로는 캐시의 ID를 그대로 쓴다. 서버 시작 때 미리 만들지 않는다.
- 제한 시간을 넘기거나 엔진이 실패하거나 한도에 닿으면 speech_id를 주지 않는다(None). 화면은 단말 TTS로 읽는다.
- 문장 글과 만든 소리는 로그·지표에 남기지 않는다. 로그는 이유 코드만. 소리는 메모리 캐시(크기 상한)에만 둔다.
"""

import asyncio
import hashlib
import hmac
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, Optional

from tts import config, engine as tts_engine
from tts.cache import SpeechCache

log = config.log
KST = timezone(timedelta(hours=9))


class TtsService:
    def __init__(self, today: Callable[[], date] = lambda: datetime.now(KST).date()) -> None:
        self._today = today
        self._lock = threading.Lock()
        self.cache = SpeechCache()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._salt = secrets.token_bytes(16)  # 재시작하면 옛 speech_id는 모두 404(캐시도 메모리뿐이다)
            self._day: Optional[date] = None
            self._calls = 0
            self._chars = 0
            self._limit_logged = False
            self.stats: Dict[str, int] = {"made": 0, "hit": 0, "timeout": 0, "failed": 0, "limit": 0, "too_long": 0}
        self.cache.clear()

    def speech_id(self, engine_name: str, text: str) -> str:
        digest = hmac.new(self._salt, (engine_name + "\0" + text).encode("utf-8"), hashlib.sha256).hexdigest()
        return "sp-" + digest[:32]

    def _count(self, key: str) -> None:
        with self._lock:
            self.stats[key] += 1

    # --- 하루 한도 -------------------------------------------------------------------------------

    def _take_daily(self, chars: int) -> Optional[str]:
        """호출 하나를 센다. 한도에 닿았으면 이유(calls·chars)를 돌려주고 세지 않는다."""
        with self._lock:
            today = self._today()
            if today != self._day:
                self._day, self._calls, self._chars, self._limit_logged = today, 0, 0, False
            reason = None
            if self._calls >= config.daily_calls():
                reason = "calls"
            elif self._chars + chars > config.daily_chars():
                reason = "chars"
            if reason is None:
                self._calls += 1
                self._chars += chars
                return None
            first = not self._limit_logged
            self._limit_logged = True
        if first:
            log.warning("TTS 하루 한도(%s)에 닿아 오늘은 만들지 않는다", reason)
        return reason

    # --- 만들기 ----------------------------------------------------------------------------------

    def cached(self, text: str) -> Optional[str]:
        """캐시에 있으면 그 speech_id, 없으면 None. 만들지 않는다(기다릴 수 없는 동기 경로용)."""
        name = config.engine()
        if name is None or not text:
            return None
        speech_id = self.speech_id(name, text)
        if speech_id in self.cache:
            self._count("hit")
            return speech_id
        return None

    async def speech_for(self, text: str, left_s: Optional[float] = None) -> Optional[str]:
        """문장의 speech_id. 캐시에 없으면 만든다(제한 시간 0.6초와 left_s − 0.1초 중 작은 값). 못 만들면 None."""
        name = config.engine()
        if name is None or not text:
            return None
        if len(text) > config.max_chars():
            self._count("too_long")
            return None
        speech_id = self.speech_id(name, text)
        if speech_id in self.cache:
            self._count("hit")
            return speech_id
        limit = config.engine_timeout_s()
        timeout = limit if left_s is None else min(limit, left_s - 0.1)
        if timeout < config.MIN_TIMEOUT_S:
            self._count("timeout")
            return None
        if self._take_daily(len(text)) is not None:
            self._count("limit")
            return None
        try:
            audio = await asyncio.wait_for(tts_engine.make(name).synthesize(text), timeout)
        except asyncio.TimeoutError:
            self._count("timeout")
            log.info("TTS timeout")
            return None
        except tts_engine.TtsEngineError as error:
            self._count("failed")
            log.info("TTS failed: %s", str(error) or "engine")
            return None
        except Exception:  # 예외 메시지에 문장이 실릴지 몰라 버린다
            self._count("failed")
            log.info("TTS failed: engine")
            return None
        if not audio or not self.cache.put(speech_id, bytes(audio), config.cache_bytes()):
            self._count("failed")
            log.info("TTS failed: %s", "empty" if not audio else "too_large")
            return None
        self._count("made")
        return speech_id

    async def warm(self, texts: Iterable[str]) -> None:
        """여러 고정 문장을 함께 만든다(이미 캐시에 있으면 그대로). 첫 요청 때 부른다."""
        await asyncio.gather(*(self.speech_for(text) for text in texts))

    def audio(self, speech_id: str) -> Optional[bytes]:
        """GET /v1/speech/{speech_id}. 꺼져 있거나 캐시에 없으면 None(404)."""
        if config.engine() is None:
            return None
        return self.cache.get(speech_id)
