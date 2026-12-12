"""응답 문장 템플릿. 숫자·시각은 받은 값을 자리에 끼우기만 하고 여기서 만들지 않는다(통합 규칙 4)."""

from typing import Any, Dict, Optional

from schemas import PendingQuestion, TurnReply

# template_id -> (문장, 되묻는 질문 종류 또는 None). 자리는 {이름}.
_TEMPLATES: Dict[str, Any] = {
    "ask.approve_proposal": ("이대로 확정할까요?", "approve_proposal"),
    "ask.more_candidates": ("나머지 후보도 들려 드릴까요?", "more_candidates"),
    "ack.start_travel": ("여행 모드를 시작할게요.", None),
    "ack.stop_suggestions": ("추천을 멈출게요.", None),
    "ack.reverted": ("이전 코스로 돌아갈게요.", None),
    "ack.more_details": ("나머지도 알려 드릴게요.", None),
    "ack.end_trip": ("여행을 마칠게요.", None),
    "ack.approved": ("알겠어요, 그렇게 진행할게요.", None),
    "ack.rejected": ("알겠어요, 그 안은 접어 둘게요.", None),
    "ack.held": ("알겠어요, 결정은 나중에 해요.", None),
    "ack.selected": ("{rank}번으로 할게요.", None),
    "clarify.unknown": ("잘 못 알아들었어요. 다시 말씀해 주세요.", None),
    "clarify.no_question": ("어떤 말씀에 대한 답인지 모르겠어요. 다시 말씀해 주세요.", None),
    "clarify.unsupported_answer": ("그 질문에는 다른 말로 답해 주세요.", None),
    "clarify.no_candidates": ("고를 후보가 아직 없어요. 먼저 추천을 받아 볼까요?", None),
    "clarify.rank_out_of_range": ("그 번호의 후보는 없어요. 다시 말씀해 주세요.", None),
}

TEMPLATE_IDS = tuple(_TEMPLATES)


def render(template_id: str, values: Dict[str, Any]) -> TurnReply:
    """템플릿 ID와 값으로 응답을 만든다. 모르는 ID, 모자란 값은 오류다(조용히 빈 문장을 만들지 않는다)."""
    if template_id not in _TEMPLATES:
        raise KeyError("알 수 없는 template_id: " + template_id)
    sentence, question_kind = _TEMPLATES[template_id]
    try:
        text = sentence.format(**{k: v for k, v in values.items()})
    except KeyError as missing:
        raise ValueError("{}에 필요한 값이 없습니다: {}".format(template_id, missing)) from None
    pending: Optional[PendingQuestion] = None
    if question_kind:
        pending = PendingQuestion(
            question_id=template_id,
            kind=question_kind,
            proposal_id=values.get("proposal_id") if question_kind == "approve_proposal" else None,
        )
    return TurnReply(template_id=template_id, values=dict(values), text=text, pending_question=pending)
