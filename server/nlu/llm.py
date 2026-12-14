"""LLM 호출(LLM PR 4, 설계서 2·3·4절). 규칙이 처리하지 못한 발화만 여기로 온다(nlu.understand).

understand_llm(text, ctx)는 예외를 던지지 않는다. 켜져 있으면 늘 Understood(의도, 사용량)를 돌려준다(꺼져 있으면 예전과 같은 되묻기 Intent). 실패하면 의도는 unknown이고
사용량의 failure에 이유(nlu.llm_types.LLM_FAILURES)가 있다. 파이프라인이 실패 이유를 fallback_reason에 싣고 되묻는다.

- 켜기: LLM_ENABLED가 참이고 ANTHROPIC_API_KEY가 비어 있지 않을 때만(빈 문자열은 키 없음). 아니면 llm_disabled로
  규칙만 동작한다. 서버가 켜질 때 start()가 AsyncAnthropic을 하나 만들어 재사용한다. 키는 SDK가 환경 변수에서 직접
  읽는다(이 코드는 키 값을 변수에 담거나 로그·응답·지표에 싣지 않는다).
- 호출: with_options(timeout, max_retries=0), model=LLM_MODEL, max_tokens 600, output_config(effort low, json_schema).
  temperature 같은 값은 넣지 않는다. stop_reason이 refusal·max_tokens면 실패. type=="text" 블록에서 읽는다.
- thinking: 생략하면 생각하기가 켜지는 모델(Haiku 5.5)에는 thinking={"type": "disabled"}를 보낸다(생각 토큰이
  max_tokens를 먹어 잘리지 않게). 끄면 400인 모델(Sonnet 5.5)에는 보내지 않는다(THINKING_DISABLE 표).
  LLM_THINKING=default면 어느 모델에도 보내지 않는다(평가에서 "끔"과 "생략"을 둘 다 잰다).
- 제한 시간: sdk_timeout_s()가 서버 M2 제한보다 조금 짧게 정한다(연결 0.5초). SDK 제한은 읽기 사이의 멈춤만 재므로
  본문이 느리게 계속 오면 끊기지 않는다: 호출 전체를 call_timeout_s()로 한 번 더 끊는다(llm_timeout).
  서버 M2 제한이 마지막 안전망이다.
- 재시도 0번. 연속 5번 실패하거나 429면 30초 동안 부르지 않고 바로 되묻는다(llm_paused). 401·403이거나
  llm_bad_request가 연속 3번이면 이후 호출을 멈추고 로그 한 줄(llm_auth·llm_bad_request).
- 일일 상한 LLM_DAILY_BUDGET_USD(기본 2달러, 0이면 켜지 않는다): 호출마다 사용량으로 비용을 추정해 더한다(실패·끊긴
  호출은 입력 글자 수로 추정). 넘으면 그날은 부르지 않는다(llm_budget). 누적 50·80달러에 경고 로그.
- 예열: 서버가 켜지면 뒤에서 한 번 부른다(warm_up. 시작을 막지 않고, 연속 실패에 세지 않고, 비용은 센다).
- 발화 원문은 로그에 남기지 않는다(예외는 종류 이름만). anthropic·httpx·httpcore 로거는 WARNING 이상으로 묶는다
  (SDK 디버그 로그에 요청 본문이 실린다. ANTHROPIC_LOG는 쓰지 않는다).
- 출력 방식 LLM_OUTPUT_MODE = auto(기본) | structured | plain.
  structured: 구조화 출력(output_config.format json_schema). plain: 일반 JSON(format을 보내지 않고 지시문 끝에 출력 모양
  안내, max_tokens PLAIN_MAX_TOKENS, 응답 글의 첫 JSON 객체만 읽고 빠진 칸은 "말하지 않음"으로 채운다. 미리 채우기 없음).
  auto: structured로 예열하고, 예열이 문법 크기 400(grammar_too_large)이면 plain으로 바꿔 한 번 더 예열한다(끄지 않는다).
  턴 중에 문법 크기 400이 나도 plain으로 바꾼다: 그 400은 연속 400에 세지 않고, 그 턴은 다시 부르지 않고 되묻는다.
  바꾸기는 프로세스당 한 번(plain이 된 뒤의 400은 지금 규칙대로 세고 멈춘다). structured로 정해 두면 바꾸지 않는다.
  그 밖의 400·401·403은 지금 규칙 그대로다. 지금 방식은 시작 로그·예열 끝 로그·status()에, 호출을 시작할 때의 방식은
  턴 지표 llm.mode에 남는다.
  해석 뒤의 길(검사·확신도 표·확인 질문)은 두 방식이 같다.
"""

