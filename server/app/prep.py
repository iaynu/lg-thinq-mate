"""준비 질문(계약 1.5.3 PrepQuestionKey)의 순서와 음성·버튼 공통 처리.

질문 순서는 이 파일의 ORDER 하나로 정한다: 동행(companions) → 분위기(mood) → 귀가 시각(return_by).
- 여행 시작 응답("누구와 함께 가세요?", 확정 시연 대본 01)이 ORDER의 첫 질문을 건다(question_id는 버튼과 같은
  "prep:<여행ID>:<키>"라 여행 ID를 미리 정한다). 목적지 없이 시작한다.
- POST /v1/trips/{id}/ask(app/main.py)는 key가 없으면 "처음부터 다시"로 ORDER의 첫 질문을 건다. 이 흐름의 질문은
  question_id 끝에 ":again"을 붙여, 이미 아는 답도 다시 묻는다(덮어쓴다). 흐름의 종류는 여행에 저장하지 않고 걸린
  질문에만 싣는다.
- 준비 질문에 답하면(말·보기 버튼 같은 길) 다음 질문을 잇는다(next_key). 보통 흐름은 원장에 이미 있는 키를 건너뛴다.
  더 물을 것이 없으면 그 턴에 바로 추천한다(app/pipeline.py가 추천 계산을 붙인다). 이 흐름은 도착 시각(arrive_by)을
  묻지 않는다.
- 목적지 우선 흐름은 그대로 둔다: "경주 가자"는 기존 목적지 확정 길(pipeline._destination)을 탄다. 목적지 질문
  (POST /ask key=destination)에 장소로 답하면 도착 시각(arrive_by)을 묻고, 그 답 뒤로는 ORDER를 이어 묻는다(귀가 시각은
  도착 시각을 이미 받았으므로 건너뛴다). "정해진 곳 없어요"(none)는 원장을 그대로 두고 ORDER의 첫 질문으로 간다.
- 시각 답("3시까지", "오후 두 시")은 이미 있는 condition_value 길(nlu._typed_answer → 조건 변경)이 받는다.
  날짜 없는 시각은 지금 이후 처음 오는 그 시각이다(app/times.py).
- 지역 먼저 묻기(216곳 지역 파일, travel/region_first.py가 켜졌을 때만. 주인 결정 2026-12-21): 첫 질문이
  "어느 지역으로 가세요?"(목적지 질문, REGION_TEXT)다. 보기는 "정해진 곳 없어요"(none)와 지역 이름 전부(값 = 이름)라
  보기 버튼과 말("경주", "경주 가자")이 같은 목적지 저장 길을 탄다. 지역으로 답하면 도착 시각을 묻지 않고 ORDER(동행
  → 분위기 → 귀가 시각)를 잇는다. "처음부터 다시"(POST /ask key 없음)도 지역부터 묻는다. 지역 파일에 표시가 없으면
  (spec·demo16 등) 예전 순서 그대로다.
  켜고 끄기: TRAVEL_REGION_QUESTION=on|off. 비우면 216곳 시연(places216 프로필)은 켜고, 통합 프로필(unified·llm-unified)은
  끈다(통합 시연의 확정 대본 01 "누구와 함께 가세요?"를 지킨다, test_wake_start).
"""

import importlib
import os
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from schemas import PendingQuestion, QuestionChoice, TripConditionInput
from travel import region_first

# 준비 질문 키 → (질문 종류, 조건 키, 묻는 말, 보기). 보기 값 unlimited·skip·none은 약속한 값(PendingQuestion.choices).
# 동행·무드 보기 값은 계약 1.5.1에서 확정했다(schemas.PrepQuestionKey 설명, 개발 C 엔진과 같은 값):
# companions = solo·friends·family, mood = relaxed·food·culture·view. skip은 원장에 넣지 않는다.
# 계약 1.5.3: 분위기 보기는 4개(relaxed·food·culture·view)다. 화면의 "즉흥"은 skip으로 보낸다(원장에 넣지 않는다).
PREP_QUESTIONS: Dict[str, Tuple[str, Optional[str], str, List[Tuple[str, str]]]] = {
    "destination": ("destination", None, "어디로 가세요?", [("none", "정해진 곳 없어요")]),
    "arrive_by": ("condition_value", "arrive_by", "몇 시까지 도착하면 될까요?", [("unlimited", "상관없어요")]),
    "return_by": ("condition_value", "return_by", "언제까지 집에 돌아오면 될까요?",
                  [("18:00", "오후 6시"), ("21:00", "밤 9시"), ("00:00", "자정"), ("unlimited", "내일 아무 때나")]),
    "companions": ("condition_value", "companions", "누구와 함께 가세요?",
                   [("solo", "혼자"), ("friends", "친구·연인과"), ("family", "가족과"), ("skip", "건너뛰기")]),
    "mood": ("condition_value", "mood", "오늘은 어떤 여행이 끌리세요?",
             [("relaxed", "휴식"), ("food", "맛집"), ("culture", "문화·전시"), ("view", "경치"), ("skip", "건너뛰기")]),
}

