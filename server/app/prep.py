"""준비 질문(계약 1.5 PrepQuestionKey)의 음성 쪽: 목적지 → 도착 시각(목적지 없음이면 귀가 시각).

버튼 흐름은 POST /v1/trips/{id}/ask(app/main.py)가 같은 질문(question)을 걸고, 목적지는 POST /v1/trips/{id}/destination,
시각은 조건 변경으로 받는다. 음성도 같은 질문 모양·같은 core 연산을 쓴다.
- 여행을 새로 시작하는 응답("여행 모드를 시작할게요. 어디로 가세요?")이 목적지 질문을 건다(question_id는 버튼과 같은
  "prep:<여행ID>:destination"이라 여행 ID를 미리 정한다).
- 목적지 질문에 장소 이름으로 답하면 set_destination 길(pipeline._destination, core set_destination 연산)을 타고,
  저장하면 이어서 도착 시각 질문(prep:<여행ID>:arrive_by)을 건다. 함께 말한 조건이 있으면 묻지 않는다.
- 찾은 목적지가 여럿이면 어느 곳인지 되묻고(목적지 질문은 그대로 둔다), 못 찾으면 기존 dest.not_found로 다시 묻는다.
- "정해진 곳 없어요"(보기 none)는 원장에 아무것도 넣지 않고 귀가 시각 질문(prep:<여행ID>:return_by)으로 넘어간다.
- 시각 답("3시까지", "오후 두 시")은 이미 있는 condition_value 길(nlu._typed_answer → 조건 변경)이 받는다.
  날짜 없는 시각은 지금 이후 처음 오는 그 시각이다(app/times.py).
"""

import dataclasses
import importlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

from schemas import PendingQuestion, QuestionChoice, TripConditionInput

# 준비 질문 키 → (질문 종류, 조건 키, 묻는 말, 보기). 보기 값 unlimited·skip·none은 약속한 값(PendingQuestion.choices).
# 동행·무드 보기 값은 계약 1.5.1에서 확정했다(schemas.PrepQuestionKey 설명, 개발 C 엔진과 같은 값):
# companions = solo·friends·family, mood = relaxed·food·culture·view. skip은 원장에 넣지 않는다.
# 화면 버튼은 UI 기준본대로 분위기 3개(relaxed·food·culture)다. view(경치)는 말로만 받는다(계약 값 목록에는 있다).
# TBD: 귀가 보기 시각은 서버 ③에서 확정한다. 말로 온 답의 변환표도 서버 ③(contract-1.5.1-notes.md 남은 일).
PREP_QUESTIONS: Dict[str, Tuple[str, Optional[str], str, List[Tuple[str, str]]]] = {
    "destination": ("destination", None, "어디로 가세요?", [("none", "정해진 곳 없어요")]),
    "arrive_by": ("condition_value", "arrive_by", "몇 시까지 도착하면 될까요?", [("unlimited", "상관없어요")]),
    "return_by": ("condition_value", "return_by", "언제까지 집에 돌아오면 될까요?",
                  [("18:00", "오후 6시"), ("21:00", "밤 9시"), ("00:00", "자정"), ("unlimited", "내일 아무 때나")]),
    "companions": ("condition_value", "companions", "누구와 함께 가세요?",
                   [("solo", "혼자"), ("friends", "친구·연인과"), ("family", "가족과"), ("skip", "건너뛰기")]),
    "mood": ("condition_value", "mood", "어떤 여행이 끌리세요?",
             [("relaxed", "휴식"), ("food", "맛집"), ("culture", "문화·전시"), ("skip", "건너뛰기")]),
}

START_PLAIN = "ack.start_travel.plain"      # 질문을 실을 수 없을 때의 여행 시작 문장
DEST_ASK_ARRIVE = "dest.set.ask_arrive"     # "{name}, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"
DEST_WHICH = "dest.which"                   # "{name} 중 어디로 갈까요?"(name에 이름 여럿을 쉼표로)
NO_DEST_ASK_RETURN = "prep.no_destination"  # "알겠어요. 언제까지 집에 돌아오면 될까요?"
NO_DEST_PLAIN = "prep.no_destination.plain"
# 시각 답 뒤에 분위기 질문을 잇는 문장(원래 문장 + ".ask_mood"), 분위기·동행 답의 문장
ASK_MOOD = ".ask_mood"
CHAIN_BASES = ("cond.applied", "cond.applied.time", "cond.applied.time.past")
MOOD_SET_ASK = "prep.mood.set.ask_companions"    # "좋아요. 누구와 함께 가세요?"
MOOD_SKIP_ASK = "prep.mood.skip.ask_companions"  # "알겠어요. 누구와 함께 가세요?"
PREP_SET = "prep.set"                            # "좋아요, 반영했어요."
PREP_SKIP = "prep.skip"                          # "알겠어요, 건너뛸게요."
NEXT_KEY = {"mood": "companions"}                # 분위기 → 동행
EXTRA_VALUES = {"mood": ("view",)}               # 말로만 받는 보기 값
TEMPLATE_IDS = (START_PLAIN, DEST_ASK_ARRIVE, DEST_WHICH, NO_DEST_ASK_RETURN, NO_DEST_PLAIN,
                *(base + ASK_MOOD for base in CHAIN_BASES), MOOD_SET_ASK, MOOD_SKIP_ASK, PREP_SET, PREP_SKIP)