import asyncio
import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from nlu.llm_prompt import build_prompt
from nlu.llm_schema import LlmShapeError, LlmSlotError, extract_json_object, llm_schema, parse_llm_output
from nlu.llm_types import M2_LIMIT_S, LlmIntent, Understood
from schemas import Intent, IntentType, UnderstandContext

log = logging.getLogger("nlu.llm")

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 600
PLAIN_MAX_TOKENS = 300     # 일반 JSON 방식(출력 예: 가장 긴 write 갈래도 200토큰 안팎)
OUTPUT_SETTINGS = ("auto", "structured", "plain")
EFFORT = "low"
# thinking {"type": "disabled"}를 보낼 수 있는 모델(True)과 보내면 400인 모델(False). 접두사로 맞춘다(날짜 붙은 ID).
# 표에 없는 모델에는 보내지 않는다(400을 피한다).
THINKING_DISABLE = {"claude-haiku-5-5": True, "claude-sonnet-5-5": False}
THINKING_MODES = ("disabled", "default")
CALL_MARGIN_S = 0.2        # 호출 전체 제한 = SDK 제한 + 이만큼(서버 M2 제한보다는 짧게)
CALL_BEFORE_M2_S = 0.05
WARMUP_TIMEOUT_S = 60.0
WARMUP_CONNECT_S = 10.0
BAD_REQUESTS_TO_STOP = 3
SDK_TIMEOUT_S = 1.5        # SDK 한 번의 제한 시간(서버 M2 제한 2초보다 짧게)
SDK_CONNECT_S = 0.5        # 연결 제한
SDK_MARGIN_S = 0.1         # 서버 M2 제한보다 이만큼 먼저 끝낸다
SDK_MIN_S = 0.1
PAUSE_AFTER_FAILURES = 5   # 연속 실패가 이만큼이면 쉰다
PAUSE_S = 30.0
DEFAULT_BUDGET_USD = 2.0
WARN_TOTAL_USD = (50.0, 80.0)
# 백만 토큰당 달러(입력, 출력). 캐시 읽기는 입력의 0.1배, 캐시 쓰기는 1.25배. 표에 없는 모델은 비싼 쪽으로 친다.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00)}
_FALLBACK_PRICE = (2.00, 10.00)
KST = timezone(timedelta(hours=9))
# 연속 실패로 세는 실패(호출 자체가 안 된 것). 형식·슬롯 문제는 세지 않는다(모델이 답은 했다).
_CALL_FAILURES = {"llm_timeout", "llm_rate_limited", "llm_overloaded", "llm_server_error", "llm_connection"}
_SDK_LOGGERS = ("anthropic", "httpx", "httpcore")


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def sdk_timeout_s(m2_limit_s: Optional[float]) -> float:
    """SDK 제한 시간: SDK_TIMEOUT_S와 (서버 M2 제한 − SDK_MARGIN_S) 중 작은 값(SDK_MIN_S 이상).
    서버 M2 제한은 파이프라인이 nlu.llm_types.M2_LIMIT_S로 알려 준다(없으면 SDK_TIMEOUT_S)."""
    if m2_limit_s is None:
        return SDK_TIMEOUT_S
    return max(SDK_MIN_S, min(SDK_TIMEOUT_S, m2_limit_s - SDK_MARGIN_S))


def call_timeout_s(m2_limit_s: Optional[float]) -> float:
    """호출 전체(본문을 다 받을 때까지)의 제한 시간: SDK 제한 + CALL_MARGIN_S, 서버 M2 제한 − CALL_BEFORE_M2_S 이하.
    서버 M2 제한보다 먼저 끊어야 llm_timeout으로 세고 사용량이 지표에 남는다."""
    sdk = sdk_timeout_s(m2_limit_s)
    total = sdk + CALL_MARGIN_S
    if m2_limit_s is not None:
        total = min(total, m2_limit_s - CALL_BEFORE_M2_S)
    return max(sdk, total)


