"""M2 대화 이해 stub (개발 A). 입력과 상관없이 고정 의도·문장을 돌려준다."""

from typing import Any, Dict

from app.fixtures import load
from schemas import Intent, TurnReply, UnderstandContext


def understand(text: str, ctx: UnderstandContext) -> Intent:
    return load("intent", Intent)


def render(template_id: str, values: Dict[str, Any]) -> str:
    # 숫자를 만들지 않는다(통합 규칙 4).
    return load("reply", TurnReply).text
