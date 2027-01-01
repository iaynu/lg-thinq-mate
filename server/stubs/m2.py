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
    "rest.service_area_unavailable": "현재 경로에서 확인된 휴게소가 없어요. 안전한 곳에서 쉬어 가세요.",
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
    "ack.start_travel": "누구와 함께 가세요?",
    "ack.end_trip": "여행을 마칠게요.",
    "ack.screen": "알겠어요.",  # ⑥ 화면 동작
    "error.screen_unavailable": "지금 화면에서는 할 수 없어요.",
    "ack.depart": "다음 목적지로 출발할게요.",  # ⑧ 주행
    "ack.mode_daily": "일상 모드로 바꿀게요.",
    "ack.mode_care": "케어 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",
    "ack.mode_content": "콘텐츠 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",  # 1.5. 문장은 서버 ⑤에서 다듬는다
    "ack.mode_thinq": "ThinQ Mate 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",
    "ask.mode_switch": "진행 중인 여행은 그대로 둘까요?",
    "ack.trip_kept": "여행은 그대로 둘게요.",
    "ack.resume_travel": "하던 여행을 이어서 할게요.",
    "ack.resume_travel.pending": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 하나 있어요.",
    "ack.resume_travel.pendings": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 있어요.",
    "ack.mode_daily.ask": "일상 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_daily.kept": "일상 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_care.ask": "케어 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_care.kept": "케어 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_content.ask": "콘텐츠 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_content.kept": "콘텐츠 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_thinq.ask": "ThinQ Mate 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_thinq.kept": "ThinQ Mate 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ask.end_again": "끝낼지 한 번 더 여쭤볼게요. 진행 중인 여행은 그대로 둘까요?",
    "clarify.question_gone": "그 질문은 이미 지나갔어요.",
    "clarify.unsupported_answer": "그 질문에는 다른 말로 답해 주세요.",
    "error.travel_only": "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요.",
    "ack.approved": "알겠어요, 그렇게 진행할게요.",
    "ack.rejected": "알겠어요, 그 안은 접어 둘게요.",
    "ack.held": "알겠어요, 결정은 나중에 해요.",
    "ask.press_confirm": "화면에서 확정을 눌러 주세요.",
    "ask.after_question": "질문이 끝난 뒤에 말씀해 주세요.",
    "clarify.reread_list": "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요.",
    "clarify.name_not_in_list": "목록에서 찾지 못한 곳이 있어요. 화면의 목록을 다시 보고 이름이나 번호로 말씀해 주세요.",
    "clarify.name_ambiguous": "그 이름의 곳이 목록에 여럿 있어요. 번호로 말씀해 주세요.",
    "clarify.decision": "어떻게 할지 확실히 알아듣지 못했어요. 한 번 더 말씀해 주세요.",
    # 조건 변경·추천(stub은 값을 끼우지 않는다)
    "ack.already_set": "이미 그렇게 되어 있어요.",
    "ack.already_set.late": "지금 코스는 돌아오는 시각을 넘어요.",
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
    "course.too_many": "고른 곳이 너무 많아요. 코스에 담을 수 있는 만큼만 다시 골라 주세요.",
    "clarify.no_course_pick": "지금 조건에 맞는 곳이 없어서 코스를 만들지 않았어요. 조건을 바꾸거나 직접 골라 주세요.",
    "dest.set": "목적지를 저장했어요.",
    "dest.not_found": "그 곳을 찾지 못해서 아무것도 저장하지 않았어요. 장소 이름을 다시 말씀해 주세요.",
    "dest.failed": "목적지를 저장하지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
    "ack.start_travel.plain": "여행 모드를 시작할게요.",
    "dest.set.ask_arrive": "목적지를 저장했어요. 몇 시까지 도착하면 될까요?",
    "dest.which": "찾은 곳이 여럿이에요. 장소 이름으로 말씀해 주세요.",
    "prep.no_destination": "알겠어요. 목적지 없이 둘러볼게요.",
    "prep.set": "좋아요, 반영했어요.",
    "prep.skip": "알겠어요, 건너뛸게요.",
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
# 시각 조건(LLM PR 3b). stub은 값을 끼우지 않는다.
TEMPLATES["ask.time_choice"] = "오전이에요, 오후예요?"
TEMPLATES["clarify.time_choice"] = "오전인지 오후인지 붙여서 다시 말씀해 주세요."
TEMPLATES["clarify.time_choice.noon"] = "낮인지 밤인지 붙여서 다시 말씀해 주세요."
TEMPLATES["cond.time_order"] = "도착 시각보다 이른 귀가 시각이에요. 다시 말씀해 주세요."
TEMPLATES["cond.time_order.arrive"] = "귀가 시각보다 늦은 도착 시각이에요. 다시 말씀해 주세요."
for _id in ("ask.time_choice", "clarify.time_choice", "clarify.time_choice.noon"):
    TEMPLATES[_id + ".applied"] = "조건을 반영했어요. " + TEMPLATES[_id]
for _id in ("clarify.time_choice.applied", "clarify.time_choice.noon.applied"):
    TEMPLATES[_id + ".closed"] = _CLOSED + TEMPLATES[_id]