def _by_prefix(table: Dict[str, Any], model: str) -> Any:
    """모델 ID로 표를 찾는다. 같은 키가 없으면 가장 긴 접두사(claude-haiku-5-5-20261001 → claude-haiku-5-5)."""
    if model in table:
        return table[model]
    keys = [k for k in table if model.startswith(k + "-")]
    return table[max(keys, key=len)] if keys else None


def thinking_param(model: str, mode: str = "disabled") -> Optional[Dict[str, str]]:
    """보낼 thinking 값(None이면 보내지 않는다)."""
    if mode == "disabled" and _by_prefix(THINKING_DISABLE, model) is True:
        return {"type": "disabled"}
    return None


def estimate_cost(model: str, input_tokens: float = 0, output_tokens: float = 0,
                  cache_read: float = 0, cache_write: float = 0) -> float:
    price_in, price_out = _by_prefix(PRICES, model) or _FALLBACK_PRICE
    return (input_tokens * price_in + cache_read * price_in * 0.1 + cache_write * price_in * 1.25
            + output_tokens * price_out) / 1_000_000


def estimate_tokens(system: Any, messages: Any, schema: Any = None) -> int:
    """실패·끊긴 호출의 입력 토큰 추정값(지시문·메시지·출력 스키마). 한국어는 글자 하나를 토큰 하나로 넉넉히 센다."""
    total = len(json.dumps(system, ensure_ascii=False)) + len(json.dumps(messages, ensure_ascii=False))
    if schema is not None:
        total += len(json.dumps(schema, ensure_ascii=False))
    return total


ERROR_DETAIL_MAX = 600
_KEY_LIKE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+|sk-[A-Za-z0-9_\-]{16,}")


def mask_secrets(text: str) -> str:
    """키 모양(sk-ant-…, 긴 sk-…)을 가린다."""
    return _KEY_LIKE.sub("sk-***", text)


def error_detail(error: BaseException) -> str:
    """API 오류의 종류·코드·글(예열 로그용). 키 모양은 가리고 줄바꿈은 공백으로, 전체 ERROR_DETAIL_MAX자 이하.
    SDK 예외(APIStatusError)는 type·error_code·api_message, 그 밖은 body.error.message, 없으면 str(error)."""
    parts = []
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        parts.append("status=%d" % status)
    kind = getattr(error, "type", None)
    if isinstance(kind, str) and kind:
        parts.append("type=%s" % kind)
    code = getattr(error, "error_code", None)
    if isinstance(code, str) and code:
        parts.append("code=%s" % code)
    message = getattr(error, "api_message", None)
    if not isinstance(message, str) or not message:
        body = getattr(error, "body", None)
        inner = body.get("error") if isinstance(body, dict) else None
        message = inner.get("message") if isinstance(inner, dict) else None
    if not isinstance(message, str) or not message:
        message = getattr(error, "message", None) or str(error)
    if message:
        parts.append(str(message))
    text = mask_secrets(" ".join(" ".join(parts).split()))
    if not text:
        return ""
    text = ": " + text
    return text if len(text) <= ERROR_DETAIL_MAX else text[:ERROR_DETAIL_MAX - 1] + "…"


def classify_error(error: BaseException) -> str:
    """SDK 예외 → 실패 이유. SDK를 import하지 않고 상태 코드와 예외 종류로 나눈다(가짜 클라이언트도 같은 규칙)."""
    if isinstance(error, asyncio.TimeoutError):
        return "llm_timeout"
    name = type(error).__name__
    if "Timeout" in name:
        return "llm_timeout"
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        if status in (401, 403):
            return "llm_auth"
        if status == 429:
            return "llm_rate_limited"
        if status == 529:
            return "llm_overloaded"
        if status >= 500:
            return "llm_server_error"
        return "llm_bad_request"
    if "Connection" in name:
        return "llm_connection"
    return "llm_server_error"


_GRAMMAR_WORDS = ("grammar", "schema", "compil")


