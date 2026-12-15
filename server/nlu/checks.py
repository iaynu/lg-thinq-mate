"""LLM이 낸 의도·슬롯을 발화와 맞춰 보는 검사. 공급자와 무관하다(nlu.llm의 두 갈래가 같은 함수를 쓴다).

LLM 출력은 믿지 않는 입력이다. 모양을 서버 슬롯(schemas.SLOT_MODELS)으로 바꾼 뒤 이 순서로 부른다.
1. fit_slots: 근거 없는 범위를 버리고, 장소 이름·여유 대상을 발화에서 규칙으로 읽은 것으로 맞춘다.
2. check_slots: 발화에 없는 값, 담지 못한 시각, 판정할 수 없는 조건이 있으면 Rejected.
Rejected면 부르는 쪽이 되묻는다(일부만 빼고 진행하지 않는다). 이유 코드에는 발화나 값을 넣지 않는다.
의도·슬롯별로 어떤 검사가 있고 없는지는 docs/doosh2311/nlu-llm.md의 표에 있다.
"""

import re
from typing import Any, Dict, List, Optional, Set, Union

from nlu import grounding
from nlu.normalize import normalize
from nlu.times import SpokenTime, corrected_keys, keys_near, keys_of_times, says_arrival, says_return, sino_number, time_key
from schemas import TIME_CONDITION_KEYS, IntentType, UnderstandContext

WITH_CONDITIONS = (IntentType.RECOMMEND, IntentType.SET_CONDITION, IntentType.SET_DESTINATION, IntentType.START_TRAVEL)


class Rejected(Exception):
    """LLM 출력을 버리는 이유 코드. 발화나 값은 넣지 않는다."""


# --- 발화에 있는 값인지 확인 ----------------------------------------------------------


_NATIVE = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "열한": 11, "열두": 12}
_COUNTED = re.compile(r"(?:(?<![가-힣])|(?<=오전)|(?<=오후)|(?<=새벽)|(?<=아침)|(?<=점심)|(?<=저녁)|(?<=[낮밤]))"
                      r"(열\s?한|열\s?두|다섯|여섯|일곱|여덟|아홉|열|한|두|세|네)\s*(?=시|명)")
_SINO = re.compile(r"(?<![가-힣])((?:[일이삼사오육칠팔구십]\s*){1,4})(?=분|킬로|명|시간)")


def _digits(text: str) -> str:
    """한글 숫자를 아라비아 숫자로 바꾸고 정규화한다("밤 열 시" → "밤10시", "삼십 분" → "30분")."""
    text = _COUNTED.sub(lambda m: str(_NATIVE[re.sub(r"\s", "", m.group(1))]), text)
    text = _SINO.sub(lambda m: str(sino_number(m.group(1)) or m.group(1)), text)
    return normalize(text)


def quoted(value: str, text: str) -> bool:
    """value가 발화에 그대로 있는가. 숫자 표기만 다른 것은 같은 값이고, 숫자의 일부("30분"의 "0분")는 아니다."""
    norm, number = normalize(value), _digits(value)
    if not norm:
        return False
    if norm == number and not norm[0].isdigit() and not norm[-1].isdigit() and norm in normalize(text):
        return True
    return bool(re.search(r"(?<!\d)" * number[0].isdigit() + re.escape(number) + r"(?!\d)" * number[-1].isdigit(), _digits(text)))


_MINUTES = re.compile(r"(?<!\d)(\d{1,3}|(?:[일이삼사오육칠팔구십]\s*){1,4})\s*분")
_HOUR_SPANS = {"한": 60, "두": 120, "세": 180, "1": 60, "2": 120, "3": 180}
_SPAN = re.compile(r"(?<![가-힣\d])(한|두|세|[123])\s*시간(\s*반)?")


def spoken_minutes(text: str) -> Set[int]:
    """발화에 나온 길이(분): "20분", "이십 분", "한 시간 반", "반 시간"."""
    found = {n for n in (sino_number(w) for w in _MINUTES.findall(text)) if n is not None}
    found |= {_HOUR_SPANS[h] + (30 if half else 0) for h, half in _SPAN.findall(text)}
    if re.search(r"(?<![가-힣])반\s*시간", text):
        found.add(30)
    return found


# --- 1. 맞추기 -----------------------------------------------------------------------


