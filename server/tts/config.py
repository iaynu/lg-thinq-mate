"""서버 TTS 설정. 환경 변수를 부를 때마다 읽는다(다시 켜지 않고 바꿀 수 있다, stt/config.py와 같은 방식).
범위 밖이거나 수가 아니면 기본값을 쓰고, 같은 잘못된 값에는 경고 로그를 한 번만 남긴다. 키 값은 읽지도 로그에 남기지도 않는다
(실제 엔진 어댑터가 생길 때 그 어댑터가 환경 변수에서 읽는다)."""

import json
import logging
import math
import os
import threading
from pathlib import Path
from typing import Dict, Mapping, Optional, Set, Tuple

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


ENGINE_ENV = "TTS_ENGINE"  # fake | openai | none. 비었거나 none이면 꺼짐(speech_id 없음, GET 404)
ENGINES = ("fake", "openai")
# 이름만 정해 둔 실제 엔진(구현 전). 고르면 경고 한 번 남기고 꺼진 채 둔다. engine.py의 어댑터 참고.
PLANNED_ENGINES = ("google",)

# OpenAI 엔진 설정의 기본값은 설정 파일(tts_defaults.json)에 둔다. 환경 변수가 있으면 그 값을 쓴다.
DEFAULTS_PATH = Path(__file__).resolve().parent / "tts_defaults.json"
OPENAI_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer", "verse", "marin", "cedar")
OPENAI_INSTRUCTIONS_MAX = 1000  # 말투 지시문 글자 상한(넘으면 기본값)


def _load_defaults() -> Dict[str, str]:
    data = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    return {"openai_model": str(data["openai_model"]), "openai_voice": str(data["openai_voice"]),
            "openai_instructions": str(data["openai_instructions"])}


_DEFAULTS = _load_defaults()

# 턴이 소리를 기다리던 시간(fake 0.6초, openai 1.5초). 시연 음성 2단계(2026-12-17)부터 턴은 소리를 기다리지 않는다.
# 기다림은 GET이 맡는다(get_wait_s). TTS_ENGINE_TIMEOUT_S와 engine_timeout_s는 예전 설정을 읽는 호환용으로만 남긴다.
ENGINE_TIMEOUT_S = 0.6
ENGINE_TIMEOUTS = {"fake": ENGINE_TIMEOUT_S, "openai": 1.5}
MIN_TIMEOUT_S = 0.05
# GET /v1/speech/{id}가 만드는 중인 소리를 기다리는 시간(초). 넘으면 404이고 화면·셸은 단말 TTS로 읽는다.
# OpenAI 새 문장은 2.7~3.7초 걸려 3.5초(주인 결정 2026-12-17: 같은 목소리를 위해 기다린다). TTS_GET_WAIT_S(0.1~3.5초).
# 상한 3.5초는 셸의 소리 받기 제한(4초)보다 짧아야 404를 받고 단말 TTS로 넘어갈 수 있어서다.
GET_WAIT_S = 3.5
GET_WAIT_MAX_S = 3.5  # TTS_GET_WAIT_S 상한
# 엔진 호출 하나의 마감(초). GET이 기다리기를 그만둬도 호출은 이 시각까지 끝까지 받아 캐시에 넣는다(스레드도 이때 끝난다).
# 마감은 호출이 스레드 풀에서 실제로 시작한 때부터 잰다(줄 선 시간은 넣지 않는다, 3단계). 줄 서는 시간의 상한은 QUEUE_MAX_S.
CALL_DEADLINE_S = 4.0
QUEUE_MAX_S = 4.0  # 풀이 차서 이 시간 안에 시작하지 못한 호출은 시작하지 않고 실패(queue_timeout)로 둔다
MEDIA_TYPE = "audio/mpeg"  # 계약 1.5.2의 선언
# 시간 초과 쉼(시연 음성 3단계, LLM의 연속 실패 쉼 nlu/llm.py와 같은 방식). GET 대기 시간 초과가 연속 이만큼이면
# REST_S초 동안 캐시에 다 있는 응답에만 speech_id를 준다(없는 문장은 만들지 않는다. 화면·셸은 바로 단말 TTS로 읽는다).
# 켜고 끄기는 TTS_TIMEOUT_REST(on 기본 | off).
REST_AFTER_TIMEOUTS = 3
REST_S = 30.0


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


def default_timeout_s(engine_name: Optional[str]) -> float:
    """엔진별 기본 제한 시간(fake 0.6초, openai 1.5초). 모르는 이름·꺼짐은 0.6초."""
    return ENGINE_TIMEOUTS.get(engine_name or "", ENGINE_TIMEOUT_S)