WHICH_MAX = 3  # 되물을 때 읽어 주는 목적지 수


def question(trip_id: str, key: str) -> PendingQuestion:
    """준비 질문 하나. 버튼(POST /ask)과 음성이 같은 모양을 쓴다."""
    kind, condition_key, _text, choices = PREP_QUESTIONS[key]
    return PendingQuestion(question_id="prep:%s:%s" % (trip_id, key), kind=kind, condition_key=condition_key,
                           choices=[QuestionChoice(value=value, label=label) for value, label in choices])


def text(key: str) -> str:
    return PREP_QUESTIONS[key][2]


def _pipeline() -> Any:
    return importlib.import_module("app.pipeline")  # pipeline이 이 파일을 부를 때 읽는다(순환 가져오기 없이)


def start_travel(trip_id: str, apply: Any) -> Any:
    """새 여행 시작 응답: 목적지 질문을 건다."""
    p = _pipeline()
    return p.Plan(p.ACK_START_TRAVEL, pending_question=question(trip_id, "destination"),
                  template_without_question=START_PLAIN, apply=apply)


def asked_destination(ctx: Any) -> bool:
    asked = ctx.pending_question
    return asked is not None and asked.kind == "destination" and asked.question_id.startswith("prep:")


def after_destination(plan: Any, ctx: Any, sets: Sequence[TripConditionInput]) -> Any:
    """목적지 질문에 답해 목적지를 저장한 응답이면 이어서 도착 시각을 묻는다. 함께 말한 조건이 있거나(되읽기 문장)
    그 밖의 응답이면 그대로 둔다."""
    p = _pipeline()
    if not asked_destination(ctx) or sets or plan.template_id != p.DEST_SET or ctx.trip is None:
        return plan
    return p.replace(plan, template_id=DEST_ASK_ARRIVE, template_without_question=plan.template_id,
                     pending_question=question(ctx.trip.id, "arrive_by"))


def which_destination(found: Sequence[dict]) -> Optional[Any]:
    """찾은 목적지가 여럿이면 어느 곳인지 되묻는 Plan(질문은 그대로 둔다). 하나 이하면 None."""
    names = list(dict.fromkeys(d.get("name") for d in found if d.get("name")))
    if len(names) < 2:
        return None
    p = _pipeline()
    return p.Plan(DEST_WHICH, values={"name": ", ".join(names[:WHICH_MAX])}, pending_question=p.KEEP,
                  outcome="clarified")


def no_destination(ctx: Any) -> Any:
    """목적지 질문에 "정해진 곳 없어요"(none): 원장은 그대로 두고 귀가 시각을 묻는다."""
    p = _pipeline()
    return p.Plan(NO_DEST_ASK_RETURN, pending_question=question(ctx.trip.id, "return_by"),
                  template_without_question=NO_DEST_PLAIN)


def after_time(plan: Any, ctx: Any, answered_keys: Any) -> Any:
    """도착(귀가) 시각 준비 질문에 시각으로 답한 응답이면 이어서 분위기를 묻는다(버튼 흐름의 순서: 목적지 → 도착 시각
    → 분위기 → 동행). 묻지 않는 경우: 그 질문이 아니거나, 그 키를 이번에 바꾸지 않았거나, 문장이 시각 답이 아니다."""
    asked = ctx.pending_question
    if (asked is None or not asked.question_id.startswith("prep:") or asked.kind != "condition_value"
            or asked.condition_key not in ("arrive_by", "return_by") or asked.condition_key not in answered_keys
            or plan.pending_question is not None or plan.template_id not in CHAIN_BASES or ctx.trip is None):
        return plan
    return dataclasses.replace(plan, template_id=plan.template_id + ASK_MOOD, template_without_question=plan.template_id,
                               pending_question=question(ctx.trip.id, "mood"))


def answer(intent: Any, ctx: Any, asked: PendingQuestion, value: str, conditions: Any) -> Any:
    """분위기·동행 질문의 답(말과 보기 버튼 같은 길). 값은 원장에 그대로 저장하고(PATCH 조건과 같은 키·값),
    건너뛰기(skip)는 원장에 넣지 않는다. 이어서 다음 준비 질문(분위기 → 동행)을 건다."""
    p = _pipeline()
    key = asked.condition_key
    if value not in {c.value for c in asked.choices} | set(EXTRA_VALUES.get(key, ())) or ctx.trip is None:
        return p.Plan(p.CLARIFY_UNSUPPORTED, pending_question=p.KEEP, outcome="clarified")
    following = question(ctx.trip.id, NEXT_KEY[key]) if key in NEXT_KEY else None
    if value == "skip":
        return p.Plan(MOOD_SKIP_ASK if following else PREP_SKIP, pending_question=following,
                      template_without_question=PREP_SKIP)
    plan = conditions(intent.model_copy(update={"type": p.IntentType.SET_CONDITION,
                                                "slots": {"conditions": [{"key": key, "value": value}]}}), ctx)
    if plan.compute is not None or plan.respond is not None or plan.template_id not in (
            p.COND_APPLIED, p.COND_KEPT_ITINERARY, p.ALREADY_SET):
        return plan  # 추천을 다시 계산하는 길이거나 받지 못한 답: 그대로 둔다
    return dataclasses.replace(plan, template_id=MOOD_SET_ASK if following else PREP_SET, pending_question=following,
                               template_without_question=PREP_SET)
