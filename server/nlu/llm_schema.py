"""LLM 구조화 출력의 모양(JSON 스키마)과 서버 슬롯 사이의 변환(LLM PR 4, 설계서 2절).

SLOT_MODELS를 그대로 보내면 구조화 출력 한도(선택 칸 24·여러 형 칸 16, 숫자 범위 미지원)를 넘으므로, 이 파일이
SLOT_MODELS에서 LLM용 모양을 자동으로 만든다.

LLM 모양 규칙(③″, 5갈래)
- 맨 위: {"certainty": "clear"|"likely"|"unsure", "intent": <갈래 하나>}. intent는 5갈래의 anyOf다. 구조화 출력의
  문법 한도는 스키마의 "칸 수"로 걸린다(실제 API 측정: 통과 최대 58칸, 실패 최소 62칸). 의도마다 갈래를 두면 칸이
  의도 수만큼 늘어 넘치므로, 슬롯 모양이 비슷한 의도를 한 갈래로 묶는다. 갈래의 type은 그 갈래 의도 이름의 enum이다.
    none       슬롯 없음(approve·reject·hold·stop_suggestions·end_trip·depart·unknown)
    conditions 조건 계열(start_travel·recommend·set_condition·set_destination): place, conditions, area
    choose     정해진 값만 고르는 의도(revert·more_details·set_mode·ask_status): which, what, mode
    answer     answer: value
    write      글이 있는 나머지: 공용 칸 place·text·names·numbers + 의도마다 정해진 값 칸
  갈래는 칸 모양으로 자동으로 정한다(intent_group). 새 의도는 맞는 갈래에 type 값과 많아야 enum 칸 하나를 더한다.
- 공용 칸(LLM_NAMES): content·reason·duration·text → text, names·keep_attrs → names, ranks·amount·rank → numbers
  (정수 목록. amount·rank처럼 값 하나인 칸은 0개 또는 1개). 서버가 의도에 따라 원래 칸으로 되돌린다.
  write 갈래에는 공용 칸 밖의 자유 글 칸을 두지 않는다(자유 문자열 칸이 늘지 않게).
- 갈래에 있지만 그 의도의 칸이 아닌 곳에 값이 오면 거절하지 않고 버린다(버린 칸 이름 목록을 parse_llm_output의
  dropped에 넣고, nlu.llm은 수만 지표 dropped_fields로 센다). 그 의도에 없는 정해진 값 칸은 "unspecified"로 쓴다.
  갈래의 일부 의도만 쓰는 정해진 값 칸에는 쓰는 의도 이름을 설명으로 단다("set_margin에서만 쓴다. 다른 의도면 unspecified").
- 선택 칸·null이 없다: 모든 칸이 필수이고 "말하지 않음"은 빈 문자열(""), 빈 목록([]), "unspecified", false로 쓴다.
- 조건 value·replaces는 말한 표현 그대로의 문자열이다(시각도 "세 시 반" 그대로. 서버가 nlu.timeparse로 읽는다).
- 서버가 채우는 칸은 뺀다: proposal_id(승인 대상은 LLM이 만들지 않는다), margin_min, meridiem.
- 숫자 칸은 범위 제약 없이 둔다(ranks). 사용자가 말한 여유 분(amount)은 숫자만 쓴 문자열("" = 말하지 않음).
- 확신도 숫자는 없다(certainty 3단계, 서버 표가 숫자를 매긴다: nlu.llm_types).
- 조건 키는 정해진 목록(CONDITION_KEYS: 지시문의 12개 + destination + other)의 enum이다. 서버도 같은 목록으로 검사한다.
- type·certainty·정해진 값 칸은 소문자로 바꾼 뒤 비교한다("Clear", "End_Trip"도 받는다). 조건 키는 바꾸지 않는다
  ("ARRIVE_BY"·"Parking"은 목록 밖으로 거절).
- 시각이 아닌 조건에 value도 unlimited도 remove도 없으면 받지 않는다(빈 값으로 원장을 덮어쓰지 않게).
- 걸린 질문에 보기가 있으면 answer의 value는 보기 순번("1", "2")이다. 지시문에도 순번과 label만 보낸다(보기의 원래
  value는 ID·"15:00"·keep 같은 값이라 보내지 않는다). 서버가 순번을 원래 value로 되돌린다.

칸마다 변환 방식을 FIELD_KINDS 표에 적는다. SLOT_MODELS에 표에 없는 칸이 생기면 llm_schema()가 실패한다
(LLM 모양을 정하지 않은 칸이 조용히 빠지거나 들어가지 않게).

예산: llm_schema()의 칸 수(properties 안의 칸 수)는 SCHEMA_FIELD_BUDGET(45, 경계 58~62의 약 75%) 이하다(테스트).
슬롯 모델이나 FIELD_KINDS·LLM_NAMES를 바꾸는 PR은 병합 전에 scripts/llm_probe.py를 한 번 돌린다.

일반 JSON 방식(plain, 구조화 출력 끔. nlu.llm의 LLM_OUTPUT_MODE): 모양은 같고, API가 모양을 강제하지 않으므로
- extract_json_object가 응답 글에서 첫 JSON 객체만 읽는다(코드 울타리 ```json·앞뒤 설명 글은 건너뛴다). 그 뒤에
  "{"가 또 있으면(객체가 둘) 거절한다.
- parse_llm_output(lenient=True)는 빠진 슬롯 칸(null 포함)을 "말하지 않음" 값으로 채운다("", [], unspecified, false).
  certainty가 없거나 null이면 거절한다. 모르는 칸은 구조화 방식과 같이 거절한다(proposal_id, 슬롯 없는 의도의 슬롯 등).
  그 뒤의 검사(정해진 값 목록, 필수 칸, validate_slots)는 구조화 방식과 같다.
"""

