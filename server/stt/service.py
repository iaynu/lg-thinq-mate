"""서버 STT 한 번의 흐름과 그 상태(메모리). docs/iaynu/stt-server-design.md.

순서: 짧은 녹음(empty) → 세션 빈도 → 하루 한도 → 키 → 소음 게이트(꺼짐) → 엔진.
- 받는 중에 새 녹음이 오면 새것을 받는다. 세션당 동시에 2개까지 받고, 더 오면 가장 오래된 것을 바로 버린다.
  새 녹음이 온 뒤에 끝난 앞의 결과도 버린다(failed, 이유 superseded).
- empty는 세션에서 처음이면 STT_EMPTY, 연속 두 번째부터 STT_USE_TOUCH. ok가 오면 셈을 0으로 되돌린다.
- ok면 받아쓴 글을 stt_id로 60초 동안 메모리에만 두고 턴에 한 번만 잇는다(link).
- 지표 stt_completed 1건. 오디오·받아쓴 글·힌트 이름은 남기지 않는다. 로그는 이유 코드만.
- 자체 제한(빈도·한도·꺼짐)은 PROVIDER_RATE_LIMITED가 아니라 200 + failed + STT_FAILED다.
"""

import asyncio
import logging
import string
import threading
import time
import unicodedata
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Deque, Dict, List, Optional, Tuple

from schemas import MetricEvent, SttResult
from stt import config, engine, hints as hint_rules, messages

log = logging.getLogger("travel_mate.stt")
KST = timezone(timedelta(hours=9))
FORGET_AFTER_S = 600.0  # 만료된 stt_id를 expired로 알려 주려고 ID만 더 둔다(글은 60초에 지운다)


@dataclass
class _Link:
    session_id: str
    text: Optional[str]
    expires: float
    api_ms: Optional[int]
    used: bool = False


@dataclass
class _Flight:
    gen: int
    superseded: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class _Call:
    transcript: Optional[engine.Transcript] = None
    error: Optional[str] = None
    api_ms: Optional[int] = None


def is_blank(text: str) -> bool:
    """비었거나 공백·문장부호·기호뿐인가."""
    return all(ch.isspace() or ch in string.punctuation or unicodedata.category(ch)[0] in "PSZC" for ch in text)


