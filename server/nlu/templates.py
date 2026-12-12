"""응답 문장 템플릿. 숫자·시각은 받은 값을 자리에 끼우기만 하고 여기서 만들지 않는다(통합 규칙 4)."""

from typing import Any, Dict

# template_id -> 문장. 자리는 {이름}. TurnReply(pending_question 포함)는 파이프라인이 조립한다.
_TEMPLATES: Dict[str, str] = {
    "ask.approve_proposal": "이대로 확정할까요?",
    "ask.more_candidates": "나머지 후보도 들려 드릴까요?",
    # 파이프라인이 쓰는 템플릿(app/pipeline.py TEMPLATE_IDS). stubs/m2.py와 같은 문장이다.
    "need_trip": "먼저 여행 모드를 시작해 주세요.",
    "not_ready": "아직 그 요청은 처리할 수 없어요.",
    "sorry.retry": "죄송해요, 그사이 상황이 바뀌어서 처리하지 못했어요. 다시 말씀해 주세요.",
    "ack.start_travel": "여행 모드를 시작할게요.",
    "ack.stop_suggestions": "추천을 멈출게요.",
    "ack.reverted": "이전 코스로 돌아갈게요.",
    "ack.more_details": "나머지도 알려 드릴게요.",
    "ack.end_trip": "여행을 마칠게요.",
    "ack.approved": "알겠어요, 그렇게 진행할게요.",
    "ack.rejected": "알겠어요, 그 안은 접어 둘게요.",
    "ack.held": "알겠어요, 결정은 나중에 해요.",
    "ack.selected": "{rank}번으로 할게요.",
    "clarify.unknown": "잘 못 알아들었어요. 다시 말씀해 주세요.",
    "clarify.no_question": "어떤 말씀에 대한 답인지 모르겠어요. 다시 말씀해 주세요.",
    "clarify.unsupported_answer": "그 질문에는 다른 말로 답해 주세요.",
    "clarify.no_candidates": "고를 후보가 아직 없어요. 먼저 추천을 받아 볼까요?",
    "clarify.rank_out_of_range": "그 번호의 후보는 없어요. 다시 말씀해 주세요.",
    "clarify.repeat": "다시 말씀해 주세요.",
    "ask.confirm_course": "이 코스로 확정할까요?",
    "error.ambiguous_target": "어느 변경안인지 알려 주세요.",
    "error.proposal_not_open": "그 변경안은 이미 처리됐어요.",
    "error.invalid_state": "지금은 그 요청을 할 수 없어요.",
    "ask.press_confirm": "화면에서 확정을 눌러 주세요.",
    "ask.after_question": "질문이 끝난 뒤에 말씀해 주세요.",
    "clarify.reread_list": "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요.",
    "clarify.decision": "어떻게 할지 확실히 알아듣지 못했어요. 한 번 더 말씀해 주세요.",
}

TEMPLATE_IDS = tuple(_TEMPLATES)


def render(template_id: str, values: Dict[str, Any]) -> str:
    """템플릿 ID와 값으로 문장을 만든다. 모르는 ID, 모자란 값은 오류다(조용히 빈 문장을 만들지 않는다)."""
    if template_id not in _TEMPLATES:
        raise KeyError("알 수 없는 template_id: " + template_id)
    try:
        return _TEMPLATES[template_id].format(**values)
    except KeyError as missing:
        raise ValueError("{}에 필요한 값이 없습니다: {}".format(template_id, missing)) from None