import json
import typing
from typing import Any, Dict, List, Optional, Tuple

from nlu.timeparse import parse_time
from schemas import (
    SLOT_MODELS, TIME_CONDITION_KEYS, ConditionSlot, Intent, IntentType, PendingQuestion, validate_slots,
)

UNSPECIFIED = "unspecified"  # 선택 칸의 정해진 값 목록에서 "말하지 않음"
CERTAINTIES = ("clear", "likely", "unsure")
# LLM이 쓸 수 있는 조건 키(지시문 llm_prompt.SYSTEM_PROMPT의 설명과 같은 목록). 밖이면 llm_invalid_slots.
CONDITION_KEYS = ("return_by", "arrive_by", "max_distance", "parking", "place_type", "companions", "crowd",
                  "weather", "walking", "hours", "mood", "saved_places", "destination", "other")

# (모델 이름, 칸 이름) → 변환 방식
#   text     : 문자열("" = 말하지 않음)
#   condkey  : 조건 키(CONDITION_KEYS 중 하나)
#   enum     : 정해진 값 하나(선택 칸이면 "unspecified"가 더해진다). 값 목록은 모델의 Literal에서 읽는다
#   flag     : 참거짓(false = 말하지 않음)
#   texts    : 문자열 목록([] = 말하지 않음)
#   ints     : 정수 목록(범위는 서버가 검사)
#   digits   : 숫자만 쓴 문자열("" = 말하지 않음). 서버가 정수로 바꾼다
#   spoken   : 말한 표현 그대로의 문자열(조건 value·replaces)
#   conditions: ConditionSlot 목록
#   server   : LLM 모양에서 뺀다(서버가 채운다)
FIELD_KINDS: Dict[Tuple[str, str], str] = {
    ("ConditionSlot", "key"): "condkey",
    ("ConditionSlot", "value"): "spoken",
    ("ConditionSlot", "unlimited"): "flag",
    ("ConditionSlot", "remove"): "flag",
    ("ConditionSlot", "scope"): "enum",
    ("ConditionSlot", "replaces"): "spoken",
    ("ConditionSlot", "margin_min"): "server",
    ("ConditionSlot", "meridiem"): "server",
    ("ConditionsSlots", "conditions"): "conditions",
    ("StartTravelSlots", "place"): "text",
    ("StartTravelSlots", "conditions"): "conditions",
    ("SetDestinationSlots", "place"): "text",
    ("SetDestinationSlots", "area"): "enum",
    ("SetDestinationSlots", "conditions"): "conditions",
    ("SetMarginSlots", "margin"): "enum",
    ("SetMarginSlots", "amount"): "digits",
    ("SetMarginSlots", "key"): "enum",
    ("SelectCandidateSlots", "ranks"): "ints",
    ("SelectCandidateSlots", "names"): "texts",
    ("DecisionSlots", "proposal_id"): "server",
    ("RevertSlots", "which"): "enum",
    ("MoreDetailsSlots", "what"): "enum",
    ("RememberSlots", "content"): "text",
    ("RememberSlots", "scope"): "enum",
    ("ForgetSlots", "target"): "enum",
    ("ForgetSlots", "content"): "text",
    ("FindSimilarSlots", "place"): "text",
    ("FindSimilarSlots", "reason"): "text",
    ("FindSimilarSlots", "keep_attrs"): "texts",
    ("RequestRestSlots", "place"): "text",
    ("RequestRestSlots", "duration"): "text",
    ("SetModeSlots", "mode"): "enum",
    ("AskStatusSlots", "what"): "enum",
    ("AnswerSlots", "value"): "text",
    ("UiActionSlots", "action"): "enum",
    ("UiActionSlots", "text"): "text",
    ("EditPlanSlots", "op"): "enum",
    ("EditPlanSlots", "place"): "text",
    ("EditPlanSlots", "rank"): "digits",
    ("EditPlanSlots", "to_rank"): "server",  # 1.6 move 전용, 규칙만 채운다(RULE_ONLY)
}

