"""말 이해 ④: LLM이 "그럴듯하다(likely)"로만 읽은 말을 확인 질문으로 되살린다(Fable 권장 ①, 주인 승인 2026-12-20).

예전에는 likely(확신도 0.6)로 읽은 변경 의도가 변경 기준(0.7)에 못 미쳐 "잘 못 알아들었어요"로 끝났다. 이제 되돌릴 수
있는 변경(조건 바꾸기·코스 담기·초안 고치기·목적지 정하기)이면 "~할까요?"로 묻고, "응"(또는 [네] 버튼)이면 그 의도를
LLM clear와 같은 확신도(0.8)로 route에 다시 넣는다. "아니"면 아무것도 하지 않는다. LLM을 다시 부르거나 지시문을 바꾸지
않는다.

지키는 것
- 승인·거절·보류·출발·종료·기억 지우기 같은 위험 의도는 되살리지 않는다(예전 그대로: 결정은 _decision의 되묻기, 종료는
  종료 재확인, 출발은 되묻기). 확정 일정은 여전히 승인 게이트(_op_decide)로만 바뀐다.
- 열린 변경안이 있거나 이미 걸린 질문이 있으면 되살리지 않는다(예전 그대로 "잘 못 알아들었어요" + 질문 유지). 걸린 승인
  질문을 이 질문으로 바꿔치지 않기 위해서다.
- 질문은 기존 종류 other(question_id "likely:<턴 ID>", 보기 yes·no)라 계약이 바뀌지 않는다. 유효 시간(60초)과 버튼
  규칙은 다른 질문과 같다(TOUCH_UNTIMED에 넣지 않았다).
- 규칙(rule, 1.0)으로 읽은 말은 처음부터 기준을 넘으므로 이 길을 타지 않는다. 시연 대본 문장의 결과는 그대로다.

추측한 의도는 서버 안 기록(질문 ID → Intent)으로만 둔다. 밖(질문·응답·이벤트·지표)에 싣지 않는다. 질문이 유효한지는
세션 질문 규칙이 정하고, 여기 기록은 질문 ID로 꺼내기만 한다(가장 오래된 것부터 버리는 상한 있음).
"""

import importlib
import threading
from collections import OrderedDict
from dataclasses import replace
from typing import Any, Optional

from nlu.understand import LIKELY_PREFIX
from schemas import Intent, IntentType, PendingQuestion, QuestionChoice

LIKELY_MIN = 0.6           # LLM likely의 확신도(nlu/llm_types.CERTAINTY_CONFIDENCE). 이보다 낮으면(unsure) 되살리지 않는다
REVIVED_CONFIDENCE = 0.8   # "응" 뒤 다시 넣는 확신도(LLM clear와 같다). 변경 기준 0.7을 넘고 승인·종료·출발 기준 0.9는 못 넘는다
GUESSES_MAX = 256

# 되살리는 의도와 묻는 문장. 숫자·이름을 넣지 않는다(LLM 슬롯 값을 소리 내어 읽지 않는다).
ASK = {
    IntentType.SET_CONDITION: "ask.likely.set_condition",
    IntentType.SELECT_CANDIDATE: "ask.likely.select_candidate",
    IntentType.EDIT_PLAN: "ask.likely.edit_plan",
    IntentType.SET_DESTINATION: "ask.likely.set_destination",
}
ANSWER_NO = "answer.likely.no"
TEMPLATE_IDS = (*ASK.values(), ANSWER_NO)
CHOICES = (QuestionChoice(value="yes", label="네"), QuestionChoice(value="no", label="아니요"))

_guesses: "OrderedDict[str, Intent]" = OrderedDict()
_lock = threading.Lock()


def _remember(question_id: str, intent: Intent) -> None:
    with _lock:
        _guesses[question_id] = intent
        _guesses.move_to_end(question_id)
        while len(_guesses) > GUESSES_MAX:
            _guesses.popitem(last=False)


def _take(question_id: str) -> Optional[Intent]:
    with _lock:
        return _guesses.pop(question_id, None)


def clear() -> None:
    """시험용: 기록을 비운다."""
    with _lock:
        _guesses.clear()


def revivable(intent: Intent, ctx: Any, threshold: float) -> bool:
    """확인 질문으로 되살릴 말인가: LLM이 likely 이상·기준 미만으로 읽은 되돌릴 수 있는 변경 의도이고, 열린 변경안과
    걸린 질문이 없다."""
    return (intent.source == "llm" and intent.type in ASK and not intent.needs_clarification
            and LIKELY_MIN <= intent.confidence < threshold
            and not ctx.open_proposals and ctx.pending_question is None)


def ask(intent: Intent, ctx: Any) -> Any:
    """확인 질문을 건다. 상태는 바꾸지 않는다(질문만 반영 때 걸린다)."""
    pipeline = importlib.import_module("app.pipeline")
    question_id = LIKELY_PREFIX + ctx.turn.id
    _remember(question_id, intent)
    question = PendingQuestion(question_id=question_id, kind="other", choices=list(CHOICES))
    return pipeline.Plan(ASK[intent.type], pending_question=question, outcome="clarified",
                         template_without_question=pipeline.CLARIFY_UNKNOWN)


def answer(question: PendingQuestion, value: str, ctx: Any) -> Any:
    """확인 질문의 답. yes면 기억한 의도를 확신도 0.8로 route에 다시 넣는다(질문은 지운다). no면 아무것도 하지 않는다.
    기억이 없으면(서버가 다시 시작했거나 밀려남) 질문이 지나간 것으로 답한다."""
    pipeline = importlib.import_module("app.pipeline")
    guess = _take(question.question_id)
    if value != "yes":
        return pipeline.Plan(ANSWER_NO, pending_question=None)
    if guess is None:
        return pipeline.Plan(pipeline.QUESTION_GONE, pending_question=None, outcome="refused")
    planned = pipeline.route(guess.model_copy(update={"confidence": REVIVED_CONFIDENCE}), ctx)
    return _without_this_question(planned, pipeline.KEEP)


def _without_this_question(planned: Any, keep: str) -> Any:
    """다시 넣은 의도의 Plan이 "질문 유지"면 이 확인 질문을 다시 싣지 않게 지운다. 계산 뒤 Plan(respond)도 같다."""
    if planned.pending_question == keep:
        planned = replace(planned, pending_question=None)
    if planned.respond is not None:
        respond = planned.respond
        planned = replace(planned, respond=lambda computed: _without_this_question(respond(computed), keep))
    return planned
