"""LLM 스키마 ③″(5갈래, 공용 칸): 갈래 구성, 칸 수 예산, 24개 의도 왕복, 공용 칸 되돌리기, 남의 칸 버리기."""

import json

import pytest

import schemas as s
from nlu import llm_schema as LS
from nlu.llm_prompt import SYSTEM_PROMPT

I = s.IntentType

GROUPS = {
    "none": {"approve", "reject", "hold", "stop_suggestions", "end_trip", "depart", "unknown"},
    "conditions": {"start_travel", "recommend", "set_condition", "set_destination"},
    "choose": {"revert", "more_details", "set_mode", "ask_status"},
    "answer": {"answer"},
    "write": {"set_margin", "select_candidate", "remember", "forget", "find_similar", "request_rest", "ui_action",
              "edit_plan"},
}


def branches():
    return LS.llm_schema()["properties"]["intent"]["anyOf"]


def type_names(branch):
    node = branch["properties"]["type"]
    return node.get("enum") or [node["const"]]


def nodes(node, out, is_field=False):
    if isinstance(node, dict):
        out.append((node, is_field))
        for child in (node.get("properties") or {}).values():
            nodes(child, out, True)
        if isinstance(node.get("items"), dict):
            nodes(node["items"], out)
        for child in node.get("anyOf") or []:
            nodes(child, out)
    return out


def test_groups_are_the_planned_five():
    assert {g: {i.value for i in LS.group_intents(g)} for g in LS.GROUPS} == GROUPS
    assert [set(type_names(b)) for b in branches()] == [GROUPS[g] for g in LS.GROUPS]
    assert branches()[3]["properties"]["type"] == {"type": "string", "const": "answer"}
    slots = [list(b["properties"]["slots"]["properties"]) for b in branches()]
    assert slots == [[], ["place", "conditions", "area"], ["which", "what", "mode"], ["value"],
                     ["place", "text", "names", "numbers", "margin", "key", "scope", "target", "action", "op"]]


def test_field_budget(record_property):
    """칸 수(properties 안의 칸 수) ≤ 45: 실제 API 경계(통과 58·실패 62)의 약 75%. 글자·자유 문자열은 기록만."""
    found = nodes(LS.llm_schema(), [])
    fields = sum(1 for _, is_field in found if is_field)
    free = sum(1 for n, _ in found if n.get("type") == "string" and "enum" not in n and "const" not in n)
    chars = len(json.dumps(_strip(LS.llm_schema()), ensure_ascii=False, separators=(",", ":")))
    record_property("schema_fields", fields)
    record_property("schema_free_strings", free)
    record_property("schema_chars_without_descriptions", chars)
    assert LS.SCHEMA_FIELD_BUDGET == 45
    assert fields <= LS.SCHEMA_FIELD_BUDGET, fields
    assert fields == 35  # 지금 값(바뀌면 llm_probe를 돌리고 이 줄을 고친다). 참고: 자유 문자열 7, 글자 3,379


def _strip(node):
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k != "description"}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def test_write_group_has_no_free_text_besides_shared_fields():
    write = branches()[4]["properties"]["slots"]["properties"]
    free = [k for k, v in write.items() if v.get("type") == "string" and "enum" not in v]
    assert free == ["place", "text"]


# 의도마다 그 의도의 칸을 모두 쓰는 예시(공용 칸 되돌리기까지 본다)
SAMPLES = {
    I.START_TRAVEL: {"place": "양평", "conditions": [{"key": "companions", "value": "가족"}]},
    I.RECOMMEND: {"conditions": [{"key": "mood", "value": "휴식"}, {"key": "parking", "unlimited": True}]},
    I.SET_CONDITION: {"conditions": [{"key": "return_by", "value": "6:00", "meridiem": "pm", "scope": "trip"},
                                     {"key": "place_type", "value": "공원", "replaces": "전시"}]},
    I.SET_DESTINATION: {"place": "강릉", "area": "on_route", "conditions": [{"key": "crowd", "remove": True}]},
    I.SET_MARGIN: {"margin": "more", "amount": 20, "key": "return_by"},
    I.SELECT_CANDIDATE: {"ranks": [1, 3]},
    I.APPROVE: {},
    I.REJECT: {},
    I.HOLD: {},
    I.REVERT: {"which": "first"},
    I.STOP_SUGGESTIONS: {},
    I.MORE_DETAILS: {"what": "detail"},
    I.REMEMBER: {"content": "아이가 매운 걸 못 먹어", "scope": "long_term"},
    I.FORGET: {"content": "그 카페", "target": "saved_place"},
    I.FIND_SIMILAR: {"place": "첨성대", "reason": "조용해서", "keep_attrs": ["조용함", "야외"]},
    I.REQUEST_REST: {"place": "휴게소", "duration": "삼십 분"},
    I.END_TRIP: {},
    I.SET_MODE: {"mode": "care"},
    I.ASK_STATUS: {"what": "itinerary"},
    I.ANSWER: {"value": "바다 쪽"},
    I.UI_ACTION: {"action": "search_places", "text": "첨성대"},
    I.EDIT_PLAN: {"op": "remove_stop", "place": "황리단길", "rank": 2},
    I.DEPART: {},
    I.UNKNOWN: {},
}


