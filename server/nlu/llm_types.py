"""LLM 계층이 서버 안에서 쓰는 내부 모양(계약 schemas.py가 아니다. 밖으로 나가지 않는다).

원칙: 무슨 뜻인지는 LLM이 정하고, 해도 되는지는 서버가 정한다(docs/iaynu/llm-integration-design.md 1절).
- LLM은 확신도 숫자를 내지 않고 3단계(certainty)만 말한다. 서버가 고정 표(CERTAINTY_CONFIDENCE)로 숫자를 매긴다.
  최대 0.8이라 승인·종료(0.9)는 LLM 경로에서 바로 실행되지 않고 항상 확인 질문을 거친다.
- M2 understand는 Intent·LlmIntent·Understood(의도 + LLM 사용량) 가운데 하나를 돌려줄 수 있다.
  파이프라인(_understand)이 한 곳에서 풀어 Intent로 바꾸고, 슬롯 검사와 확신도 방어선을 건다.
"""

import math
import re
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field

from schemas import Intent, IntentType

Certainty = Literal["clear", "likely", "unsure"]

# 이 understand 호출의 서버 M2 제한 시간(초). 파이프라인이 호출 직전에 넣고, nlu.llm.sdk_timeout_s가 SDK 제한을 그보다
# 조금 짧게 정한다. 없으면 None(SDK 기본 제한).
M2_LIMIT_S: ContextVar[Optional[float]] = ContextVar("m2_limit_s", default=None)

# 서버 확신도 표. 읽기(0.5)·되돌릴 수 있는 변경(0.7)은 clear면 실행, likely 변경은 되묻기, 승인·종료(0.9)는 항상 확인.
CERTAINTY_CONFIDENCE: Dict[str, float] = {"clear": 0.8, "likely": 0.6, "unsure": 0.3}
# LLM 경로(source="llm") 의도가 가질 수 있는 가장 높은 확신도. 이보다 높게 들어오면(가짜 M2·외부 입력) 낮춘다.
LLM_MAX_CONFIDENCE = CERTAINTY_CONFIDENCE["clear"]


class LlmIntent(BaseModel):
    """LLM이 내는 의도(서버 내부). 확신도 숫자 대신 certainty 3단계.
    되묻기 문장(clarify_question_id)은 LLM이 고르지 않는다: 모르면 type=unknown이고 문장은 서버가 정한다."""

    model_config = ConfigDict(extra="forbid")

    type: IntentType
    slots: Dict[str, Any] = Field(default_factory=dict)
    certainty: Certainty


def to_intent(llm: LlmIntent) -> Intent:
    """LlmIntent → Intent. 확신도는 서버 표로 매기고 source는 llm. unknown이면 되묻기(clarify.unknown)."""
    unknown = llm.type == IntentType.UNKNOWN
    return Intent(type=llm.type, slots=dict(llm.slots), confidence=CERTAINTY_CONFIDENCE[llm.certainty],
                  needs_clarification=unknown, clarify_question_id="clarify.unknown" if unknown else None,
                  source="llm")


def cap_llm_confidence(intent: Intent) -> Intent:
    """규칙(source="rule")이 아닌 의도(llm·fallback)의 확신도를 LLM_MAX_CONFIDENCE 이하로 묶는다."""
    if intent.source != "rule" and intent.confidence > LLM_MAX_CONFIDENCE:
        return intent.model_copy(update={"confidence": LLM_MAX_CONFIDENCE})
    return intent


# 턴 지표 payload["llm"]에 싣는 칸. 이 밖의 칸(발화 원문·지시문·응답 글 등)은 버린다.
LLM_NUMBER_KEYS = ("latency_ms", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
                   "cost_usd", "dropped_fields")  # dropped_fields: 합친 갈래에서 버린 남의 칸 수(있을 때만)
LLM_METRIC_KEYS = ("model", "mode", "failure", "confidence_capped") + LLM_NUMBER_KEYS
LLM_OUTPUT_MODES = frozenset({"structured", "plain"})  # mode: 이 호출의 출력 방식(nlu.llm의 LLM_OUTPUT_MODE)
# 실패 이유(설계서 3절). 이 밖의 값은 "other"로 싣는다(글자를 그대로 싣지 않는다).
LLM_FAILURES = frozenset({
    "llm_disabled", "understand_timeout", "llm_timeout", "llm_rate_limited", "llm_overloaded", "llm_server_error",
    "llm_connection", "llm_auth", "llm_bad_request", "llm_refusal", "llm_truncated", "llm_invalid_json",
    "llm_invalid_slots", "llm_missing_required", "llm_budget", "llm_paused",
})
_MODEL_NAME = re.compile(r"[A-Za-z0-9.\-]{1,64}")


def llm_metrics(usage: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """LLM 사용량을 지표에 실을 모양으로 거른다(발화 글자가 섞여 나가지 않게 칸마다 모양을 고정한다).
    - model: 모델 이름 모양(영문·숫자·하이픈·점, 64자 이하)만
    - mode: 출력 방식(structured·plain)만
    - failure: LLM_FAILURES 안이면 그대로, 밖이면 "other"
    - 숫자 칸: 0 이상의 유한한 숫자만(NaN·inf·음수·글자·참거짓은 버림)
    - confidence_capped: True일 때만(서버가 확신도를 0.8로 묶었다)"""
    if not usage:
        return None
    kept: Dict[str, Any] = {}
    model = usage.get("model")
    if isinstance(model, str) and _MODEL_NAME.fullmatch(model):
        kept["model"] = model
    mode = usage.get("mode")
    if isinstance(mode, str) and mode in LLM_OUTPUT_MODES:
        kept["mode"] = mode
    failure = usage.get("failure")
    if failure is not None:
        kept["failure"] = failure if isinstance(failure, str) and failure in LLM_FAILURES else "other"
    for key in LLM_NUMBER_KEYS:
        value = usage.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
            kept[key] = value
    if usage.get("confidence_capped") is True:
        kept["confidence_capped"] = True
    return kept or None


@dataclass(frozen=True)
class Understood:
    """M2 understand의 결과 + 그 호출의 LLM 사용량(모델·지연·토큰·실패 이유·추정 비용). 사용량은 턴 지표로 간다."""

    intent: Union[Intent, LlmIntent, Dict[str, Any]]
    llm: Optional[Dict[str, Any]] = None
    # 합친 갈래에서 그 의도에 없는 칸에 값이 와서 버린 LLM 칸 이름(예: ("place", "area")). 평가 기록용이다:
    # 파이프라인·지표·로그는 읽거나 싣지 않는다(지표는 llm["dropped_fields"]의 수만).
    dropped: Tuple[str, ...] = ()