# 규칙 전용 값(1.6): 슬롯 모델에는 있지만 LLM 모양의 enum에서 뺀다. LLM 출력에 오면 형식 밖으로 거절된다.
# 지시문·LLM 모양을 1.5.3과 같게 둔다(tests/test_contract_16.py의 스냅샷 테스트).
RULE_ONLY: Dict[Tuple[str, str], Tuple[str, ...]] = {
    ("EditPlanSlots", "op"): ("move", "fastest"),
}

# (모델 이름, 칸 이름) → LLM 칸 이름(③″의 공용 칸). 표에 없으면 모델 칸 이름 그대로.
LLM_NAMES: Dict[Tuple[str, str], str] = {
    ("RememberSlots", "content"): "text",
    ("ForgetSlots", "content"): "text",
    ("FindSimilarSlots", "reason"): "text",
    ("RequestRestSlots", "duration"): "text",
    ("FindSimilarSlots", "keep_attrs"): "names",
    ("SelectCandidateSlots", "ranks"): "numbers",
    ("SetMarginSlots", "amount"): "numbers",
    ("EditPlanSlots", "rank"): "numbers",
}
# 공용 칸 → LLM 쪽 변환 방식. 모델 칸의 변환 방식은 SHARED_FROM의 것만 받는다(digits는 numbers의 값 하나).
SHARED_KINDS = {"place": "text", "text": "text", "names": "texts", "numbers": "ints"}
SHARED_FROM = {"place": ("text",), "text": ("text",), "names": ("texts",), "numbers": ("ints", "digits")}
GROUPS = ("none", "conditions", "choose", "answer", "write")
SCHEMA_FIELD_BUDGET = 45  # llm_schema()의 칸 수 상한(실측 경계 58~62의 약 75%)

# 칸 설명(LLM이 읽는다). 짧게, 값을 계산하지 말고 말한 대로 옮기라는 것만.
_DESCRIPTIONS = {
    "key": "조건 키. 목록 밖의 조건은 other",
    "value": "말한 표현 그대로. 시각은 \"세 시 반\", \"오후 세 시\"처럼 말한 대로 쓰고 15:00처럼 계산하지 않는다. 없으면 \"\"",
    "replaces": "정정에서 버린 말(\"전시 말고 공원\"의 \"전시\"). 없으면 \"\"",
    "amount": "사용자가 말한 여유 분을 아라비아 숫자로(\"20\"). 말하지 않았으면 \"\"",
    "ranks": "사용자가 말한 후보 번호(1부터). 이름으로 골랐으면 []",
    "names": "사용자가 말한 장소 이름(번호로 골랐으면 [])",
    "rank": "사용자가 말한 번호를 아라비아 숫자로(\"2\"). 말하지 않았으면 \"\"",
    "text": "search_places의 검색어(말한 그대로). 없으면 \"\"",
    "value@answer": "보기가 있는 질문이면 고른 보기의 순번(choices의 value, \"1\"·\"2\") 하나. 보기가 없으면 말한 답",
}
# 갈래의 일부 의도만 쓰는 정해진 값 칸의 설명 앞머리(_group_fields가 "X에서만 쓴다. 다른 의도면 unspecified"를 붙인다).
# margin의 none은 "말하지 않음"으로 읽혀 다른 의도에도 채워졌다(2026-12-15 평가: 버린 칸 margin 14개).
_ENUM_NOTES = {
    "margin": "less 줄임, more 늘림, none 여유 없이(말하지 않음이 아니다). ",
}
# 공용 칸 설명(갈래 write·conditions에서 의도마다 무엇을 쓰는지)
_SHARED_DESCRIPTIONS = {
    "place": "말한 장소 이름. 없으면 \"\"",
    "text": ("remember·forget: 기억하거나 잊을 내용, find_similar: 비슷한 곳을 찾는 이유, request_rest: 쉬는 시간, "
             "ui_action: search_places의 검색어. 없으면 \"\""),
    "names": "select_candidate: 말한 장소 이름들, find_similar: 그대로 두고 싶은 특징들. 없으면 []",
    "numbers": ("select_candidate: 말한 후보 번호들(1부터), set_margin: 말한 여유 분 하나, edit_plan: 말한 번호 하나. "
                "아라비아 숫자. 없으면 []"),
}