for _id in [t for t in list(TEMPLATES) if t.startswith(("rec.many", "rec.one", "rec.none", "rec.top", "rec.violated", "rec.unknown", "cond.applied",
                                                       "cond.kept_itinerary", "cond.engine_failed", "dest.set"))
            or ".applied" in t]:
    for _kind in (".time", ".time_all"):
        TEMPLATES[_id + _kind] = "시각을 정했어요. " + TEMPLATES[_id]
        TEMPLATES[_id + _kind + ".past"] = "시각을 정했어요. 이미 지난 시각이라 다음에 오는 그 시각으로 볼게요. " + TEMPLATES[_id]
# 준비 질문을 잇는 문장(app/prep.py CHAIN_IDS): 앞 문장 + 그 질문.
_PREP_ASK = (("companions", "누구와 함께 가세요?"), ("mood", "오늘은 어떤 여행이 끌리세요?"),
             ("return_by", "언제까지 집에 돌아오면 될까요?"))
for _base in ("prep.set", "prep.skip", "prep.no_destination", "cond.applied", "cond.applied.time", "cond.applied.time_all",
              "cond.applied.time.past", "cond.applied.time_all.past"):
    for _key, _ask in _PREP_ASK:
        TEMPLATES[_base + ".ask_" + _key] = TEMPLATES[_base] + " " + _ask
for _key, _ask in _PREP_ASK:  # 보기 답 뒤에는 질문만(확정 시연 대본 02·03)
    TEMPLATES["prep.set.ask_" + _key] = _ask
# 확정 시연 대본 04~07(nlu/templates.py). stub은 값을 끼우지 않는다.
TEMPLATES["rec.theme"] = "이런 여행은 어때요?"
TEMPLATES["revise.added.first"] = "첫 번째 추천을 경유지로 추가했어요. 이 코스로 출발할까요?"
TEMPLATES["ack.approved.course"] = "코스를 확정했어요."
# 명세 시연 카페·직행·회고·날씨 재확인(nlu/templates.py). stub은 값을 끼우지 않는다.
# 상태 묻기 코스 답(app/status.py, nlu/templates.py와 같은 뜻의 고정 문장)
TEMPLATES["status.itinerary.none"] = "아직 확정한 코스가 없어요."
TEMPLATES["status.itinerary.next_home"] = "다음 방문지와 귀가 예정 시각을 알려 드릴게요."
TEMPLATES["status.itinerary.next"] = "다음 방문지 도착 예정 시각을 알려 드릴게요."
TEMPLATES["status.itinerary.next_late_home"] = "다음 방문지와 귀가 예정 시각을 알려 드릴게요."
TEMPLATES["status.itinerary.next_only"] = "다음 방문지를 알려 드릴게요."
TEMPLATES["status.itinerary.home"] = "남은 방문지는 없어요. 귀가 예정 시각을 알려 드릴게요."
TEMPLATES["status.itinerary.done"] = "남은 방문지는 없어요."

TEMPLATES["rest.offer"] = "돌아가는 길에 카페에 들러 볼까요?"
TEMPLATES["rest.wait_changed"] = "카페 대기가 길어졌어요."
TEMPLATES["rest.offer.announce"] = "돌아가는 길에 카페에 들를 수 있어요."
TEMPLATES["rest.compare"] = "바로 갈 때와 카페에 들를 때를 비교했어요. 들를까요?"
TEMPLATES["clarify.visit_rest"] = "카페에 들를까요?"
TEMPLATES["rest.none"] = "지금은 들를 만한 카페를 찾지 못했어요."
TEMPLATES["rest.later"] = "다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?"
TEMPLATES["rest.later.noq"] = "다음에 갈 곳으로 남겨 둘게요."
TEMPLATES["answer.direct"] = "바로 돌아갈게요."
TEMPLATES["answer.direct.cancel"] = "알겠어요."
TEMPLATES["answer.rating"] = "기억해 둘게요."
TEMPLATES["answer.rating.skip"] = "알겠어요. 다음에 들려주세요."
TEMPLATES["ack.end_trip.rating"] = "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"
TEMPLATES["ask.confirm_advisory"] = "야외에 도착할 때 비 예보가 있어요. 그대로 갈까요?"
# 말 이해 ④ likely 확인 질문(nlu/templates.py와 같은 문장)
TEMPLATES["ask.likely.set_condition"] = "말씀하신 대로 조건을 바꿀까요?"
TEMPLATES["ask.likely.select_candidate"] = "말씀하신 곳으로 코스를 만들까요?"
TEMPLATES["ask.likely.edit_plan"] = "말씀하신 대로 코스 초안을 고칠까요?"
TEMPLATES["ask.likely.set_destination"] = "말씀하신 곳을 목적지로 할까요?"
TEMPLATES["answer.likely.no"] = "알겠어요. 다시 말씀해 주세요."


def understand(text: str, ctx: UnderstandContext) -> Intent:
    if text and "추천" in text:
        return load("intent", Intent, source="rule")
    return Intent(type=IntentType.UNKNOWN, confidence=0.0, needs_clarification=True,
                  clarify_question_id=CLARIFY_UNKNOWN, source="fallback")


def render(template_id: str, values: Dict[str, Any]) -> str:
    return TEMPLATES.get(template_id) or load("reply", TurnReply).text
