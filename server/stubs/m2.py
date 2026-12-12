"""M2 대화 이해 stub (개발 A). LLM 없이 고정 규칙만 쓴다.

understand: "추천"이 들어 있으면 고정 의도(recommend, source=rule), 아니면 unknown(source=fallback)으로 되묻는다.
render: 아는 템플릿이면 그 문장, 모르면 고정 문장. 숫자를 만들지 않는다(통합 규칙 4).
source는 항상 명시한다(기본값 llm에 기대지 않는다).
호출 규약(파이프라인이 받는 것): understand는 동기·비동기 모두 가능, render는 str을 돌려준다(TurnReply는 파이프라인이 조립한다).
"""

from typing import Any, Dict

from app.fixtures import load
from schemas import Intent, IntentType, TurnReply, UnderstandContext

CLARIFY_UNKNOWN = "clarify.unknown"
TEMPLATES = {
    CLARIFY_UNKNOWN: "잘 못 들었어요. 다시 말씀해 주세요.",
    "need_trip": "먼저 여행 모드를 시작해 주세요.",
    "not_ready": "아직 그 요청은 처리할 수 없어요.",
    "sorry.retry": "죄송해요, 그사이 상황이 바뀌어서 처리하지 못했어요. 다시 말씀해 주세요.",
    "clarify.repeat": "다시 말씀해 주세요.",
    "clarify.no_question": "어떤 말씀에 대한 답인지 모르겠어요. 다시 말씀해 주세요.",
    "ask.confirm_course": "이 코스로 확정할까요?",
    "error.ambiguous_target": "어느 변경안인지 알려 주세요.",
    "error.proposal_not_open": "그 변경안은 이미 처리됐어요.",
    "error.invalid_state": "지금은 그 요청을 할 수 없어요.",
    "ack.approved": "알겠어요, 그렇게 진행할게요.",
    "ack.rejected": "알겠어요, 그 안은 접어 둘게요.",
    "ack.held": "알겠어요, 결정은 나중에 해요.",
    "ask.press_confirm": "화면에서 확정을 눌러 주세요.",
    "ask.after_question": "질문이 끝난 뒤에 말씀해 주세요.",
    "clarify.reread_list": "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요.",
    "clarify.decision": "어떻게 할지 확실히 알아듣지 못했어요. 한 번 더 말씀해 주세요.",
}


def understand(text: str, ctx: UnderstandContext) -> Intent:
    if text and "추천" in text:
        return load("intent", Intent, source="rule")
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id=CLARIFY_UNKNOWN, source="fallback")


def render(template_id: str, values: Dict[str, Any]) -> str:
    return TEMPLATES.get(template_id) or load("reply", TurnReply).text
