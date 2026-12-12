"""LLM 자리. 아직 구현이 없어 항상 unknown을 돌려준다(source="fallback")."""

from schemas import Intent, IntentType, UnderstandContext


async def understand_llm(text: str, ctx: UnderstandContext) -> Intent:
    return Intent(
        type=IntentType.UNKNOWN,
        confidence=0.0,
        needs_clarification=True,
        clarify_question_id="clarify.unknown",
        source="fallback",
    )