ORDER: Tuple[str, ...] = ("companions", "mood", "return_by")  # ★ 준비 질문 순서(시작·처음부터 다시·음성 답이 같이 쓴다)
REGION_KEY = "destination"         # 지역 먼저 묻기에서 ORDER 앞에 오는 질문(목적지 질문을 지역 보기로)
REGION_TEXT = "어느 지역으로 가세요?"
START_REGION = "ack.start_travel.region"    # 지역 먼저 묻기의 여행 시작 문장(= REGION_TEXT)
DEST_ASK_PREFIX = "dest.set.ask_"           # 지역으로 답한 뒤 다음 준비 질문을 잇는 문장("dest.set.ask_companions" 등)
AFTER_DESTINATION = "arrive_by"   # 목적지 질문에 장소로 답한 뒤의 질문(목적지 우선 흐름)
TIME_KEYS = ("arrive_by", "return_by")  # 둘 중 하나를 받았으면 보통 흐름은 귀가 시각을 다시 묻지 않는다
AGAIN = "again"                   # "처음부터 다시" 흐름의 표시(question_id 끝)

START_PLAIN = "ack.start_travel.plain"      # 질문을 실을 수 없을 때의 여행 시작 문장
DEST_ASK_ARRIVE = "dest.set.ask_arrive"     # "{name}, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"
DEST_WHICH = "dest.which"                   # "{name} 중 어디로 갈까요?"(name에 이름 여럿을 쉼표로)
NO_DEST = "prep.no_destination"             # "알겠어요. 목적지 없이 둘러볼게요."
PREP_SET = "prep.set"                       # "좋아요, 반영했어요."(다음 질문을 이을 때는 질문만 말한다)
PREP_SKIP = "prep.skip"                     # "알겠어요, 건너뛸게요."
# 다음 질문을 잇는 문장 = 앞 문장 + ".ask_<키>"(예: "prep.skip.ask_mood" = "알겠어요, 건너뛸게요. 오늘은 어떤 여행이 끌리세요?").
# 보기 답(prep.set) 뒤에는 질문만 말한다("prep.set.ask_mood" = "오늘은 어떤 여행이 끌리세요?", 확정 시연 대본 02·03).
# 앞 문장은 답의 종류(보기 답·건너뛰기·목적지 없음·조건 반영·시각 되읽기)로 정한다. 문장은 nlu/templates.py가 만든다.
ASK_PREFIX = ".ask_"
CHAIN_BASES = (PREP_SET, PREP_SKIP, NO_DEST, "cond.applied", "cond.applied.time", "cond.applied.time_all",
               "cond.applied.time.past", "cond.applied.time_all.past")
CHAIN_IDS = tuple(base + ASK_PREFIX + key for base in CHAIN_BASES for key in ORDER)
DEST_CHAIN_IDS = tuple(DEST_ASK_PREFIX + key for key in ORDER)
TEMPLATE_IDS = (START_PLAIN, START_REGION, DEST_ASK_ARRIVE, DEST_WHICH, NO_DEST, PREP_SET, PREP_SKIP, *CHAIN_IDS,
                *DEST_CHAIN_IDS)
WHICH_MAX = 3  # 되물을 때 읽어 주는 목적지 수


@dataclass(frozen=True)
class Flow:
    """걸린 준비 질문 하나가 가진 흐름 정보. 여행에 저장하지 않고 question_id에서 읽는다."""

    key: str
    again: bool  # "처음부터 다시": 이미 아는 답도 다시 묻는다


END = "end"  # next_key 결과: 더 물을 것이 없다(바로 추천)


REGION_QUESTION_ENV = "TRAVEL_REGION_QUESTION"  # on|off. 비우면 통합 프로필이 아닐 때만 켠다


def region_mode() -> bool:
    """지역 먼저 묻기가 켜졌나. 지금 지역 파일에 region_first 표시가 있어야 하고, 스위치(on|off)를 따른다.
    스위치가 비었으면 통합 프로필로 시작한 서버(app/scenario.unified_active)에서는 끈다."""
    if not region_first.enabled():
        return False
    flag = os.environ.get(REGION_QUESTION_ENV, "").strip().lower()
    if flag in ("on", "off"):
        return flag == "on"
    return not importlib.import_module("app.scenario").unified_active()