def grammar_too_large(error: BaseException) -> bool:
    """구조화 출력 문법(스키마) 때문에 난 400인가: 400이면서 오류 글에 "grammar"·"schema"·"compil" 중 하나.
    잔액·키·형식 같은 다른 400과 400이 아닌 오류는 False. nlu.llm의 auto 전환과 scripts/llm_probe가 함께 쓴다.
    넓게 잡는다: 잘못 바꿔도 plain이 또 400이면 지금 규칙대로 세고 멈춘다."""
    if getattr(error, "status_code", None) != 400:
        return False
    texts = [getattr(error, "api_message", None), getattr(error, "message", None), str(error)]
    body = getattr(error, "body", None)
    inner = body.get("error") if isinstance(body, dict) else None
    if isinstance(inner, dict):
        texts.append(inner.get("message"))
    text = " ".join(t for t in texts if isinstance(t, str)).lower()
    return any(word in text for word in _GRAMMAR_WORDS)


@dataclass
class LlmState:
    """프로세스에 하나. 서버가 켜질 때 start()가 채운다(테스트는 install()로 가짜 클라이언트를 넣는다)."""

    enabled: bool = False
    client: Any = None
    model: str = DEFAULT_MODEL
    budget_usd: float = DEFAULT_BUDGET_USD
    thinking_mode: str = "disabled"
    output_setting: str = "structured"  # LLM_OUTPUT_MODE(start()의 기본은 auto. install()의 기본은 예전과 같은 structured)
    output_mode: str = "structured"     # 지금 쓰는 방식(structured | plain). auto는 문법 크기 400으로 plain이 될 수 있다
    make_timeout: Callable[[float, float], Any] = lambda total, connect: total
    monotonic: Callable[[], float] = time.monotonic
    today: Callable[[], date] = lambda: datetime.now(KST).date()
    failures_in_row: int = 0
    bad_requests_in_row: int = 0
    paused_until: float = 0.0
    stopped: Optional[str] = None  # llm_auth·llm_bad_request: 서버를 다시 켤 때까지 부르지 않는다
    day: Optional[date] = None
    spent_today: float = 0.0
    spent_total: float = 0.0
    warned: set = field(default_factory=set)


_state = LlmState()


def state() -> LlmState:
    return _state


def install(**values: Any) -> LlmState:
    """상태를 새로 만든다(테스트·start가 쓴다)."""
    global _state
    _state = LlmState(**values)
    return _state


def start(env: Optional[Dict[str, str]] = None) -> LlmState:
    """서버가 켜질 때 한 번. 켜기 조건을 보고 AsyncAnthropic을 하나 만든다. 로그는 "LLM 꺼짐" 또는
    "LLM 켜짐, 모델, 출력 설정"(설정은 LLM_OUTPUT_MODE: auto·structured·plain)
    (WARNING: 기본 로그 설정에서도 보이게). 일일 상한이 0이면 켜지 않는다(켜진 듯 보이는데 전부 llm_budget이 되지 않게)."""
    env = os.environ if env is None else env
    model = (env.get("LLM_MODEL") or "").strip() or DEFAULT_MODEL
    try:
        budget = float(env.get("LLM_DAILY_BUDGET_USD") or DEFAULT_BUDGET_USD)
    except ValueError:
        budget = DEFAULT_BUDGET_USD
    if not math.isfinite(budget) or budget < 0:
        budget = DEFAULT_BUDGET_USD
    thinking = (env.get("LLM_THINKING") or "").strip().lower() or "disabled"
    if thinking not in THINKING_MODES:
        thinking = "disabled"
    setting = (env.get("LLM_OUTPUT_MODE") or "").strip().lower() or "auto"
    if setting not in OUTPUT_SETTINGS:
        setting = "auto"
    output = dict(output_setting=setting, output_mode="plain" if setting == "plain" else "structured")
    on = (_truthy(env.get("LLM_ENABLED")) and bool((env.get("ANTHROPIC_API_KEY") or "").strip())
          and budget > 0)
    anthropic = None
    if on:
        try:
            import anthropic  # 3.9 venv에는 없다: 켤 때만 가져온다
        except ImportError:
            anthropic = None
    _quiet_sdk_loggers()  # SDK가 import 때 ANTHROPIC_LOG로 정한 수준도 덮는다
    if anthropic is None:
        install(budget_usd=budget, model=model, thinking_mode=thinking, **output)
        log.warning("LLM 꺼짐")
        return _state
    client = anthropic.AsyncAnthropic()  # 키는 SDK가 ANTHROPIC_API_KEY에서 읽는다
    install(enabled=True, client=client, model=model, budget_usd=budget, thinking_mode=thinking, **output,
            make_timeout=lambda total, connect: anthropic.Timeout(total, connect=connect))
    log.warning("LLM 켜짐, %s, 출력 %s", model, setting)
    return _state