class SchemaError(Exception):
    """FIELD_KINDS에 없는 칸이나 모르는 모양: LLM 모양을 정하지 않았다."""


class LlmShapeError(ValueError):
    """LLM 출력이 LLM 모양이 아니다(형식 오류)."""


class LlmSlotError(ValueError):
    """LLM 슬롯을 서버 슬롯으로 바꿀 수 없다. reason은 llm_invalid_slots 또는 llm_missing_required."""

    def __init__(self, reason: str, field: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.field = field  # 모델의 칸 이름만(값·발화는 담지 않는다)


def _strip_optional(annotation: Any) -> Tuple[Any, bool]:
    args = typing.get_args(annotation)
    if typing.get_origin(annotation) is typing.Union and type(None) in args:
        rest = [a for a in args if a is not type(None)]
        if len(rest) == 1:
            return rest[0], True
    return annotation, False


def _literal_values(annotation: Any) -> List[str]:
    inner, _ = _strip_optional(annotation)
    if typing.get_origin(inner) is not typing.Literal:
        raise SchemaError("enum 칸이 Literal이 아니다: %r" % (annotation,))
    values = list(typing.get_args(inner))
    if not all(isinstance(v, str) and v == v.lower() for v in values):
        raise SchemaError("enum 값은 소문자 영문 문자열이어야 한다: %r" % (values,))
    return values


def _enum_values(model: type, name: str) -> List[str]:
    """LLM이 쓸 수 있는 정해진 값(규칙 전용 값은 뺀다)."""
    hidden = RULE_ONLY.get((model.__name__, name), ())
    return [v for v in _literal_values(model.model_fields[name].annotation) if v not in hidden]


def _kind(model: type, name: str) -> str:
    kind = FIELD_KINDS.get((model.__name__, name))
    if kind is None:
        raise SchemaError("LLM 모양을 정하지 않은 칸: %s.%s (nlu/llm_schema.FIELD_KINDS에 더한다)"
                          % (model.__name__, name))
    return kind


def _field_schema(model: type, name: str, kind: str, intent: IntentType) -> Dict[str, Any]:
    field = model.model_fields[name]
    optional = not field.is_required()
    description = _DESCRIPTIONS.get("%s@%s" % (name, intent.value)) or _DESCRIPTIONS.get(name)
    if kind in ("text", "spoken", "digits"):
        schema: Dict[str, Any] = {"type": "string"}
    elif kind == "condkey":
        schema = {"type": "string", "enum": list(CONDITION_KEYS)}
    elif kind == "enum":
        values = _enum_values(model, name)
        schema = {"type": "string", "enum": values + ([UNSPECIFIED] if optional else [])}
    elif kind == "flag":
        schema = {"type": "boolean"}
    elif kind == "texts":
        schema = {"type": "array", "items": {"type": "string"}}
    elif kind == "ints":
        schema = {"type": "array", "items": {"type": "integer"}}
    elif kind == "conditions":
        schema = {"type": "array", "items": _object_schema(ConditionSlot, intent)}
    else:
        raise SchemaError("모르는 변환 방식: %s" % kind)
    if description:
        schema["description"] = description
    return schema


def _object_schema(model: type, intent: IntentType) -> Dict[str, Any]:
    properties: Dict[str, Any] = {}
    for name in model.model_fields:
        kind = _kind(model, name)
        if kind == "server":
            continue
        properties[name] = _field_schema(model, name, kind, intent)
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _root(branches: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "certainty": {"type": "string", "enum": list(CERTAINTIES),
                          "description": "분류가 얼마나 분명한가. 모르겠으면 unsure"},
            "intent": {"anyOf": branches},
        },
        "required": ["certainty", "intent"],
        "additionalProperties": False,
    }


def llm_name(model: type, name: str) -> str:
    return LLM_NAMES.get((model.__name__, name), name)


def _llm_fields(model: type) -> List[Tuple[str, str, str]]:
    """(모델 칸 이름, 변환 방식, LLM 칸 이름). 서버가 채우는 칸은 뺀다."""
    out = []
    for name in model.model_fields:
        kind = _kind(model, name)
        if kind != "server":
            out.append((name, kind, llm_name(model, name)))
    return out


def intent_group(intent: IntentType) -> str:
    """의도가 들어갈 갈래(GROUPS). 칸 모양으로 정한다."""
    fields = _llm_fields(SLOT_MODELS[intent])
    if not fields:
        return "none"
    if any(kind == "conditions" for _, kind, _ in fields):
        return "conditions"
    if intent == IntentType.ANSWER:
        return "answer"
    if all(kind == "enum" for _, kind, _ in fields):
        return "choose"
    return "write"


