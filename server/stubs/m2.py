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
    "ask.confirm_course.rain": "비 예보가 있어요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.hours": "영업 시간이 맞지 않는 곳이 있어요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.return": "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.violation": "조건에 맞지 않는 점이 있어요. 그래도 이 코스로 확정할까요?",
    "error.ambiguous_target": "어느 변경안인지 알려 주세요.",
    "error.proposal_not_open": "그 변경안은 이미 처리됐어요.",
    "error.invalid_state": "지금은 그 요청을 할 수 없어요.",
    "ack.start_travel": "여행 모드를 시작할게요.",
    "ack.end_trip": "여행을 마칠게요.",
    "ack.mode_daily": "일상 모드로 바꿀게요.",
    "ack.mode_care": "케어 모드로 바꿀게요.",
    "error.travel_only": "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요.",
    "ack.approved": "알겠어요, 그렇게 진행할게요.",
    "ack.rejected": "알겠어요, 그 안은 접어 둘게요.",
    "ack.held": "알겠어요, 결정은 나중에 해요.",
    "ask.press_confirm": "화면에서 확정을 눌러 주세요.",
    "ask.after_question": "질문이 끝난 뒤에 말씀해 주세요.",
    "clarify.reread_list": "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요.",
    "clarify.decision": "어떻게 할지 확실히 알아듣지 못했어요. 한 번 더 말씀해 주세요.",
    # 조건 변경·추천(stub은 값을 끼우지 않는다)
    "ack.already_set": "이미 그렇게 되어 있어요.",
    "rec.engine_failed": "추천을 가져오지 못했어요. 잠시 뒤 다시 요청해 주세요.",
    "rec.many.noq": "추천 후보를 찾았어요.",
    "rec.top": "추천 후보를 찾았어요.",
    "rec.violated": "추천 후보를 찾았어요. 다만 조건에 맞지 않는 점이 있어요.",
    "rec.unknown": "추천 후보를 찾았어요. 다만 확인이 필요한 조건이 있어요.",
    "rec.one": "조건에 맞는 곳을 한 곳 찾았어요.",
    "rec.none": "조건에 맞는 곳을 찾지 못했어요. 조건을 바꿔서 다시 말씀해 주세요.",
    "cond.applied": "조건을 반영했어요.",
    "cond.kept_itinerary": "조건을 반영했어요. 확정한 코스는 그대로 두었어요.",
    "cond.engine_failed": "조건은 반영했어요. 추천은 다시 요청해 주세요.",
    # 번호 선택의 코스 계산 실패. 변경안은 열지 않는다.
    "course.failed": "코스를 만들지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
    "dest.set": "목적지를 저장했어요.",
    "dest.not_found": "그 곳을 찾지 못해서 아무것도 저장하지 않았어요. 장소 이름을 다시 말씀해 주세요.",
    "dest.failed": "목적지를 저장하지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
}
_CLOSED = "조건이 바뀌어 그 안은 닫았어요. "
TEMPLATES["error.proposal_stale"] = "조건이 바뀌어 그 안은 닫았어요."
TEMPLATES["rec.many.closed"] = _CLOSED + TEMPLATES["rec.many.noq"]
for _base in ("rec.none", "rec.one", "rec.top", "rec.violated", "rec.unknown", "cond.applied", "cond.kept_itinerary", "cond.engine_failed", "dest.set"):
    TEMPLATES[_base + ".closed"] = _CLOSED + TEMPLATES[_base]
for _reason, _why in {"provider_unavailable": "바깥 정보를 지금 가져올 수 없어요.",
                      "provider_rate_limited": "요청이 많아서 바깥 정보를 잠시 가져올 수 없어요.",
                      "timeout": "추천을 찾는 데 시간이 너무 오래 걸렸어요."}.items():
    TEMPLATES["rec.engine_failed." + _reason] = _why + " 잠시 뒤 다시 요청해 주세요."
    TEMPLATES["cond.engine_failed." + _reason] = "조건은 반영했어요. " + _why + " 추천은 잠시 뒤 다시 요청해 주세요."
    TEMPLATES["cond.engine_failed." + _reason + ".closed"] = _CLOSED + TEMPLATES["cond.engine_failed." + _reason]


def understand(text: str, ctx: UnderstandContext) -> Intent:
    if text and "추천" in text:
        return load("intent", Intent, source="rule")
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id=CLARIFY_UNKNOWN, source="fallback")


def render(template_id: str, values: Dict[str, Any]) -> str:
    return TEMPLATES.get(template_id) or load("reply", TurnReply).text
