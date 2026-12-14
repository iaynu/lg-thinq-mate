"""LLM 호출(LLM PR 4, 설계서 2·3·4절). 규칙이 처리하지 못한 발화만 여기로 온다(nlu.understand).

understand_llm(text, ctx)는 예외를 던지지 않는다. 켜져 있으면 늘 Understood(의도, 사용량)를 돌려준다(꺼져 있으면 예전과 같은 되묻기 Intent). 실패하면 의도는 unknown이고
사용량의 failure에 이유(nlu.llm_types.LLM_FAILURES)가 있다. 파이프라인이 실패 이유를 fallback_reason에 싣고 되묻는다.

- 켜기: LLM_ENABLED가 참이고 ANTHROPIC_API_KEY가 비어 있지 않을 때만(빈 문자열은 키 없음). 아니면 llm_disabled로
  규칙만 동작한다. 서버가 켜질 때 start()가 AsyncAnthropic을 하나 만들어 재사용한다. 키는 SDK가 환경 변수에서 직접
  읽는다(이 코드는 키 값을 변수에 담거나 로그·응답·지표에 싣지 않는다).
- 호출: with_options(timeout, max_retries=0), model=LLM_MODEL, max_tokens 300, output_config(effort low, json_schema).
  temperature 같은 값은 넣지 않는다. stop_reason이 refusal·max_tokens면 실패. type=="text" 블록에서 읽는다.
- 제한 시간: sdk_timeout_s()가 서버 M2 제한보다 조금 짧게 정한다(연결 0.5초). 서버 M2 제한이 마지막 안전망이다.
- 재시도 0번. 연속 5번 실패하거나 429면 30초 동안 부르지 않고 바로 되묻는다(llm_paused). 401·403이면 이후 호출을
  멈추고 로그 한 줄(llm_auth).
- 일일 상한 LLM_DAILY_BUDGET_USD(기본 2달러): 호출마다 사용량으로 비용을 추정해 더한다(실패·끊긴 호출은 입력 토큰
  추정값으로). 넘으면 그날은 부르지 않는다(llm_budget). 누적 50·80달러에 경고 로그.
- 발화 원문은 로그에 남기지 않는다(예외는 종류 이름만).
"""

import asyncio
import json
import logging
import math
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional, Tuple, Union

from nlu.llm_prompt import build_prompt
from nlu.llm_schema import LlmShapeError, LlmSlotError, llm_schema, parse_llm_output
from nlu.llm_types import M2_LIMIT_S, LlmIntent, Understood
from schemas import Intent, IntentType, UnderstandContext

log = logging.getLogger("nlu.llm")

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 300
EFFORT = "low"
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


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def sdk_timeout_s(m2_limit_s: Optional[float]) -> float:
    """SDK 제한 시간: SDK_TIMEOUT_S와 (서버 M2 제한 − SDK_MARGIN_S) 중 작은 값(SDK_MIN_S 이상).
    서버 M2 제한은 파이프라인이 nlu.llm_types.M2_LIMIT_S로 알려 준다(없으면 SDK_TIMEOUT_S)."""
    if m2_limit_s is None:
        return SDK_TIMEOUT_S
    return max(SDK_MIN_S, min(SDK_TIMEOUT_S, m2_limit_s - SDK_MARGIN_S))


def estimate_cost(model: str, input_tokens: float = 0, output_tokens: float = 0,
                  cache_read: float = 0, cache_write: float = 0) -> float:
    price_in, price_out = PRICES.get(model, _FALLBACK_PRICE)
    return (input_tokens * price_in + cache_read * price_in * 0.1 + cache_write * price_in * 1.25
            + output_tokens * price_out) / 1_000_000


def estimate_tokens(system: Any, messages: Any) -> int:
    """실패·끊긴 호출의 입력 토큰 추정값. 한국어는 글자 하나를 토큰 하나로 넉넉히 센다."""
    return len(json.dumps(system, ensure_ascii=False)) + len(json.dumps(messages, ensure_ascii=False))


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