class SttService:
    def __init__(self, hint_places: Callable[[str], List[str]], record: Callable[[MetricEvent], None],
                 monotonic: Callable[[], float] = time.monotonic,
                 today: Callable[[], date] = lambda: datetime.now(KST).date()) -> None:
        self._hint_places = hint_places
        self._record = record
        self._monotonic = monotonic
        self._today = today
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._links: Dict[str, _Link] = {}
            self._recent: Dict[str, Deque[float]] = {}
            self._flights: Dict[str, List[_Flight]] = {}
            self._gen: Dict[str, int] = {}
            self._empty_streak: Dict[str, int] = {}
            self._day: Optional[date] = None
            self._calls = 0
            self._spent = 0.0
            self._limit_logged = False

    # --- 턴과 잇기 ------------------------------------------------------------------------

    def _purge(self, now: float) -> None:
        for stt_id in list(self._links):
            entry = self._links[stt_id]
            if now > entry.expires:
                entry.text = None
                if now > entry.expires + FORGET_AFTER_S:
                    del self._links[stt_id]

    def link(self, session_id: str, stt_id: str) -> Tuple[str, Optional[str], Optional[int]]:
        """(잇기 결과, 받아쓴 글, 엔진 호출 ms). 이을 수 있으면 한 번만 잇고 글을 메모리에서 지운다."""
        with self._lock:
            now = self._monotonic()
            self._purge(now)
            entry = self._links.get(stt_id)
            if entry is None:
                return "missing", None, None
            if entry.session_id != session_id:
                return "foreign", None, entry.api_ms
            if entry.used:
                return "used", None, entry.api_ms
            if entry.text is None:
                return "expired", None, entry.api_ms
            text, entry.text, entry.used = entry.text, None, True
            return "linked", text, entry.api_ms

    # --- 제한 --------------------------------------------------------------------------------

    def _take_rate(self, session_id: str, now: float) -> bool:
        recent = self._recent.setdefault(session_id, deque())
        while recent and now - recent[0] >= 60.0:
            recent.popleft()
        if len(recent) >= config.PER_MINUTE:
            return False
        recent.append(now)
        return True

    def _take_daily(self, estimate_usd: float) -> Optional[str]:
        today = self._today()
        if today != self._day:
            self._day, self._calls, self._spent, self._limit_logged = today, 0, 0.0, False
        reason = None
        if self._calls >= config.daily_calls():
            reason = "calls"
        elif self._spent >= config.daily_budget_usd():
            reason = "budget"
        if reason is not None:
            if not self._limit_logged:
                self._limit_logged = True
                log.warning("STT 하루 한도(%s)에 닿아 오늘은 부르지 않는다", reason)
            return reason
        self._calls += 1
        self._spent += estimate_usd
        return None

    def _settle(self, estimate_usd: float, actual_usd: float) -> None:
        with self._lock:
            self._spent += actual_usd - estimate_usd

    # --- 한 번 받아쓰기 ---------------------------------------------------------------------

    async def transcribe(self, session_id: str, wav: bytes, audio_ms: int, engine_name: str,
                         received_at: float) -> SttResult:
        stt_id = "stt-" + uuid.uuid4().hex
        metric = {"stt_id": stt_id, "engine": engine_name, "audio_ms": audio_ms, "bytes": len(wav),
                  "hint_count": 0, "api_ms": None, "cost_usd": 0.0, "failure": None,
                  "model": config.model() if engine_name == "openai" else "fake"}
        result = await self._run(session_id, wav, audio_ms, engine_name, stt_id, metric)
        metric["status"] = result.status
        metric["server_ms"] = int((self._monotonic() - received_at) * 1000)
        self._record(MetricEvent(
            session_id=session_id, request_id=stt_id, type="stt_completed", input_mode="voice",
            simulated=engine_name == "fake",
            result="ok" if result.status == "ok" else "timeout" if metric["failure"] == "timeout" else "fail",
            t_result=datetime.now(timezone.utc), payload=metric,
        ))
        return result

    def _failed(self, stt_id: str, metric: dict, reason: str) -> SttResult:
        metric["failure"] = reason
        log.info("STT failed: %s", reason)
        return SttResult(status="failed", stt_id=stt_id, error_code="STT_FAILED", say=messages.FAILED_SAY)

    def _empty(self, session_id: str, stt_id: str, metric: dict, reason: Optional[str]) -> SttResult:
        with self._lock:
            streak = self._empty_streak.get(session_id, 0) + 1
            self._empty_streak[session_id] = streak
        metric["failure"] = reason
        if streak == 1:
            return SttResult(status="empty", stt_id=stt_id, error_code="STT_EMPTY", say=messages.EMPTY_SAY)
        return SttResult(status="empty", stt_id=stt_id, error_code="STT_USE_TOUCH", say=messages.USE_TOUCH_SAY)

    async def _run(self, session_id: str, wav: bytes, audio_ms: int, engine_name: str, stt_id: str,
                   metric: dict) -> SttResult:
        if audio_ms < config.MIN_AUDIO_MS:
            return self._empty(session_id, stt_id, metric, "short")
        estimate = audio_ms / 60000.0 * config.usd_per_minute() if engine_name == "openai" else 0.0
        with self._lock:
            if not self._take_rate(session_id, self._monotonic()):
                return self._failed(stt_id, metric, "rate")
            limit = self._take_daily(estimate)
        if limit is not None:
            return self._failed(stt_id, metric, limit)
        key = config.api_key() if engine_name == "openai" else None
        if engine_name == "openai" and key is None:
            self._settle(estimate, 0.0)
            return self._failed(stt_id, metric, "no_key")
        config.noise_gate()  # 꺼짐 고정(계산 코드 전). 켜지면 여기서 snr_db를 재고 noisy로 끝낸다.
        hints = hint_rules.clean(self._hint_places(session_id))
        metric["hint_count"] = len(hints)

        with self._lock:
            gen = self._gen.get(session_id, 0) + 1
            self._gen[session_id] = gen
            flight = _Flight(gen)
            flights = self._flights.setdefault(session_id, [])
            flights.append(flight)
            evicted = flights[:-config.MAX_IN_FLIGHT]
            del flights[:-config.MAX_IN_FLIGHT]
        for old in evicted:
            old.superseded.set()

        call = _Call()
        task = asyncio.ensure_future(self._call(call, wav, hints, engine_name, key, estimate))
        waiter = asyncio.ensure_future(flight.superseded.wait())
        try:
            await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiter.cancel()
            with self._lock:
                flights = self._flights.get(session_id, [])
                if flight in flights:
                    flights.remove(flight)
                latest = self._gen.get(session_id) == gen
        metric["api_ms"] = call.api_ms
        if not task.done() or not latest:
            return self._failed(stt_id, metric, "superseded")  # 엔진 호출은 마감 시각까지 돌고 비용은 그때 셈한다
        metric["cost_usd"] = round(call.transcript.billed_s / 60.0 * config.usd_per_minute(), 6) \
            if call.transcript is not None and call.transcript.billed_s is not None else round(estimate, 6)
        if call.error is not None:
            return self._failed(stt_id, metric, call.error)
        transcript = call.transcript
        if transcript.noisy:
            metric["failure"] = "noisy"
            return SttResult(status="noisy", stt_id=stt_id, error_code="STT_NOISY", say=messages.NOISY_SAY)
        if is_blank(transcript.text):
            return self._empty(session_id, stt_id, metric, "blank")
        text = transcript.text.strip()
        with self._lock:
            self._empty_streak[session_id] = 0
            self._links[stt_id] = _Link(session_id, text, self._monotonic() + config.LINK_TTL_S, call.api_ms)
        return SttResult(status="ok", text=text, stt_id=stt_id)

    async def _call(self, call: _Call, wav: bytes, hints: List[str], engine_name: str, key: Optional[str],
                    estimate: float) -> None:
        """엔진 한 번. 버려진 녹음이어도 끝까지 돌아 비용을 셈한다(응답 usage가 초 단위면 그 값으로 고친다)."""
        started = time.monotonic()
        try:
            if engine_name == "openai":
                call.transcript = await engine.openai_transcribe(wav, hints, hint_rules.prompt_text(config.prompt(), hints),
                                                                 key, config.timeout_s(), config.model())
            else:
                call.transcript = await engine.fake_transcribe(config.timeout_s())
        except engine.SttEngineError as error:
            call.error = str(error) or "engine"
        except Exception:  # 예외 메시지에 무엇이 실릴지 몰라 버린다
            call.error = "engine"
        finally:
            call.api_ms = int((time.monotonic() - started) * 1000)
        if call.transcript is not None and call.transcript.billed_s is not None and engine_name == "openai":
            self._settle(estimate, call.transcript.billed_s / 60.0 * config.usd_per_minute())