def order() -> Tuple[str, ...]:
    """이 지역 파일의 준비 질문 순서. 지역 먼저 묻기면 지역 질문이 맨 앞이다."""
    return ((REGION_KEY,) + ORDER) if region_mode() else ORDER


def question(trip_id: str, key: str, again: bool = False) -> PendingQuestion:
    """준비 질문 하나. 버튼(POST /ask)과 음성이 같은 모양을 쓴다."""
    kind, condition_key, _text, choices = PREP_QUESTIONS[key]
    if key == REGION_KEY and region_mode():  # 지역 보기: 값과 글이 모두 지역 이름(말 답 "경주"와 같은 값)
        choices = list(choices) + [(name, name) for name in region_first.region_names()]
    question_id = "prep:%s:%s" % (trip_id, key) + (":" + AGAIN if again else "")
    return PendingQuestion(question_id=question_id, kind=kind, condition_key=condition_key,
                           choices=[QuestionChoice(value=value, label=label) for value, label in choices])


def text(key: str) -> str:
    return REGION_TEXT if key == REGION_KEY and region_mode() else PREP_QUESTIONS[key][2]


def flow_of(asked: Optional[PendingQuestion]) -> Optional[Flow]:
    """걸린 질문이 준비 질문이면 그 흐름 정보. 오전·오후를 되묻는 시각 질문(time_question_id)도 흐름을 잇는다."""
    if asked is None or not asked.question_id.startswith("prep:"):
        return None
    parts = asked.question_id.split(":")
    key = asked.condition_key or (parts[2] if len(parts) > 2 else None)
    if key not in PREP_QUESTIONS:
        return None
    return Flow(key=key, again=AGAIN in parts[3:])


def time_question_id(ctx: Any, key: str, default: str) -> str:
    """오전·오후를 되묻는 시각 질문의 ID. 같은 키의 준비 질문에 답하다 되묻는 것이면 흐름 표시를 이어
    ("prep:<여행ID>:<키>[:again]:meridiem") 그 답 뒤에도 다음 준비 질문을 잇는다. 아니면 default."""
    flow = flow_of(ctx.pending_question)
    if flow is None or flow.key != key or ctx.trip is None:
        return default
    return question(ctx.trip.id, key, flow.again).question_id + ":meridiem"


def known_keys(conditions: Iterable[Any]) -> set:
    return {c.key for c in conditions}


def next_key(answered: str, known: set, again: bool) -> str:
    """answered에 답한 뒤 물을 다음 준비 질문 키, 없으면 END. 보통 흐름은 원장에 있는 키(known)를 건너뛴다.
    목적지 우선 흐름: destination → arrive_by → ORDER(귀가 시각 제외)."""
    if answered == "destination":
        return first_key(known, again) if region_mode() else AFTER_DESTINATION
    if answered == "arrive_by":
        rest = tuple(k for k in ORDER if k != "return_by")
    elif answered in ORDER:
        rest = ORDER[ORDER.index(answered) + 1:]
    else:
        return END
    for key in rest:
        if again or not _known(key, known):
            return key
    return END


def first_key(known: set, again: bool = False) -> str:
    """ORDER에서 처음 물을 키(보통 흐름은 아는 키를 건너뛴다), 없으면 END."""
    for key in ORDER:
        if again or not _known(key, known):
            return key
    return END


def _known(key: str, known: set) -> bool:
    if key == "return_by":  # 도착 시각을 받은 목적지 흐름이면 귀가 시각은 묻지 않는다
        return bool(known & set(TIME_KEYS))
    return key in known


def chain(plan: Any, trip_id: str, key: str, again: bool) -> Any:
    """plan의 문장 뒤에 다음 준비 질문을 잇는다. 질문을 실을 수 없으면(열린 변경안) 원래 문장만 말한다."""
    return replace(plan, template_id=plan.template_id + ASK_PREFIX + key, template_without_question=plan.template_id,
                   pending_question=question(trip_id, key, again))


def _pipeline() -> Any:
    return importlib.import_module("app.pipeline")  # pipeline이 이 파일을 부를 때 읽는다(순환 가져오기 없이)


def start_travel(trip_id: str, apply: Any) -> Any:
    """새 여행 시작 응답: 첫 질문(동행, 지역 먼저 묻기면 지역)을 건다. 새 여행의 원장은 비어 있어 건너뛸 것이 없다."""
    p = _pipeline()
    first = order()[0]
    return p.Plan(START_REGION if first == REGION_KEY else p.ACK_START_TRAVEL,
                  pending_question=question(trip_id, first), template_without_question=START_PLAIN, apply=apply)


