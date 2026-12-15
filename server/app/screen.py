"""⑥ 화면 동작: 화면만 바꾸는 말("전체 코스 보여줘", "안내 멈춰", "소리 꺼")의 음성 처리기.

서버 상태는 바꾸지 않는다. 동작이 observed.ui_actions(지금 화면에서 가능한 동작) 안에 있을 때만 TurnReply.ui_action으로
화면에 넘기고, 아니면 "지금 화면에서는 할 수 없어요"라고 말한다. 질문은 그대로 둔다(화면만 바뀐다).
"""

from typing import Any

from schemas import ErrorCode, Intent, UiActionSlots

ACK_SCREEN = "ack.screen"                # "알겠어요."
SCREEN_UNAVAILABLE = "error.screen_unavailable"  # "지금 화면에서는 할 수 없어요."
SCREEN_TEMPLATE_IDS = (ACK_SCREEN, SCREEN_UNAVAILABLE)


def plan(intent: Intent, ctx: Any, keep: Any, clarify: str, min_confidence: float) -> Any:
    from app.pipeline import Plan  # 순환 가져오기를 피한다(pipeline이 이 파일을 가져온다)

    try:
        slots = UiActionSlots.model_validate(intent.slots)
    except ValueError:
        return Plan(intent.clarify_question_id or clarify, pending_question=keep, outcome="clarified")
    if intent.confidence < min_confidence:
        return Plan(intent.clarify_question_id or clarify, pending_question=keep, outcome="clarified")
    if slots.action not in (ctx.observed.ui_actions or []):
        return Plan(SCREEN_UNAVAILABLE, pending_question=keep, outcome="refused",
                    spoken_error=ErrorCode.INVALID_STATE.value)
    return Plan(ACK_SCREEN, pending_question=keep, ui_action=slots)