def _quiet_sdk_loggers() -> None:
    for name in _SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def status() -> Dict[str, Any]:
    """/v1/metrics/summary의 metrics.llm에 더할 상태(키·발화 없음)."""
    st = _state
    spent = st.spent_today if st.day == st.today() else 0.0
    return {
        "enabled": bool(st.enabled and st.client is not None),
        "model": st.model,
        "output_mode": st.output_mode,
        "stopped": st.stopped,
        "paused": st.monotonic() < st.paused_until,
        "spent_today_usd": round(spent, 6),
        "budget_usd": st.budget_usd,
    }


def _unknown() -> LlmIntent:
    return LlmIntent(type=IntentType.UNKNOWN, slots={}, certainty="unsure")


def _usage(st: LlmState, started: Optional[float], failure: Optional[str] = None, mode: Optional[str] = None,
           **numbers: Any) -> Dict[str, Any]:
    """mode는 호출을 시작할 때의 출력 방식(없으면 지금 방식)."""
    usage: Dict[str, Any] = {"model": st.model, "mode": mode or st.output_mode}
    if started is not None:
        usage["latency_ms"] = int((st.monotonic() - started) * 1000)
    if failure is not None:
        usage["failure"] = failure
    usage.update({k: v for k, v in numbers.items() if v is not None})
    return usage


def _failed(st: LlmState, started: Optional[float], failure: str, mode: Optional[str] = None,
            **numbers: Any) -> Understood:
    return Understood(intent=_unknown(), llm=_usage(st, started, failure, mode, **numbers))


def _switch_to_plain(st: LlmState, error: BaseException, mode: str) -> bool:
    """auto이고 이 호출이 structured였고 문법 크기 400이면 plain으로 바꾼다(프로세스당 한 번). 바꿨으면 True."""
    if st.output_setting != "auto" or mode != "structured" or not grammar_too_large(error):
        return False
    if st.output_mode == "structured":
        st.output_mode = "plain"
        log.warning("LLM 출력 방식을 plain으로 바꾼다(구조화 출력 문법이 너무 크다)")
    return True


def _spend(st: LlmState, cost: float) -> None:
    st.spent_today += cost
    st.spent_total += cost
    for line in WARN_TOTAL_USD:
        if st.spent_total >= line and line not in st.warned:
            st.warned.add(line)
            log.warning("LLM 누적 추정 비용 %.0f달러를 넘었다", line)


def _blocked(st: LlmState) -> Optional[str]:
    if not st.enabled or st.client is None:
        return "llm_disabled"
    if st.stopped is not None:
        return st.stopped
    today = st.today()
    if st.day != today:
        st.day, st.spent_today = today, 0.0
    if st.spent_today >= st.budget_usd:
        return "llm_budget"
    if st.monotonic() < st.paused_until:
        return "llm_paused"
    return None


def _stop(st: LlmState, reason: str, line: str) -> None:
    if st.stopped is None:
        log.error(line)
    st.stopped = st.stopped or reason


def _after_call(st: LlmState, failure: Optional[str], warm_up: bool = False) -> None:
    if failure == "llm_auth":
        _stop(st, "llm_auth", "LLM 인증 실패(401·403): 이후 LLM 호출을 멈춘다")
    if warm_up:  # 예열은 연속 실패·연속 400에 세지 않는다
        return
    if failure == "llm_bad_request":
        st.bad_requests_in_row += 1
        if st.bad_requests_in_row >= BAD_REQUESTS_TO_STOP:
            _stop(st, "llm_bad_request", "LLM 요청 거절(400)이 연속 %d번: 이후 LLM 호출을 멈춘다" % BAD_REQUESTS_TO_STOP)
    else:
        st.bad_requests_in_row = 0
    if failure == "llm_rate_limited":
        st.paused_until = st.monotonic() + PAUSE_S
    if failure in _CALL_FAILURES:
        st.failures_in_row += 1
        if st.failures_in_row >= PAUSE_AFTER_FAILURES:
            st.paused_until = st.monotonic() + PAUSE_S
            st.failures_in_row = 0
    elif failure is None or failure not in ("llm_auth",):
        st.failures_in_row = 0