def _fit_place(type_: IntentType, slots: Dict[str, Any], text: str, ctx: UnderstandContext) -> None:
    """목적지 이름과 추천 범위를 계약 슬롯에 맞춘다. 발화에 근거가 없는 범위는 버린다."""
    if "area" in slots and not grounding.area_is_spoken(slots["area"], text):
        del slots["area"]
    if "place" in slots:
        slots["place"], area = grounding.split_place(slots["place"])
        if area is not None:
            slots.setdefault("area", area)
        elif type_ == IntentType.SET_DESTINATION and "area" not in slots:
            area = grounding.area_after(slots["place"], text)
            if area is not None:
                slots["area"] = area
    if type_ != IntentType.SET_DESTINATION:
        slots.pop("area", None)  # 계약에서 범위 칸은 set_destination에만 있다. 나머지는 목적지의 area(기본 both)를 따른다
    if type_ == IntentType.RECOMMEND:  # 장소 칸도 없다
        known = next((c.value.get("name") for c in ctx.conditions
                      if c.key == "destination" and isinstance(c.value, dict)), None)
        if "place" in slots and (grounding.is_generic_place(slots["place"]) or slots["place"] == known):
            del slots["place"]
    elif type_ in (IntentType.SET_DESTINATION, IntentType.START_TRAVEL) and "place" in slots:
        if grounding.is_generic_place(slots["place"]):
            raise Rejected("not_a_place")


def _fit_margin(slots: Dict[str, Any], text: str, ctx: UnderstandContext) -> None:
    """여유의 대상은 시각 조건과 같은 순서(말한 것 → 걸린 질문)로 정한다. 둘 다 없으면 비워 서버가 정하게 한다(계약)."""
    slots.pop("key", None)
    if says_return(text) and says_arrival(text):
        raise Rejected("margin_key_ambiguous")  # 슬롯에는 하나만 담을 수 있다
    key = time_key(text, ctx.pending_question)
    if key is not None:
        slots["key"] = key
    if grounding.says_no_margin(text):
        if slots.get("margin") == "more":
            raise Rejected("margin_conflict")
        slots["margin"] = "none"
    if slots.get("margin") == "none" and slots.get("amount"):
        raise Rejected("margin_conflict")


def fit_slots(type_: IntentType, slots: Dict[str, Any], text: str, ctx: UnderstandContext) -> None:
    """slots를 제자리에서 고친다. 맞출 수 없으면 Rejected."""
    if type_ == IntentType.SET_MARGIN:
        _fit_margin(slots, text, ctx)
    _fit_place(type_, slots, text, ctx)


# --- 2. 검사 -------------------------------------------------------------------------


def _check_start(slots: Dict[str, Any], text: str) -> None:
    place = slots.get("place")
    going_home = grounding.says_going_home(text, place) and not slots.get("conditions") and not grounding.is_round_trip(text)
    if going_home or grounding.refuses_to_start(text, place):
        raise Rejected("not_start")


def _place_type(value: Any, text: str) -> Union[str, List[str]]:
    """장소 종류. 하나면 글자, 둘 이상이면 목록이다(엔진은 둘 다 받는다: travel/engine/conditions._place_type)."""
    items = value if isinstance(value, list) else [value]
    if not items or not all(isinstance(item, str) and quoted(item, text) for item in items):
        raise Rejected("value_not_spoken")
    parts = [grounding.place_kinds(item) for item in items]
    if not all(parts):
        raise Rejected("not_a_place_type")
    kinds = list(dict.fromkeys(kind for part in parts for kind in part))
    if any(grounding.is_excluded(kind, text) for kind in kinds):
        raise Rejected("excluded_value")
    return kinds[0] if len(kinds) == 1 else kinds


def _check_flag(c: Dict[str, Any], destination: Optional[str], text: str, ctx: UnderstandContext) -> None:
    """제한 없음(unlimited)·빼기(remove). 발화가 그 조건을 가리키며 풀거나 빼겠다고 했어야 한다."""
    value = c.get("value")
    if c.get("remove") and c.get("unlimited"):
        raise Rejected("value_with_flag")
    if value is not None:
        if not isinstance(value, str) or not quoted(value, text):
            raise Rejected("value_not_spoken")
    elif c.get("remove") and c["key"] not in {known.key for known in ctx.conditions}:
        raise Rejected("remove_missing_key")
    if not grounding.releases(c["key"], text, ctx, destination):
        raise Rejected("flag_not_spoken")