def engine_timeout_s(env: Optional[Mapping[str, str]] = None, engine_name: Optional[str] = None) -> float:
    """(호환용) 예전에 턴이 소리를 기다리던 시간(초). 지금 턴은 기다리지 않는다(get_wait_s를 본다).
    TTS_ENGINE_TIMEOUT_S(0.1~1.5초)가 있으면 그 값, 없으면 엔진별 기본값.
    engine_name을 주지 않으면 지금 고른 엔진(TTS_ENGINE)의 기본값이다."""
    name = engine_name if engine_name is not None else engine(env)
    return number("TTS_ENGINE_TIMEOUT_S", default_timeout_s(name), 0.1, 1.5, env)


def get_wait_s(env: Optional[Mapping[str, str]] = None) -> float:
    """GET이 만드는 중인 소리를 기다리는 시간(초). TTS_GET_WAIT_S(0.1~3.5초)가 있으면 그 값, 없으면 3.5초."""
    return number("TTS_GET_WAIT_S", GET_WAIT_S, 0.1, GET_WAIT_MAX_S, env)


def timeout_rest(env: Optional[Mapping[str, str]] = None) -> bool:
    """시간 초과 쉼을 켤지. TTS_TIMEOUT_REST가 off·false·0·no면 끈다. 비었거나 on·true·1·yes면 켠다(기본).
    모르는 값이면 켠 채 두고 경고를 한 번 남긴다."""
    raw = (_env(env).get("TTS_TIMEOUT_REST") or "").strip().lower()
    if not raw or raw in ("on", "true", "1", "yes"):
        return True
    if raw in ("off", "false", "0", "no"):
        return False
    _warn_once("TTS_TIMEOUT_REST", raw, "TTS_TIMEOUT_REST 값을 몰라 시간 초과 쉼을 켠 채 둔다(on 또는 off)")
    return True


def openai_model() -> str:
    """OpenAI TTS 모델 이름. 설정 파일(tts_defaults.json)에만 둔다(코드 상수·환경 변수 없음)."""
    return _DEFAULTS["openai_model"]


def pregen_dir(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """미리 만든 소리 폴더(TTS_PREGEN_DIR, scripts/pregen_tts.py의 --out). 비우면(기본) 시작 때 아무것도 올리지 않는다."""
    raw = (_env(env).get("TTS_PREGEN_DIR") or "").strip()
    return Path(raw) if raw else None


def pregen_texts(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """고정 문장 말고 더 올릴 글 목록 파일(TTS_PREGEN_TEXTS, pregen_tts.py --texts에 준 파일과 같은 것). 비우면 없음."""
    raw = (_env(env).get("TTS_PREGEN_TEXTS") or "").strip()
    return Path(raw) if raw else None


def openai_voice(env: Optional[Mapping[str, str]] = None) -> str:
    """OpenAI 음성 이름. TTS_OPENAI_VOICE가 없으면 설정 파일 기본값(cedar). 모르는 이름이면 기본값(경고 한 번)."""
    default = _DEFAULTS["openai_voice"]
    raw = (_env(env).get("TTS_OPENAI_VOICE") or "").strip().lower()
    if not raw:
        return default
    if raw not in OPENAI_VOICES:
        _warn_once("TTS_OPENAI_VOICE", raw, "TTS_OPENAI_VOICE 값을 몰라 기본 음성 %s를 쓴다", default)
        return default
    return raw


def openai_instructions(env: Optional[Mapping[str, str]] = None) -> str:
    """말투 지시문. TTS_OPENAI_INSTRUCTIONS가 있으면 그 글(빈 값이면 보내지 않음), 없으면 설정 파일 기본값.
    글자 상한을 넘으면 기본값을 쓴다. 지시문 글은 로그에 남기지 않는다."""
    raw = _env(env).get("TTS_OPENAI_INSTRUCTIONS")
    if raw is None:
        return _DEFAULTS["openai_instructions"]
    raw = raw.strip()
    if len(raw) > OPENAI_INSTRUCTIONS_MAX:
        _warn_once("TTS_OPENAI_INSTRUCTIONS", str(len(raw)), "TTS_OPENAI_INSTRUCTIONS가 %s자를 넘어 기본값을 쓴다", OPENAI_INSTRUCTIONS_MAX)
        return _DEFAULTS["openai_instructions"]
    return raw
