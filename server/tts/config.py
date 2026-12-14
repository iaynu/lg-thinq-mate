"""서버 TTS 설정. 환경 변수를 부를 때마다 읽는다(다시 켜지 않고 바꿀 수 있다, stt/config.py와 같은 방식).
범위 밖이거나 수가 아니면 기본값을 쓰고, 같은 잘못된 값에는 경고 로그를 한 번만 남긴다. 키 값은 읽지도 로그에 남기지도 않는다
(실제 엔진 어댑터가 생길 때 그 어댑터가 환경 변수에서 읽는다)."""

import logging
import math
import os
import threading
from typing import Mapping, Optional, Set, Tuple

log = logging.getLogger("travel_mate.tts")
_warned: Set[Tuple[str, str]] = set()
_warned_lock = threading.Lock()


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def _warn_once(name: str, raw: str, message: str, *args) -> None:
    with _warned_lock:
        if (name, raw) in _warned:
            return
        _warned.add((name, raw))
    log.warning(message, *args)


def number(name: str, default: float, low: float, high: float, env: Optional[Mapping[str, str]] = None) -> float:
    raw = _env(env).get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and low <= value <= high):
        _warn_once(name, raw, "%s 값이 %s~%s 밖이라 기본값 %s를 쓴다", name, low, high, default)
        return default
    return value


ENGINE_ENV = "TTS_ENGINE"  # fake | none. 비었거나 none이면 꺼짐(speech_id 없음, GET 404)
ENGINES = ("fake",)
# 이름만 정해 둔 실제 엔진(구현 전). 고르면 경고 한 번 남기고 꺼진 채 둔다. engine.py의 어댑터 참고.
PLANNED_ENGINES = ("google", "openai")

ENGINE_TIMEOUT_S = 0.6  # 엔진 한 번의 제한 시간. 넘으면 speech_id를 주지 않는다(지연 예산 TTS 첫 음 0.5초 + 여유)
MIN_TIMEOUT_S = 0.05  # 턴에 남은 시간이 이보다 적으면 부르지 않는다
MEDIA_TYPE = "audio/mpeg"  # 계약 1.5.2의 선언


def engine(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """고른 엔진. 비었거나 none이거나 모르는(또는 구현 전) 값이면 None(꺼짐: 지금과 같은 동작)."""
    raw = (_env(env).get(ENGINE_ENV) or "").strip().lower()
    if not raw or raw == "none":
        return None
    if raw in PLANNED_ENGINES:
        _warn_once(ENGINE_ENV, raw, "%s=%s 엔진은 아직 구현 전이라 TTS를 끈다", ENGINE_ENV, raw)
        return None
    if raw not in ENGINES:
        _warn_once(ENGINE_ENV, raw, "%s 값을 몰라 TTS를 끈다(fake 또는 none)", ENGINE_ENV)
        return None
    return raw


def cache_bytes(env: Optional[Mapping[str, str]] = None) -> int:
    """메모리 캐시 크기 상한(바이트). 넘으면 가장 오래 안 쓴 소리부터 버린다."""
    return int(number("TTS_CACHE_MB", 16.0, 0.1, 512.0, env) * 1024 * 1024)


def max_chars(env: Optional[Mapping[str, str]] = None) -> int:
    """한 문장의 글자 상한. 넘는 문장은 만들지 않는다(단말 TTS로 읽는다)."""
    return int(number("TTS_MAX_CHARS", 300, 1, 4000, env))


def daily_calls(env: Optional[Mapping[str, str]] = None) -> int:
    """하루(KST) 엔진 호출 수 한도. 캐시 적중은 세지 않는다."""
    return int(number("TTS_DAILY_CALLS", 2000, 0, 1_000_000, env))


def daily_chars(env: Optional[Mapping[str, str]] = None) -> int:
    """하루(KST) 엔진에 보내는 글자 수 한도. 캐시 적중은 세지 않는다."""
    return int(number("TTS_DAILY_CHARS", 100_000, 0, 100_000_000, env))


def fake_result(env: Optional[Mapping[str, str]] = None) -> str:
    """가짜 엔진이 돌려줄 결과: ok(기본) | failed."""
    raw = (_env(env).get("TTS_FAKE_RESULT") or "ok").strip().lower()
    return raw if raw in ("ok", "failed") else "ok"


def fake_delay_s(env: Optional[Mapping[str, str]] = None) -> float:
    return number("TTS_FAKE_DELAY_MS", 0.0, 0.0, 10000.0, env) / 1000.0