def _read_usage(st: LlmState, response: Any) -> Tuple[Dict[str, Any], float]:
    usage = getattr(response, "usage", None)

    def number(name: str) -> int:
        value = getattr(usage, name, None)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
    tokens = {"input_tokens": number("input_tokens"), "output_tokens": number("output_tokens"),
              "cache_read_tokens": number("cache_read_input_tokens"),
              "cache_write_tokens": number("cache_creation_input_tokens")}
    cost = estimate_cost(st.model, tokens["input_tokens"], tokens["output_tokens"],
                         tokens["cache_read_tokens"], tokens["cache_write_tokens"])
    return tokens, cost


def _text(response: Any) -> Optional[str]:
    for block in getattr(response, "content", None) or []:
        if getattr(block, "type", None) == "text":
            return getattr(block, "text", None)
    return None


async def understand_llm(text: str, ctx: UnderstandContext) -> Union[Intent, Understood]:
    """꺼져 있으면(llm_disabled) 예전과 같은 되묻기 의도(Intent, source="fallback")를 그대로 돌려준다: LLM 없이 도는
    팀원·CI·규칙 테스트의 동작이 바뀌지 않는다. 켜져 있으면 늘 Understood(의도, 사용량)."""
    st = _state
    if not st.enabled or st.client is None:
        return fallback_intent()
    blocked = _blocked(st)
    if blocked is not None:
        return _failed(st, None, blocked)
    mode = st.output_mode  # 호출을 시작할 때의 방식(지표 mode·해석 방식. 호출 중에 바뀌어도 이것을 쓴다)
    plain = mode == "plain"
    system, messages = build_prompt(text, ctx, mode)
    m2_limit = M2_LIMIT_S.get()
    timeout = sdk_timeout_s(m2_limit)
    started = st.monotonic()
    schema = None if plain else llm_schema()
    guess = estimate_cost(st.model, input_tokens=estimate_tokens(system, messages, schema))
    try:
        response = await asyncio.wait_for(
            _create(st, system, messages, schema, timeout, min(SDK_CONNECT_S, timeout)), call_timeout_s(m2_limit))
    except asyncio.CancelledError:  # 서버 M2 제한·턴 취소: 결과는 버리지만 비용은 추정해 센다
        _spend(st, guess)
        raise
    except Exception as error:  # noqa: BLE001 - SDK 예외는 종류로 나눈다(글자는 싣지 않는다)
        failure = classify_error(error)
        log.warning("LLM 호출 실패: %s (%s)", failure, type(error).__name__)
        _spend(st, guess)
        if not _switch_to_plain(st, error, mode):  # 바꾼 400은 연속 400에 세지 않는다(그 턴은 되묻는다)
            _after_call(st, failure)
        return _failed(st, started, failure, mode, cost_usd=guess)
    tokens, cost = _read_usage(st, response)
    _spend(st, cost)
    stop = getattr(response, "stop_reason", None)
    failure: Optional[str] = None
    intent: LlmIntent = _unknown()
    dropped: List[str] = []  # 합친 갈래에서 그 의도에 없는 칸에 온 값(버린 칸 이름. 지표에는 수만)
    if stop == "refusal":
        failure = "llm_refusal"
    elif stop == "max_tokens":
        failure = "llm_truncated"
    else:
        body = _text(response)
        try:
            if not isinstance(body, str):
                raise LlmShapeError("no text")
            # 일반 JSON 방식은 앞뒤 글·코드 울타리를 버리고 첫 객체만 읽고 빠진 칸을 채운다(그 뒤 검사는 같다)
            data = extract_json_object(body) if plain else json.loads(body)
            kind, slots, certainty = parse_llm_output(data, ctx.pending_question, dropped, lenient=plain)
            intent = LlmIntent(type=kind, slots=slots, certainty=certainty)
        except (ValueError, LlmShapeError, RecursionError) as error:  # RecursionError: 깊게 중첩된 출력
            if isinstance(error, LlmSlotError):
                failure = error.reason
            else:
                failure = "llm_invalid_json"
    _after_call(st, failure)
    if failure is not None:
        dropped = []  # 거절한 출력에서 세던 것은 버린다
    return Understood(intent=intent, llm=_usage(st, started, failure, mode, cost_usd=cost,
                                                dropped_fields=len(dropped) or None, **tokens),
                      dropped=tuple(dropped))


