"""LLM 계층이 서버 안에서 쓰는 내부 모양(계약 schemas.py가 아니다. 밖으로 나가지 않는다).

원칙: 무슨 뜻인지는 LLM이 정하고, 해도 되는지는 서버가 정한다(docs/iaynu/llm-integration-design.md 1절).
- LLM은 확신도 숫자를 내지 않고 3단계(certainty)만 말한다. 서버가 고정 표(CERTAINTY_CONFIDENCE)로 숫자를 매긴다.
  최대 0.8이라 승인·종료(0.9)는 LLM 경로에서 바로 실행되지 않고 항상 확인 질문을 거친다.
- M2 understand는 Intent·LlmIntent·Understood(의도 + LLM 사용량) 가운데 하나를 돌려줄 수 있다.
  파이프라인(_understand)이 한 곳에서 풀어 Intent로 바꾸고, 슬롯 검사와 확신도 방어선을 건다.
"""

from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from schemas import Intent, IntentType

Certainty = Literal["clear", "likely", "unsure"]

# 서버 확신도 표. 읽기(0.5)·되돌릴 수 있는 변경(0.7)은 clear면 실행, likely 변경은 되묻기, 승인·종료(0.9)는 항상 확인.
CERTAINTY_CONFIDENCE: Dict[str, float] = {"clear": 0.8, "likely": 0.6, "unsure": 0.3}
# LLM 경로(source="llm") 의도가 가질 수 있는 가장 높은 확신도. 이보다 높게 들어오면(가짜 M2·외부 입력) 낮춘다.
LLM_MAX_CONFIDENCE = CERTAINTY_CONFIDENCE["clear"]


class LlmIntent(BaseModel):
    """LLM이 내는 의도(서버 내부). 확신도 숫자 대신 certainty 3단계."""

    model_config = ConfigDict(extra="forbid")

    type: IntentType
    slots: Dict[str, Any] = Field(default_factory=dict)
    certainty: Certainty
    needs_clarification: bool = False
    clarify_question_id: Optional[str] = None


def to_intent(llm: LlmIntent) -> Intent:
    """LlmIntent → Intent. 확신도는 서버 표로 매기고 source는 llm."""
    return Intent(type=llm.type, slots=dict(llm.slots), confidence=CERTAINTY_CONFIDENCE[llm.certainty],
                  needs_clarification=llm.needs_clarification, clarify_question_id=llm.clarify_question_id,
                  source="llm")


def cap_llm_confidence(intent: Intent) -> Intent:
    """source="llm"인 의도의 확신도를 LLM_MAX_CONFIDENCE 이하로 묶는다(규칙·폴백은 그대로)."""
    if intent.source == "llm" and intent.confidence > LLM_MAX_CONFIDENCE:
        return intent.model_copy(update={"confidence": LLM_MAX_CONFIDENCE})
    return intent


# 턴 지표 payload["llm"]에 싣는 칸. 이 밖의 칸(발화 원문·지시문·응답 글 등)은 버린다.
LLM_METRIC_KEYS = ("model", "latency_ms", "input_tokens", "output_tokens", "cache_read_tokens",
                   "cache_write_tokens", "failure", "cost_usd")


def llm_metrics(usage: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """LLM 사용량을 지표에 실을 모양으로 거른다. 정해진 칸만, 값은 숫자·짧은 글자(64자)·None만 남긴다."""
    if not usage:
        return None
    kept: Dict[str, Any] = {}
    for key in LLM_METRIC_KEYS:
        value = usage.get(key)
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) or (isinstance(value, str) and len(value) <= 64):
            kept[key] = value
    return kept or None


@dataclass(frozen=True)
class Understood:
    """M2 understand의 결과 + 그 호출의 LLM 사용량(모델·지연·토큰·실패 이유·추정 비용). 사용량은 턴 지표로 간다."""

    intent: Union[Intent, LlmIntent, Dict[str, Any]]
    llm: Optional[Dict[str, Any]] = None