def asked_destination(ctx: Any) -> bool:
    asked = ctx.pending_question
    return asked is not None and asked.kind == "destination" and asked.question_id.startswith("prep:")


def after_destination(plan: Any, ctx: Any, sets: Sequence[TripConditionInput]) -> Any:
    """목적지 질문에 답해 목적지를 저장한 응답이면 이어서 도착 시각을 묻는다. 함께 말한 조건이 있거나(되읽기 문장)
    그 밖의 응답이면 그대로 둔다."""
    p = _pipeline()
    if not asked_destination(ctx) or sets or plan.template_id != p.DEST_SET or ctx.trip is None:
        return plan
    flow = flow_of(ctx.pending_question)
    if region_mode():  # 지역 먼저 묻기: 도착 시각 대신 ORDER의 다음 질문(아는 답은 건너뛴다)
        key = next_key(REGION_KEY, known_keys(ctx.basis.ledger.conditions), flow.again)
        if key == END:
            return plan
        return replace(plan, template_id=DEST_ASK_PREFIX + key, template_without_question=plan.template_id,
                       pending_question=question(ctx.trip.id, key, flow.again))
    return replace(plan, template_id=DEST_ASK_ARRIVE, template_without_question=plan.template_id,
                   pending_question=question(ctx.trip.id, AFTER_DESTINATION, flow.again))


def which_destination(found: Sequence[dict]) -> Optional[Any]:
    """찾은 목적지가 여럿이면 어느 곳인지 되묻는 Plan(질문은 그대로 둔다). 하나 이하면 None."""
    names = list(dict.fromkeys(d.get("name") for d in found if d.get("name")))
    if len(names) < 2:
        return None
    p = _pipeline()
    return p.Plan(DEST_WHICH, values={"name": ", ".join(names[:WHICH_MAX])}, pending_question=p.KEEP,
                  outcome="clarified")


def no_destination(ctx: Any) -> Any:
    """목적지 질문에 "정해진 곳 없어요"(none): 원장은 그대로 두고 ORDER의 첫 질문으로 간다(아는 키는 건너뛴다)."""
    p = _pipeline()
    flow = flow_of(ctx.pending_question)
    again = flow is not None and flow.again
    key = first_key(known_keys(ctx.basis.ledger.conditions), again)
    if key == END:
        return p.recommend_after_prep(ctx)
    plan = p.Plan(NO_DEST)
    return plan if ctx.open_proposals else chain(plan, ctx.trip.id, key, again)


def step(ctx: Any, answered: set, known: set) -> Optional[str]:
    """이 턴이 걸린 준비 질문에 답했으면 다음에 할 일(다음 키 또는 END), 아니면 None.
    answered는 이번 말이 값을 준 키(바뀌지 않은 같은 값 포함), known은 반영 뒤 원장의 키.
    열린 변경안이 있으면 질문을 실을 수 없으므로 잇지 않는다(None: 원래 조건 변경 규칙대로)."""
    flow = flow_of(ctx.pending_question)
    if flow is None or flow.key not in answered or ctx.trip is None or ctx.open_proposals:
        return None
    return next_key(flow.key, known, flow.again)


def answer(intent: Any, ctx: Any, asked: PendingQuestion, value: str, conditions: Any) -> Any:
    """분위기·동행 질문의 답(말과 보기 버튼 같은 길). 값은 원장에 그대로 저장하고(PATCH 조건과 같은 키·값),
    건너뛰기(skip)는 원장에 넣지 않는다. 다음 질문 잇기와 마지막 답 뒤의 추천은 조건 변경 길(pipeline._conditions)이
    step으로 붙인다. 건너뛰기는 조건 변경이 없으므로 여기서 잇는다."""
    p = _pipeline()
    key = asked.condition_key
    if value not in {c.value for c in asked.choices} or ctx.trip is None:
        return p.Plan(p.CLARIFY_UNSUPPORTED, pending_question=p.KEEP, outcome="clarified")
    if value != "skip":
        return conditions(intent.model_copy(update={"type": p.IntentType.SET_CONDITION,
                                                    "slots": {"conditions": [{"key": key, "value": value}]}}), ctx)
    following = step(ctx, {key}, known_keys(ctx.basis.ledger.conditions))
    plan = p.Plan(PREP_SKIP)
    if following is None:
        return plan
    if following == END:
        return p.recommend_after_prep(ctx)
    flow = flow_of(asked)
    return chain(plan, ctx.trip.id, following, flow is not None and flow.again)