def test_samples_cover_every_intent():
    assert set(SAMPLES) == set(s.SLOT_MODELS)
    for intent, slots in SAMPLES.items():
        s.validate_slots(s.Intent(type=intent, slots=slots, confidence=0.0, source="llm"))


@pytest.mark.parametrize("intent", list(SAMPLES), ids=lambda i: i.value)
def test_every_intent_round_trips(intent):
    slots = SAMPLES[intent]
    data = json.loads(json.dumps(LS.to_llm_output(intent, slots)))
    group = [b for b in branches() if intent.value in type_names(b)][0]
    assert set(data["intent"]["slots"]) == set(group["properties"]["slots"]["properties"])  # 갈래의 칸 모두
    dropped = []
    assert LS.parse_llm_output(data, dropped=dropped) == (intent, slots, "clear")
    assert dropped == []


@pytest.mark.parametrize("intent,llm_slots,server", [
    (I.REMEMBER, {"text": "창가 자리", "scope": "trip"}, {"content": "창가 자리", "scope": "trip"}),
    (I.FORGET, {"text": "그 기억", "target": "memory"}, {"content": "그 기억", "target": "memory"}),
    (I.FIND_SIMILAR, {"text": "뷰가 좋아서", "names": ["바다"]}, {"reason": "뷰가 좋아서", "keep_attrs": ["바다"]}),
    (I.REQUEST_REST, {"text": "십 분"}, {"duration": "십 분"}),
    (I.UI_ACTION, {"action": "search_places", "text": "카페"}, {"action": "search_places", "text": "카페"}),
    (I.SELECT_CANDIDATE, {"numbers": [2]}, {"ranks": [2]}),
    (I.SELECT_CANDIDATE, {"names": ["첨성대"]}, {"names": ["첨성대"]}),
    (I.SET_MARGIN, {"margin": "less", "numbers": [10]}, {"margin": "less", "amount": 10}),
    (I.EDIT_PLAN, {"op": "add_stop", "numbers": [1]}, {"op": "add_stop", "rank": 1}),
])
def test_shared_fields_go_back_to_model_fields(intent, llm_slots, server):
    data = LS.to_llm_output(intent, {"action": "show_map"} if intent == I.UI_ACTION else
                            {"op": "reorder"} if intent == I.EDIT_PLAN else
                            {"margin": "none"} if intent == I.SET_MARGIN else
                            {"ranks": [9]} if intent == I.SELECT_CANDIDATE else {})
    if intent == I.SELECT_CANDIDATE:
        data["intent"]["slots"]["numbers"] = []
    data["intent"]["slots"].update(llm_slots)
    assert LS.parse_llm_output(data)[1] == server


@pytest.mark.parametrize("intent,base,stray,dropped", [
    (I.RECOMMEND, {"conditions": [{"key": "parking", "value": "있어"}]}, {"place": "양평", "area": "both"},
     ["place", "area"]),
    (I.SET_MODE, {"mode": "daily"}, {"which": "first", "what": "rest"}, ["which", "what"]),
    (I.REMEMBER, {"content": "x"}, {"numbers": [3], "names": ["a"], "action": "show_map", "place": "집"},
     ["place", "names", "numbers", "action"]),
    (I.SELECT_CANDIDATE, {"ranks": [1]}, {"text": "음", "op": "reorder"}, ["text", "op"]),
])
def test_other_intents_fields_are_dropped_not_rejected(intent, base, stray, dropped):
    data = LS.to_llm_output(intent, base)
    data["intent"]["slots"].update(stray)
    found = []
    kind, slots, _ = LS.parse_llm_output(data, dropped=found)
    assert kind == intent and slots == base
    assert sorted(found) == sorted(dropped)
    assert LS.parse_llm_output(data)[1] == base  # dropped를 안 넘겨도 같다


def test_empty_values_in_other_fields_are_not_counted():
    data = LS.to_llm_output(I.SET_MODE, {"mode": "daily"})
    data["intent"]["slots"].update(which="UNSPECIFIED", what=" unspecified ")
    found = []
    LS.parse_llm_output(data, dropped=found)
    assert found == []


@pytest.mark.parametrize("intent,slots", [
    (I.SET_MARGIN, {"margin": "more", "numbers": [10, 20]}),   # 값 하나인 칸에 둘
    (I.EDIT_PLAN, {"op": "add_stop", "numbers": [0]}),          # rank ≥ 1
    (I.SET_MODE, {"mode": "unspecified"}),                      # 필수 칸
    (I.MORE_DETAILS, {"what": "itinerary"}),                    # 합친 enum 값이지만 이 의도의 값이 아니다
    (I.UI_ACTION, {"action": "unspecified"}),
])
def test_own_field_rules_still_apply(intent, slots):
    data = LS.to_llm_output(intent, {})
    data["intent"]["slots"].update(slots)
    with pytest.raises(LS.LlmSlotError):
        LS.parse_llm_output(data)