def _check_conditions(conditions: List[Dict[str, Any]], destination: Optional[str], text: str, ctx: UnderstandContext,
                      times: List[SpokenTime]) -> None:
    keys = [c["key"] for c in conditions]
    if len(keys) != len(set(keys)):
        raise Rejected("duplicate_key")
    near = keys_near(times, text, destination)
    allowed = keys_of_times(times, text, ctx.pending_question, destination) or corrected_keys(text, ctx)
    for c in conditions:
        key, value = c["key"], c.get("value")
        if key == "other":
            raise Rejected("unsupported_condition")  # 담을 조건 키가 없다: 판정하지 못한 채 진행하지 않는다
        if c.get("remove") or c.get("unlimited"):
            _check_flag(c, destination, text, ctx)
        elif key in TIME_CONDITION_KEYS:
            said = {t.meridiem for t in times if t.value == value and near.get(t.text) in (None, key)}
            if not said or key not in allowed:
                raise Rejected("time_not_spoken")
            if c.get("meridiem") not in said:  # 오전·오후는 규칙이 읽은 것만 쓴다(LLM이 붙인 것은 버린다)
                if len(said) > 1:
                    raise Rejected("time_ambiguous")  # "오전 9시 … 오후 9시": 어느 쪽인지 LLM 값으로는 알 수 없다
                c["meridiem"] = said.pop()
        elif key == "destination":
            raise Rejected("destination_value")  # 목적지 확정 연산만 쓰는 키다. 글자를 넣으면 원장 모양이 깨진다
        elif key == "saved_places":
            if value not in ("include", "exclude") or not grounding.says_saved(text):
                raise Rejected("value_not_spoken")
        elif key == "parking":
            if not grounding.says_parking(text) or not (value is True or isinstance(value, str) and quoted(value, text)):
                raise Rejected("value_not_spoken")
            if grounding.refuses_parking(text):
                raise Rejected("value_denied")  # "주차는 안 돼도 괜찮아"
        elif key == "place_type":
            c["value"] = _place_type(value, text)
        elif not isinstance(value, str) or not quoted(value, text):
            raise Rejected("value_not_spoken")


def _already_known(times: List[SpokenTime], every: List[SpokenTime], text: str, ctx: UnderstandContext,
                   destination: Optional[str]) -> bool:
    """남은 시각(times)이 모두 이미 저장된 조건 그대로인가("여섯 시 귀가인데 여유 없어도 돼"). 시각이 없으면 True."""
    keys = keys_of_times(every, text, ctx.pending_question, destination) or TIME_CONDITION_KEYS
    known = [c.value for c in ctx.conditions if c.key in keys and isinstance(c.value, str)]
    return all(any(t.matches(value) for value in known) for t in times)


_HHMM = re.compile(r"\d{2}:\d{2}")


def _check_answer(value: str, text: str, ctx: UnderstandContext, times: List[SpokenTime]) -> bool:
    """걸린 질문의 답. 보기가 있으면 말한 번호·시각이 고른 보기와 같아야 하고, 없으면 발화에 나온 말이어야 한다.
    돌려주는 값: 말한 시각을 이 답에 담았는가."""
    choices = [c.value for c in ctx.pending_question.choices] if ctx.pending_question is not None else []
    if not choices:
        if not quoted(value, text):
            raise Rejected("value_not_spoken")
        return False
    numbers = grounding.spoken_ranks(text, len(choices))
    if numbers and not any(choices[n - 1] == value for n in numbers if n <= len(choices)):
        raise Rejected("number_not_spoken")
    if value == "end" and not grounding.says_end(text):
        raise Rejected("value_not_spoken")  # "여행 계속할 거야"로 진행 중인 여행을 끝내지 않는다
    if not _HHMM.fullmatch(value):
        return False
    # 오전·오후 질문: 발화로 보기 하나가 정해지고 그것이 고른 보기여야 한다
    if grounding.time_choices_said(text, [c for c in choices if _HHMM.fullmatch(c)] if not numbers else choices, numbers) != [value]:
        raise Rejected("time_not_spoken")
    return True


# 시각 바로 뒤에서 영업을 말하는가("밤 열 시까지 하는 데", "저녁 여덟 시에도 문 여는 데")
_OPEN_AT = re.compile(r"(?:까지|에도|에|도|쯤|정도)*\s*(?:(?:문|계속|안)\s?)?(?:여는|여나|여는지|열(?:어|려|었|린|고)|연|영업|운영|닫|장사|하는\s?(?:데|곳|[가-힣]{2,}))")
_FROM_TO = re.compile(r"\s?에서(?=.{0,20}(?:시|반|분|정오|자정)\s?(?:까지)?(?:으로|로))")