def group_intents(group: str) -> List[IntentType]:
    return [intent for intent in SLOT_MODELS if intent_group(intent) == group]


def _group_fields(group: str) -> Dict[str, Dict[str, Any]]:
    """갈래의 LLM 칸 → 스키마. 같은 이름의 정해진 값 칸은 값을 합치고, 갈래의 모든 의도가 쓰는 칸이 아니거나
    선택 칸이면 "unspecified"를 더한다. write 갈래는 공용 칸이 앞에 온다."""
    intents = group_intents(group)
    fields: Dict[str, Dict[str, Any]] = {}
    owners: Dict[str, List[Tuple[IntentType, type, str, str]]] = {}
    if group == "write":
        for shared in SHARED_KINDS:
            fields[shared] = {}
    for intent in intents:
        model = SLOT_MODELS[intent]
        used: Dict[str, str] = {}
        for name, kind, llm in _llm_fields(model):
            if llm in used:  # 한 의도의 두 칸이 같은 LLM 칸으로 가면 되돌릴 때 어느 칸인지 알 수 없다
                raise SchemaError("한 의도의 두 칸이 같은 LLM 칸 %s을 쓴다: %s.%s와 %s.%s (LLM_NAMES를 고친다)"
                                  % (llm, model.__name__, used[llm], model.__name__, name))
            used[llm] = name
            if llm in SHARED_KINDS:
                if kind not in SHARED_FROM[llm]:
                    raise SchemaError("공용 칸 %s에 맞지 않는 칸: %s.%s" % (llm, model.__name__, name))
            elif group == "write" and kind != "enum":
                raise SchemaError("글이 있는 갈래의 자유 칸은 공용 칸(LLM_NAMES)으로 옮긴다: %s.%s"
                                  % (model.__name__, name))
            owners.setdefault(llm, []).append((intent, model, name, kind))
            fields.setdefault(llm, {})
    out: Dict[str, Dict[str, Any]] = {}
    for llm in fields:
        if llm not in owners:
            continue
        intent, model, name, kind = owners[llm][0]
        if llm in SHARED_KINDS:
            schema: Dict[str, Any] = {"type": "string"} if SHARED_KINDS[llm] == "text" else \
                {"type": "array", "items": {"type": "string" if llm == "names" else "integer"}}
            if group == "write" or llm != "place":
                schema["description"] = _SHARED_DESCRIPTIONS[llm]
        elif kind == "enum":
            values: List[str] = []
            optional = len(owners[llm]) < len(intents)
            for _, owner_model, owner_name, _ in owners[llm]:
                values += [v for v in _enum_values(owner_model, owner_name) if v not in values]
                optional = optional or not owner_model.model_fields[owner_name].is_required()
            schema = {"type": "string", "enum": values + ([UNSPECIFIED] if optional else [])}
            users = [owner[0].value for owner in owners[llm]]
            if len(users) < len(intents):  # 갈래의 일부 의도만 쓰는 칸: 다른 의도면 unspecified(값을 넣으면 버린다)
                schema["description"] = _ENUM_NOTES.get(llm, "") + "%s에서만 쓴다. 다른 의도면 unspecified" % "·".join(users)
        else:
            schema = _field_schema(model, name, kind, intent)
        out[llm] = schema
    return out


def llm_schema() -> Dict[str, Any]:
    """LLM 구조화 출력용 JSON 스키마(output_config.format의 schema, ③″ 5갈래). SLOT_MODELS가 바뀌면 따라 바뀐다."""
    branches = []
    for group in GROUPS:
        intents = group_intents(group)
        if not intents:
            continue
        names = [intent.value for intent in intents]
        type_node: Dict[str, Any] = {"type": "string", "const": names[0]} if len(names) == 1 else \
            {"type": "string", "enum": names}
        props = _group_fields(group)
        branches.append({
            "type": "object",
            "properties": {"type": type_node, "slots": {"type": "object", "properties": props,
                                                         "required": list(props), "additionalProperties": False}},
            "required": ["type", "slots"],
            "additionalProperties": False,
        })
    return _root(branches)


def per_intent_schema() -> Dict[str, Any]:
    """의도마다 갈래 하나(24갈래, 공용 칸 없음)인 옛 모양. 서버는 쓰지 않는다: scripts/llm_probe의 비교 측정용."""
    branches = []
    for intent, model in SLOT_MODELS.items():
        branches.append({
            "type": "object",
            "properties": {"type": {"type": "string", "const": intent.value}, "slots": _object_schema(model, intent)},
            "required": ["type", "slots"],
            "additionalProperties": False,
        })
    return _root(branches)