@dataclass
class LlmState:
    """프로세스에 하나. 서버가 켜질 때 start()가 채운다(테스트는 install()로 가짜 클라이언트를 넣는다)."""

    enabled: bool = False
    client: Any = None
    model: str = DEFAULT_MODEL
    budget_usd: float = DEFAULT_BUDGET_USD
    make_timeout: Callable[[float, float], Any] = lambda total, connect: total
    monotonic: Callable[[], float] = time.monotonic
    today: Callable[[], date] = lambda: datetime.now(KST).date()
    failures_in_row: int = 0
    paused_until: float = 0.0
    auth_stopped: bool = False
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
    """서버가 켜질 때 한 번. 켜기 조건을 보고 AsyncAnthropic을 하나 만든다. 로그는 "LLM 꺼짐" 또는 "LLM 켜짐, 모델"."""
    env = os.environ if env is None else env
    model = (env.get("LLM_MODEL") or "").strip() or DEFAULT_MODEL
    try:
        budget = float(env.get("LLM_DAILY_BUDGET_USD") or DEFAULT_BUDGET_USD)
    except ValueError:
        budget = DEFAULT_BUDGET_USD
    if not math.isfinite(budget) or budget < 0:
        budget = DEFAULT_BUDGET_USD
    on = _truthy(env.get("LLM_ENABLED")) and bool((env.get("ANTHROPIC_API_KEY") or "").strip())
    if not on:
        install(budget_usd=budget, model=model)
        log.info("LLM 꺼짐")
        return _state
    try:
        import anthropic  # 3.9 venv에는 없다: 켤 때만 가져온다
    except ImportError:
        install(budget_usd=budget, model=model)
        log.info("LLM 꺼짐")
        return _state
    client = anthropic.AsyncAnthropic()  # 키는 SDK가 ANTHROPIC_API_KEY에서 읽는다
    install(enabled=True, client=client, model=model, budget_usd=budget,
            make_timeout=lambda total, connect: anthropic.Timeout(total, connect=connect))
    log.info("LLM 켜짐, %s", model)
    return _state


def _unknown() -> LlmIntent:
    return LlmIntent(type=IntentType.UNKNOWN, slots={}, certainty="unsure")


def _usage(st: LlmState, started: Optional[float], failure: Optional[str] = None, **numbers: Any) -> Dict[str, Any]:
    usage: Dict[str, Any] = {"model": st.model}
    if started is not None:
        usage["latency_ms"] = int((st.monotonic() - started) * 1000)
    if failure is not None:
        usage["failure"] = failure
    usage.update({k: v for k, v in numbers.items() if v is not None})
    return usage


def _failed(st: LlmState, started: Optional[float], failure: str, **numbers: Any) -> Understood:
    return Understood(intent=_unknown(), llm=_usage(st, started, failure, **numbers))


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
    if st.auth_stopped:
        return "llm_auth"
    today = st.today()
    if st.day != today:
        st.day, st.spent_today = today, 0.0
    if st.spent_today >= st.budget_usd:
        return "llm_budget"
    if st.monotonic() < st.paused_until:
        return "llm_paused"
    return None


def _after_call(st: LlmState, failure: Optional[str]) -> None:
    if failure == "llm_auth":
        if not st.auth_stopped:
            log.error("LLM 인증 실패(401·403): 이후 LLM 호출을 멈춘다")
        st.auth_stopped = True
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
    system, messages = build_prompt(text, ctx)
    timeout = sdk_timeout_s(M2_LIMIT_S.get())
    started = st.monotonic()
    guess = estimate_cost(st.model, input_tokens=estimate_tokens(system, messages))
    try:
        client = st.client.with_options(timeout=st.make_timeout(timeout, min(SDK_CONNECT_S, timeout)), max_retries=0)
        response = await client.messages.create(
            model=st.model, max_tokens=MAX_TOKENS, system=system, messages=messages,
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": llm_schema()}},
        )
    except asyncio.CancelledError:  # 서버 M2 제한·턴 취소: 결과는 버리지만 비용은 추정해 센다
        _spend(st, guess)
        raise
    except Exception as error:  # noqa: BLE001 - SDK 예외는 종류로 나눈다(글자는 싣지 않는다)
        failure = classify_error(error)
        log.warning("LLM 호출 실패: %s (%s)", failure, type(error).__name__)
        _spend(st, guess)
        _after_call(st, failure)
        return _failed(st, started, failure, cost_usd=guess)
    tokens, cost = _read_usage(st, response)
    _spend(st, cost)
    stop = getattr(response, "stop_reason", None)
    failure: Optional[str] = None
    intent: LlmIntent = _unknown()
    if stop == "refusal":
        failure = "llm_refusal"
    elif stop == "max_tokens":
        failure = "llm_truncated"
    else:
        body = _text(response)
        try:
            data = json.loads(body) if isinstance(body, str) else None
            if data is None:
                raise LlmShapeError("no text")
            kind, slots, certainty = parse_llm_output(data, ctx.pending_question)
            intent = LlmIntent(type=kind, slots=slots, certainty=certainty)
        except (ValueError, LlmShapeError) as error:
            if isinstance(error, LlmSlotError):
                failure = error.reason
            else:
                failure = "llm_invalid_json"
    _after_call(st, failure)
    return Understood(intent=intent, llm=_usage(st, started, failure, cost_usd=cost, **tokens))


def fallback_intent() -> Intent:
    """LLM 없이 되묻는 의도(규칙·LLM 모두 처리 못 함)."""
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id="clarify.unknown", source="fallback")