def _moved_from(time: SpokenTime, text: str) -> bool:
    """"여섯 시에서 일곱 시로 늦춰 줘"의 여섯 시인가. 담을 시각이 아니다."""
    return bool(_FROM_TO.match(text, text.find(time.text) + len(time.text)))


def _check_times_kept(slots: Dict[str, Any], conditions: List[Dict[str, Any]], text: str, ctx: UnderstandContext,
                      times: List[SpokenTime], destination: Optional[str]) -> None:
    """말한 시각 가운데 어디에도 담지 않은 것이 하나라도 있으면 조용히 빼고 진행하지 않는다."""
    holders = [slots.get("content"), slots.get("text"), slots.get("value")]  # 말한 그대로 옮기는 글 칸
    for c in conditions:
        if c["key"] == "hours" and isinstance(c.get("value"), str):  # "밤 10시까지 여는 곳"
            if any(quoted(t.text, c["value"]) and not _OPEN_AT.match(text, text.find(t.text) + len(t.text)) for t in times):
                raise Rejected("time_not_spoken")  # 귀가·도착 시각을 영업시간으로 넣었다
            holders.append(c["value"])
    held = [h for h in holders if isinstance(h, str)]
    put = {(c.get("value"), c.get("meridiem")) for c in conditions if c["key"] in TIME_CONDITION_KEYS}
    old = {(t.value, t.meridiem) for t in times if _moved_from(t, text)}
    if old & put:
        raise Rejected("time_not_spoken")  # 바꾸기 전 시각을 새 값으로 넣었다
    left = [t for t in times if (t.value, t.meridiem) not in put | old and not any(quoted(t.text, h) for h in held)]
    if any(t.value is None for t in left):
        raise Rejected("unclear_time")  # 정할 수 없는 시각을 LLM이 추측하게 두지 않는다
    if left and not _already_known(left, times, text, ctx, destination):
        raise Rejected("time_ignored")


def check_slots(type_: IntentType, slots: Dict[str, Any], text: str, ctx: UnderstandContext,
                times: List[SpokenTime]) -> None:
    """fit_slots를 거친 서버 슬롯을 발화와 맞춰 본다. 어긋나면 Rejected. 오전·오후와 장소 종류는 규칙으로 읽은 값을
    제자리에 쓴다. times는 nlu.times.spoken_times(text). 슬롯이 없는 의도도 말한 시각을 빠뜨렸는지는 본다."""
    if type_ == IntentType.UNKNOWN:
        return
    if type_ in WITH_CONDITIONS and grounding.says_in_or_out(text, slots.get("place")):
        raise Rejected("in_or_out")  # LLM이 알리지 않고 뺐더라도 모른 척 진행하지 않는다
    conditions = slots.get("conditions") or []
    destination = slots.get("place") if type_ in (IntentType.SET_DESTINATION, IntentType.START_TRAVEL) else None
    if destination is not None and (grounding.is_refused_place(destination, text) or "말고" in destination):
        raise Rejected("excluded_value")  # "양평 말고 가평으로"의 양평
    if type_ == IntentType.SET_MODE and not grounding.asks_mode(slots["mode"], text):
        raise Rejected("mode_not_spoken")
    _check_conditions(conditions, destination, text, ctx, times)
    if type_ == IntentType.START_TRAVEL:
        _check_start(slots, text)
    if type_ == IntentType.SET_CONDITION and not conditions:
        raise Rejected("no_condition")
    if not (type_ == IntentType.ANSWER and _check_answer(slots["value"], text, ctx, times)):
        _check_times_kept(slots, conditions, text, ctx, times, destination)
    names = slots.get("names") or []
    for value in [slots.get(name) for name in ("place", "reason", "duration", "content", "text")] \
            + (slots.get("keep_attrs") or []) + names:
        if value is not None and not quoted(value, text):
            raise Rejected("value_not_spoken")
    if any(grounding.is_excluded(name, text) for name in names):
        raise Rejected("excluded_value")  # "공원 말고 카페로"의 공원
    if "amount" in slots and slots["amount"] not in spoken_minutes(text):
        raise Rejected("number_not_spoken")
    if "ranks" in slots and not grounding.ranks_are_spoken(slots["ranks"], text, len(ctx.candidate_ids)):
        raise Rejected("number_not_spoken")
    if "rank" in slots and slots["rank"] not in grounding.stop_numbers(text):
        raise Rejected("number_not_spoken")