async def _create(st: LlmState, system: Any, messages: Any, schema: Any, timeout: float, connect: float) -> Any:
    """schema가 None이면 일반 JSON 방식(format 없음, max_tokens PLAIN_MAX_TOKENS)."""
    client = st.client.with_options(timeout=st.make_timeout(timeout, connect), max_retries=0)
    output_config: Dict[str, Any] = {"effort": EFFORT}
    if schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    params: Dict[str, Any] = {
        "model": st.model, "max_tokens": MAX_TOKENS if schema is not None else PLAIN_MAX_TOKENS,
        "system": system, "messages": messages, "output_config": output_config,
    }
    thinking = thinking_param(st.model, st.thinking_mode)
    if thinking is not None:
        params["thinking"] = thinking
    return await client.messages.create(**params)


WARMUP_TEXT = "여행 모드 켜 줘"


async def warm_up() -> Optional[str]:
    """서버 시작 때 뒤에서 한 번 부른다(프롬프트 캐시·연결 예열). 제한 WARMUP_TIMEOUT_S, 시작을 막지 않는다.
    연속 실패·연속 400에 세지 않고 비용은 센다. 401·403이면 이후 호출을 멈춘다. 돌려주는 값은 실패 이유(성공이면 None,
    꺼져 있거나 막혀 있으면 그 이유). 예외를 던지지 않는다(취소만 다시 던진다).
    LLM_OUTPUT_MODE=auto이고 구조화 방식 예열이 문법 크기 400이면 plain으로 바꾸고 plain으로 한 번 더 예열한다."""
    st = _state
    blocked = _blocked(st)
    if blocked is not None:
        return blocked
    plain = st.output_mode == "plain"
    system, messages = build_prompt(WARMUP_TEXT, UnderstandContext(session_id="warm-up", mode="daily"), st.output_mode)
    schema = None if plain else llm_schema()
    guess = estimate_cost(st.model, input_tokens=estimate_tokens(system, messages, schema))
    try:
        response = await asyncio.wait_for(
            _create(st, system, messages, schema, WARMUP_TIMEOUT_S, WARMUP_CONNECT_S), WARMUP_TIMEOUT_S)
    except asyncio.CancelledError:
        _spend(st, guess)
        raise
    except Exception as error:  # noqa: BLE001
        failure = classify_error(error)
        # 예열은 고정 발화와 빈 문맥이라 사용자 발화가 섞이지 않는다: API 오류 글을 한 번 남겨 원인을 찾게 한다
        # (키 모양은 가리고 ERROR_DETAIL_MAX자까지). 일반 턴의 실패 로그는 종류 이름만 남긴다.
        log.warning("LLM 예열 실패: %s (%s)%s", failure, type(error).__name__, error_detail(error))
        _spend(st, guess)
        _after_call(st, failure, warm_up=True)
        if _switch_to_plain(st, error, "plain" if plain else "structured") and st.output_mode == "plain":
            return await warm_up()
        return failure
    _spend(st, _read_usage(st, response)[1])
    log.info("LLM 예열 끝, 출력 %s", st.output_mode)
    return None


def start_warm_up() -> Optional["asyncio.Task[Optional[str]]"]:
    """켜져 있으면 예열을 뒤에서 시작하고 그 작업을 돌려준다(서버 종료 때 취소한다). 꺼져 있으면 None."""
    if not _state.enabled or _state.client is None:
        return None
    return asyncio.get_running_loop().create_task(warm_up())


def fallback_intent() -> Intent:
    """LLM 없이 되묻는 의도(규칙·LLM 모두 처리 못 함)."""
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id="clarify.unknown", source="fallback")