# --- LLM 출력 → 서버 슬롯 ---------------------------------------------------------------------


def _empty(kind: str, value: Any) -> bool:
    return value in ("", UNSPECIFIED, None, False) or (isinstance(value, list) and not value)


def _check_type(kind: str, value: Any) -> bool:
    if kind in ("text", "spoken", "digits", "enum", "condkey"):
        return isinstance(value, str)
    if kind == "flag":
        return isinstance(value, bool)
    if kind == "texts":
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    if kind == "ints":
        return isinstance(value, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    if kind == "conditions":
        return isinstance(value, list) and all(isinstance(v, dict) for v in value)
    return False


def _condition_from_llm(item: Dict[str, Any]) -> Dict[str, Any]:
    out = _object_from_llm(ConditionSlot, item)
    if "key" not in out:
        raise LlmSlotError("llm_missing_required", "key")
    if (out["key"] not in TIME_CONDITION_KEYS and "value" not in out
            and not out.get("unlimited") and not out.get("remove")):
        raise LlmSlotError("llm_missing_required", "value")  # 값 없는 조건으로 원장을 덮어쓰지 않는다
    if out["key"] in TIME_CONDITION_KEYS and "value" in out and not out.get("remove") and not out.get("unlimited"):
        found = parse_time(out["value"])  # 말한 표현 → value "H:MM" + meridiem. 계산된 "15:00"은 받지 않는다
        if found is None:
            raise LlmSlotError("llm_invalid_slots", "value")
        out["value"], out["meridiem"] = found.value, found.meridiem
    return out


def _object_from_llm(model: type, slots: Any) -> Dict[str, Any]:
    if not isinstance(slots, dict):
        raise LlmShapeError("slots")
    out: Dict[str, Any] = {}
    expected = {name for name in model.model_fields if _kind(model, name) != "server"}
    if set(slots) != expected:
        raise LlmShapeError("slots")
    for name in model.model_fields:
        kind = _kind(model, name)
        if kind == "server":
            continue
        value = slots[name]
        if not _check_type(kind, value):
            raise LlmShapeError("slots")
        if isinstance(value, str):
            value = value.strip()
            if kind == "enum":  # 조건 키(condkey)는 바꾸지 않는다: 목록과 글자 그대로 같아야 한다
                value = value.lower()
        if _empty(kind, value):
            if model.model_fields[name].is_required():
                raise LlmSlotError("llm_missing_required", name)
            continue
        if kind == "digits":
            if not value.isascii() or not value.isdigit():
                raise LlmSlotError("llm_invalid_slots", name)
            value = int(value)
        elif kind == "enum" and value not in _enum_values(model, name):
            raise LlmSlotError("llm_invalid_slots", name)
        elif kind == "condkey" and value not in CONDITION_KEYS:
            raise LlmSlotError("llm_invalid_slots", name)
        elif kind == "conditions":
            value = [_condition_from_llm(item) for item in value]
        out[name] = value
    return out


_DECODER = json.JSONDecoder()


def extract_json_object(text: Any) -> Any:
    """일반 JSON 방식의 응답 글 → 첫 JSON 객체(첫 "{"부터 읽은 값 하나). 앞뒤 글·코드 울타리는 버린다.
    글이 아니거나 "{"가 없거나 그 자리에서 JSON을 읽을 수 없거나, 객체 뒤에 "{"가 또 있으면(객체가 둘: 어느 것이
    답인지 모른다) ValueError(llm_invalid_json으로 센다)."""
    if not isinstance(text, str):
        raise ValueError("no text")
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object")
    value, end = _DECODER.raw_decode(text, start)
    if "{" in text[end:]:
        raise ValueError("more than one JSON object")
    return value


def _default(node: Dict[str, Any]) -> Any:
    """스키마 칸의 "말하지 않음" 값."""
    if "enum" in node or "const" in node:
        return UNSPECIFIED
    return {"array": [], "boolean": False}.get(node.get("type"), "")


def _fill(values: Any, props: Dict[str, Any]) -> Any:
    """빠졌거나 null인 칸을 "말하지 않음" 값으로 채운 사본(조건 목록 안의 조건도). 모르는 칸은 그대로 둔다
    (뒤의 칸 검사가 거절한다). dict가 아니면 그대로 돌려준다."""
    if not isinstance(values, dict):
        return values
    out = dict(values)
    for name, node in props.items():
        if out.get(name) is None:
            out[name] = _default(node)
        elif node.get("type") == "array" and "properties" in node.get("items", {}) and isinstance(out[name], list):
            out[name] = [_fill(item, node["items"]["properties"]) for item in out[name]]
    return out


def _lenient_root(data: Any) -> Any:
    """일반 JSON 방식의 맨 위 모양을 구조화 방식과 같게 맞춘다: slots가 없으면 {}. certainty는 채우지 않는다
    (없거나 null이면 뒤에서 형식 오류). 모르는 칸이 있으면 그대로 두어 거절되게 한다."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    body = out.get("intent")
    if isinstance(body, dict) and body.get("slots") is None:
        out["intent"] = dict(body, slots={})
    return out


def parse_llm_output(data: Any, pending: Optional[PendingQuestion] = None,
                     dropped: Optional[List[str]] = None, lenient: bool = False) -> Tuple[IntentType, Dict[str, Any], str]:
    """LLM 출력(JSON을 읽은 값) → (의도, 서버 슬롯, certainty).

    - slots는 그 의도 갈래의 LLM 칸을 모두 가져야 한다. 공용 칸은 의도에 따라 원래 칸으로 되돌린다.
    - 갈래에 있지만 그 의도의 칸이 아닌 곳에 값이 있으면 버리고 그 LLM 칸 이름을 dropped에 더한다(거절하지 않음).

    - 모양이 다르면 LlmShapeError(형식 오류: llm_invalid_json으로 센다).
    - 슬롯을 바꿀 수 없으면 LlmSlotError(llm_invalid_slots·llm_missing_required).
    - 빈 값("말하지 않음")은 지우고, 시각 조건은 parse_time으로 value("H:MM")·meridiem을 채운 뒤 validate_slots로 검사한다.
    - answer는 걸린 질문에 보기가 있으면 보기 순번("1"부터)이어야 하고, 서버가 그 보기의 원래 value로 바꾼다(범위 밖·
      순번이 아니면 llm_invalid_slots). 보기 없는 질문(other 등)의 자유 답과 질문이 없을 때의 답은 그대로 두고
      파이프라인이 판단한다(지나간 질문·처리 불가).
    - type·certainty·정해진 값 칸은 소문자로 바꾼 뒤 비교한다.
    - lenient(일반 JSON 방식): 빠진 슬롯 칸·null을 "말하지 않음" 값으로 채운 뒤 같은 검사를 한다(모르는 칸,
      빠지거나 null인 certainty는 거절)."""
    if lenient:
        data = _lenient_root(data)
    if not isinstance(data, dict) or set(data) != {"certainty", "intent"}:
        raise LlmShapeError("root")
    certainty, body = _lower(data["certainty"]), data["intent"]
    if certainty not in CERTAINTIES or not isinstance(body, dict) or set(body) != {"type", "slots"}:
        raise LlmShapeError("root")
    try:
        intent = IntentType(_lower(body["type"]))
    except (ValueError, TypeError):
        raise LlmShapeError("type")
    slots = _intent_from_llm(intent, body["slots"], dropped, lenient)
    if intent == IntentType.ANSWER and pending is not None and pending.choices:
        slots["value"] = _choice_value(slots.get("value"), pending)
    try:
        validate_slots(Intent(type=intent, slots=slots, confidence=0.0, source="llm"))
    except ValueError as error:
        names = [str(e["loc"][0]) for e in getattr(error, "errors", lambda: [])() if e.get("loc")]
        field = names[0] if names and names[0] in SLOT_MODELS[intent].model_fields else "extra"
        raise LlmSlotError("llm_invalid_slots", field)
    return intent, slots, certainty


def _intent_from_llm(intent: IntentType, slots: Any, dropped: Optional[List[str]],
                     lenient: bool = False) -> Dict[str, Any]:
    """갈래 모양의 slots → 그 의도의 서버 슬롯. 공용 칸을 원래 칸으로 되돌리고, 남의 칸 값은 버린다."""
    if not isinstance(slots, dict):
        raise LlmShapeError("slots")
    group = _group_fields(intent_group(intent))
    if lenient:
        slots = _fill(slots, group)
    if set(slots) != set(group):
        raise LlmShapeError("slots")
    model = SLOT_MODELS[intent]
    own = {llm: (name, kind) for name, kind, llm in _llm_fields(model)}
    for llm, node in group.items():
        if llm in own:
            continue
        value = slots[llm]
        if not _check_type(_schema_kind(node), value):
            raise LlmShapeError("slots")
        if isinstance(value, str):
            value = value.strip().lower()
        if not _empty("", value) and dropped is not None:
            dropped.append(llm)
    renamed = {}
    for llm, (name, kind) in own.items():
        value = slots[llm]
        if kind == "digits" and llm == "numbers":  # 값 하나인 칸: 정수 목록 0개 또는 1개
            if not _check_type("ints", value):
                raise LlmShapeError("slots")
            if len(value) > 1:
                raise LlmSlotError("llm_invalid_slots", name)
            value = str(value[0]) if value else ""
        renamed[name] = value
    return _object_from_llm(model, renamed)


def _schema_kind(node: Dict[str, Any]) -> str:
    if node.get("type") == "array":
        return {"integer": "ints", "string": "texts"}.get(node["items"].get("type"), "conditions")
    return "flag" if node.get("type") == "boolean" else "text"


def _lower(value: Any) -> Any:
    return value.strip().lower() if isinstance(value, str) else value


def _choice_value(ordinal: Any, pending: PendingQuestion) -> str:
    """보기 순번("1"부터) → 그 보기의 원래 value. 순번이 아니거나 범위 밖이면 llm_invalid_slots."""
    if not isinstance(ordinal, str) or not ordinal.isascii() or not ordinal.isdigit():
        raise LlmSlotError("llm_invalid_slots", "value")
    index = int(ordinal)
    if not 1 <= index <= len(pending.choices):
        raise LlmSlotError("llm_invalid_slots", "value")
    return pending.choices[index - 1].value


def choice_ordinal(value: str, pending: Optional[PendingQuestion]) -> str:
    """보기 value → 순번 문자열(왕복 확인·가짜 클라이언트용). 보기가 없거나 보기에 없으면 value 그대로."""
    if pending is not None:
        for index, choice in enumerate(pending.choices, 1):
            if choice.value == value:
                return str(index)
    return value


# --- 서버 슬롯 → LLM 모양(왕복 확인·평가용) ------------------------------------------------------


_NATIVE = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯", 6: "여섯", 7: "일곱", 8: "여덟", 9: "아홉", 10: "열",
           11: "열한", 12: "열두"}


def spoken_time(value: str, meridiem: str) -> str:
    """슬롯 시각("3:30" + pm)을 말투로("오후 세 시 반"). parse_time이 같은 값으로 되읽는다(왕복 확인용)."""
    hour, minute = (int(p) for p in value.split(":"))
    if hour == 0 or hour >= 13:
        head = "%d시" % hour
    else:
        head = {"am": "오전 ", "pm": "오후 ", "none": ""}[meridiem] + _NATIVE[hour] + " 시"
    if minute == 30:
        return head + " 반"
    return head + (" %d분" % minute if minute else "")


def _object_to_llm(model: type, slots: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name, field in model.model_fields.items():
        kind = _kind(model, name)
        if kind == "server":
            continue
        value = slots.get(name)
        if kind == "conditions":
            items = []
            for item in value or []:
                item = dict(item)
                if item.get("key") in TIME_CONDITION_KEYS and item.get("meridiem") and item.get("value"):
                    item["value"] = spoken_time(item["value"], item["meridiem"])
                items.append(_object_to_llm(ConditionSlot, item))
            out[name] = items
        elif kind == "flag":
            out[name] = bool(value)
        elif kind in ("texts", "ints"):
            out[name] = list(value or [])
        elif kind == "enum":
            out[name] = value if value is not None else UNSPECIFIED
        elif kind == "digits":
            out[name] = "" if value is None else str(value)
        else:
            out[name] = "" if value is None else str(value)
    return out


def to_llm_output(intent: IntentType, slots: Dict[str, Any], certainty: str = "clear",
                  pending: Optional[PendingQuestion] = None) -> Dict[str, Any]:
    """서버 슬롯 → LLM 출력 모양(서버가 채우는 칸은 빠진다). 골든셋 왕복 확인과 가짜 클라이언트가 쓴다.
    answer는 걸린 질문에 보기가 있으면 value를 보기 순번으로 바꾼다."""
    model = SLOT_MODELS[intent]
    own = _object_to_llm(model, slots)
    out: Dict[str, Any] = {}
    for llm, node in _group_fields(intent_group(intent)).items():
        out[llm] = UNSPECIFIED if "enum" in node else [] if node.get("type") == "array" else \
            False if node.get("type") == "boolean" else ""
    for name, kind, llm in _llm_fields(model):
        value = own[name]
        if kind == "digits" and llm == "numbers":
            value = [int(value)] if value != "" else []
        out[llm] = value
    if intent == IntentType.ANSWER and pending is not None and pending.choices and out.get("value"):
        out["value"] = choice_ordinal(out["value"], pending)
    return {"certainty": certainty, "intent": {"type": intent.value, "slots": out}}
