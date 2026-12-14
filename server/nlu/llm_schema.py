"""LLM 구조화 출력의 모양(JSON 스키마)과 서버 슬롯 사이의 변환(LLM PR 4, 설계서 2절).

SLOT_MODELS를 그대로 보내면 구조화 출력 한도(선택 칸 24·여러 형 칸 16, 숫자 범위 미지원)를 넘으므로, 이 파일이
SLOT_MODELS에서 LLM용 모양을 자동으로 만든다.

LLM 모양 규칙
- 맨 위: {"certainty": "clear"|"likely"|"unsure", "intent": <의도 갈래 하나>}. intent는 21개 갈래의 anyOf이고,
  갈래마다 type 값 하나(const)와 그 의도의 슬롯(slots)만 있다. 남는 칸은 문법상 불가능하다(additionalProperties false).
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
"""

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
}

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
        values = _literal_values(field.annotation)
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


def llm_schema() -> Dict[str, Any]:
    """LLM 구조화 출력용 JSON 스키마(output_config.format의 schema). SLOT_MODELS가 바뀌면 따라 바뀐다."""
    branches = []
    for intent, model in SLOT_MODELS.items():
        branches.append({
            "type": "object",
            "properties": {"type": {"type": "string", "const": intent.value}, "slots": _object_schema(model, intent)},
            "required": ["type", "slots"],
            "additionalProperties": False,
        })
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
        elif kind == "enum" and value not in _literal_values(model.model_fields[name].annotation):
            raise LlmSlotError("llm_invalid_slots", name)
        elif kind == "condkey" and value not in CONDITION_KEYS:
            raise LlmSlotError("llm_invalid_slots", name)
        elif kind == "conditions":
            value = [_condition_from_llm(item) for item in value]
        out[name] = value
    return out


def parse_llm_output(data: Any, pending: Optional[PendingQuestion] = None) -> Tuple[IntentType, Dict[str, Any], str]:
    """LLM 출력(JSON을 읽은 값) → (의도, 서버 슬롯, certainty).

    - 모양이 다르면 LlmShapeError(형식 오류: llm_invalid_json으로 센다).
    - 슬롯을 바꿀 수 없으면 LlmSlotError(llm_invalid_slots·llm_missing_required).
    - 빈 값("말하지 않음")은 지우고, 시각 조건은 parse_time으로 value("H:MM")·meridiem을 채운 뒤 validate_slots로 검사한다.
    - answer는 걸린 질문에 보기가 있으면 보기 순번("1"부터)이어야 하고, 서버가 그 보기의 원래 value로 바꾼다(범위 밖·
      순번이 아니면 llm_invalid_slots). 보기 없는 질문(other 등)의 자유 답과 질문이 없을 때의 답은 그대로 두고
      파이프라인이 판단한다(지나간 질문·처리 불가).
    - type·certainty·정해진 값 칸은 소문자로 바꾼 뒤 비교한다."""
    if not isinstance(data, dict) or set(data) != {"certainty", "intent"}:
        raise LlmShapeError("root")
    certainty, body = _lower(data["certainty"]), data["intent"]
    if certainty not in CERTAINTIES or not isinstance(body, dict) or set(body) != {"type", "slots"}:
        raise LlmShapeError("root")
    try:
        intent = IntentType(_lower(body["type"]))
    except (ValueError, TypeError):
        raise LlmShapeError("type")
    slots = _object_from_llm(SLOT_MODELS[intent], body["slots"])
    if intent == IntentType.ANSWER and pending is not None and pending.choices:
        slots["value"] = _choice_value(slots.get("value"), pending)
    try:
        validate_slots(Intent(type=intent, slots=slots, confidence=0.0, source="llm"))
    except ValueError as error:
        names = [str(e["loc"][0]) for e in getattr(error, "errors", lambda: [])() if e.get("loc")]
        field = names[0] if names and names[0] in SLOT_MODELS[intent].model_fields else "extra"
        raise LlmSlotError("llm_invalid_slots", field)
    return intent, slots, certainty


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
    out = _object_to_llm(SLOT_MODELS[intent], slots)
    if intent == IntentType.ANSWER and pending is not None and pending.choices and out.get("value"):
        out["value"] = choice_ordinal(out["value"], pending)
    return {"certainty": certainty, "intent": {"type": intent.value, "slots": out}}
