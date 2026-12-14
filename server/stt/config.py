"""서버 STT 설정. 환경 변수를 부를 때마다 읽는다(테스트·운영에서 다시 켜지 않고 바꿀 수 있다).
범위 밖이거나 수가 아니면 기본값을 쓰고, 같은 잘못된 값에는 경고 로그를 한 번만 남긴다. 키 값은 로그에 남기지 않는다."""

import logging
import math
import os
import threading
from typing import Mapping, Optional, Set, Tuple

log = logging.getLogger("travel_mate.stt")

ENGINE_ENV = "STT_ENGINE"  # openai | fake. 비었으면 꺼짐(1.5.2와 같이 늘 failed + 터치 안내)
ENGINES = ("openai", "fake")
KEY_ENV = "OPENAI_API_KEY"  # STT 전용(말 이해 코드는 읽지 않는다)
MODEL_ENV = "STT_MODEL"
DEFAULT_MODEL = "gpt-transcribe"
DEFAULT_PROMPT = "차 안에서 운전자가 나들이 비서에게 하는 한국어 말입니다. 짧은 대답, 장소 이름, 시각, 번호가 나옵니다."

MAX_BYTES = 512 * 1024  # 15초 × 32KB + 머리. 넘으면 422
MIN_AUDIO_MS = 300  # 이보다 짧으면 부르지 않고 empty
CONNECT_TIMEOUT_S = 0.5
PER_MINUTE = 20  # 세션당 1분에 받는 녹음 수. 넘으면 failed(rate)
MAX_IN_FLIGHT = 2  # 세션당 동시에 받는 녹음 수. 넘으면 가장 오래된 것을 버린다
LINK_TTL_S = 60.0  # 받아쓴 글을 턴과 잇기 위해 메모리에 두는 시간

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


def engine(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """고른 엔진. 비었거나 모르는 값이면 None(꺼짐)."""
    raw = (_env(env).get(ENGINE_ENV) or "").strip().lower()
    if not raw:
        return None
    if raw not in ENGINES:
        _warn_once(ENGINE_ENV, raw, "%s 값을 몰라 STT를 끈다(openai 또는 fake)", ENGINE_ENV)
        return None
    return raw


def api_key(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    return (_env(env).get(KEY_ENV) or "").strip() or None


def model(env: Optional[Mapping[str, str]] = None) -> str:
    return (_env(env).get(MODEL_ENV) or "").strip() or DEFAULT_MODEL


def prompt(env: Optional[Mapping[str, str]] = None) -> str:
    """STT_PROMPT. 비었으면 기본 문구."""
    return (_env(env).get("STT_PROMPT") or "").strip() or DEFAULT_PROMPT


def timeout_s(env: Optional[Mapping[str, str]] = None) -> float:
    """호출 전체 제한 시간(연결 0.5초 포함). 재시도 없음."""
    return number("STT_TIMEOUT_S", 3.0, 0.5, 5.0, env)


def daily_budget_usd(env: Optional[Mapping[str, str]] = None) -> float:
    return number("STT_DAILY_BUDGET_USD", 1.0, 0.0, 1000.0, env)


def daily_calls(env: Optional[Mapping[str, str]] = None) -> int:
    return int(number("STT_DAILY_CALLS", 1000, 0, 1_000_000, env))


def usd_per_minute(env: Optional[Mapping[str, str]] = None) -> float:
    """비용 추정 단가(달러/분). [확인 필요] gpt-transcribe 단가 단위·값은 첫 실제 호출과 요금표로 확정한다."""
    return number("STT_USD_PER_MIN", 0.006, 0.0, 10.0, env)


def noise_gate(env: Optional[Mapping[str, str]] = None) -> bool:
    """소음 게이트(WADA-SNR). 계산 코드를 받기 전이라 늘 꺼짐이다. off 말고 다른 값이면 경고 한 번 남기고 끈 채 둔다.
    게이트가 꺼져 있는 동안은 소음 보호가 없다(리허설 전까지 남는 위험, stt-server-design.md 3절)."""
    raw = (_env(env).get("STT_NOISE_GATE") or "off").strip().lower()
    if raw != "off":
        _warn_once("STT_NOISE_GATE", raw, "STT_NOISE_GATE는 아직 off만 쓸 수 있어 끈 채 둔다(계산 코드 전)")
    return False


def fake_result(env: Optional[Mapping[str, str]] = None) -> str:
    """가짜 엔진이 돌려줄 결과: ok(기본) | noisy | empty | failed."""
    raw = (_env(env).get("STT_FAKE_RESULT") or "ok").strip().lower()
    return raw if raw in ("ok", "noisy", "empty", "failed") else "ok"


def fake_text(env: Optional[Mapping[str, str]] = None) -> str:
    return (_env(env).get("STT_FAKE_TEXT") or "").strip() or "응"


def fake_delay_s(env: Optional[Mapping[str, str]] = None) -> float:
    return number("STT_FAKE_DELAY_MS", 0.0, 0.0, 10000.0, env) / 1000.0