@pytest.mark.parametrize("intent", [I.APPROVE, I.REJECT, I.HOLD, I.END_TRIP])
def test_no_slot_intents_stay_strict(intent):
    data = LS.to_llm_output(intent, {})
    assert data["intent"]["slots"] == {}
    data["intent"]["slots"]["proposal_id"] = "p-1"  # 승인 대상은 LLM이 만들지 않는다
    with pytest.raises(LS.LlmShapeError):
        LS.parse_llm_output(data)


def test_slots_missing_a_group_field_is_shape_error():
    data = LS.to_llm_output(I.REMEMBER, {"content": "x"})
    del data["intent"]["slots"]["numbers"]
    with pytest.raises(LS.LlmShapeError):
        LS.parse_llm_output(data)
    data = LS.to_llm_output(I.REMEMBER, {"content": "x"})
    data["intent"]["slots"]["content"] = "x"  # 모델 칸 이름은 LLM 칸이 아니다
    with pytest.raises(LS.LlmShapeError):
        LS.parse_llm_output(data)


def test_free_text_in_write_group_must_use_shared_field(monkeypatch):
    names = dict(LS.LLM_NAMES)
    del names[("RememberSlots", "content")]
    monkeypatch.setattr(LS, "LLM_NAMES", names)
    with pytest.raises(LS.SchemaError, match="RememberSlots.content"):
        LS.llm_schema()


@pytest.mark.parametrize("model,field,other", [
    ("RequestRestSlots", "duration", "place"),   # place → place와 duration → place
    ("FindSimilarSlots", "keep_attrs", "text"),     # reason → text와 keep_attrs → text
])
def test_one_intent_cannot_use_a_shared_field_twice(monkeypatch, model, field, other):
    names = dict(LS.LLM_NAMES)
    names[(model, field)] = "place" if other == "place" else "text"
    monkeypatch.setattr(LS, "LLM_NAMES", names)
    with pytest.raises(LS.SchemaError, match="같은 LLM 칸") as error:
        LS.llm_schema()
    assert model in str(error.value) and field in str(error.value)


def test_shared_field_kind_must_match(monkeypatch):
    names = dict(LS.LLM_NAMES)
    names[("FindSimilarSlots", "keep_attrs")] = "text"
    monkeypatch.setattr(LS, "LLM_NAMES", names)
    with pytest.raises(LS.SchemaError, match="FindSimilarSlots.keep_attrs"):
        LS.llm_schema()


def test_per_intent_schema_is_the_old_shape():
    old = LS.per_intent_schema()["properties"]["intent"]["anyOf"]
    assert [b["properties"]["type"]["const"] for b in old] == [i.value for i in s.SLOT_MODELS]


def test_prompt_says_which_fields_each_intent_uses():
    for phrase in ("text에 기억할 내용", "text에 잊을 내용", "numbers", "names", "공용 칸",
                   "그 의도와 상관없는 칸은 비워 둔다",
                   "set_margin의 margin)에는 unspecified를 쓰지 않는다. 고를 수 없으면 type을 unknown으로",
                   "고른 의도가 쓰지 않는 정해진 값 칸은 모두 unspecified로 쓴다"):
        assert phrase in SYSTEM_PROMPT, phrase
    for removed in ("content는 기억할 내용", "amount는", "rank는 말한 번호"):
        assert removed not in SYSTEM_PROMPT


def test_partly_used_enum_fields_say_which_intent_uses_them():
    """갈래의 일부 의도만 쓰는 정해진 값 칸은 설명에 쓰는 의도를 적는다(2026-12-15 평가: margin을 다른 의도에 채워 버린 칸 14개).
    margin의 none은 "말하지 않음"이 아니라고 적는다. 칸 수(예산)는 그대로다."""
    write = LS._group_fields("write")
    assert write["margin"]["description"].startswith("less 줄임, more 늘림, none 여유 없이(말하지 않음이 아니다). ")
    assert write["margin"]["description"].endswith("set_margin에서만 쓴다. 다른 의도면 unspecified")
    for name, owner in (("key", "set_margin"), ("scope", "remember"), ("target", "forget"), ("action", "ui_action"),
                        ("op", "edit_plan")):
        assert write[name]["description"] == "%s에서만 쓴다. 다른 의도면 unspecified" % owner, name
    assert LS._group_fields("choose")["what"]["description"].startswith("more_details·ask_status에서만")
    assert LS._group_fields("choose")["mode"]["description"] == "set_mode에서만 쓴다. 다른 의도면 unspecified"
