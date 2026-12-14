"""계약 1.5 모양 검증(docs/iaynu/contract-1.5-design.md 4절 변경 1~9, 12).

모드 content·thinq, 새 의도 ui_action·edit_plan·depart, 화면 동작 카탈로그, 조건 키 mood·saved_places, 둘러보기 후보,
초안 고치기·경유, nearby, 출발·진행 상태, 준비 질문. 서버 동작 연결은 후속 PR이라 여기서는 모델·고정 응답과
"새 값이 와도 지금 서버가 깨지지 않는다"만 본다.
"""

import asyncio
import itertools
import json
import typing

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import nlu
import schemas as s
from app.core import shutdown_engine_pool
from app.main import app
from app.pipeline import ACK_MODE, NOT_READY, Pipeline
from gate_helpers import fresh_core
from nlu import llm as L
from nlu.llm_prompt import SYSTEM_PROMPT
from nlu.llm_schema import llm_schema, parse_llm_output, to_llm_output

I = s.IntentType
client = TestClient(app)
_ids = itertools.count(1)
NOW = "2026-12-14T10:30:00+09:00"


@pytest.fixture(autouse=True)
def llm_off():
    L.install()
    shutdown_engine_pool()
    yield
    shutdown_engine_pool()


# --- 1. 모드 ----------------------------------------------------------------------------------


def test_modes_include_content_and_thinq():
    assert typing.get_args(s.Mode) == ("travel", "care", "daily", "content", "thinq")
    assert s.DEFAULT_MODE == "daily"
    for mode in ("content", "thinq"):
        assert s.SetModeSlots(mode=mode).mode == mode
        assert s.ModeChange(request_id="r", mode=mode).mode == mode


def test_every_non_travel_mode_has_sentences():
    """음성 경로가 새 모드에서 문장 표 KeyError로 실패하지 않는다(바꿈·묻기·유지)."""
    for mode in typing.get_args(s.Mode):
        if mode == "travel":
            continue
        base = ACK_MODE[mode]
        for template_id in (base, base + ".ask", base + ".kept"):
            assert nlu.render(template_id, {})


class FixedM2:
    def __init__(self, intent):
        self.intent = intent

    async def understand(self, text, ctx):
        return self.intent

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def make_turn(core, text="말", observed=None):
    turn_id = "c15-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=False, observed=observed or s.Observed()))
    return turn_id


def say(core, intent, text="말", observed=None):
    turn_id = make_turn(core, text, observed)
    asyncio.run(Pipeline(core, m2=lambda: FixedM2(intent)).run(turn_id))
    return core.turn_record(turn_id)


@pytest.mark.parametrize("mode", ["content", "thinq"])
def test_voice_set_mode_to_new_modes(mode):
    core, trip = fresh_core()
    record = say(core, s.Intent(type=I.SET_MODE, slots={"mode": mode}, confidence=1.0, source="rule"))
    assert record.turn.state == "speaking"
    assert record.reply.template_id == ACK_MODE[mode] + ".ask"  # 진행 중 여행이 있어 mode_switch를 묻는다
    assert core.get_session("s").mode == mode


@pytest.mark.parametrize("mode", ["content", "thinq"])
def test_button_mode_change_to_new_modes(mode):
    core, trip = fresh_core()
    result = core.change_mode("s", s.ModeChange(request_id="m-" + mode, mode=mode))
    assert result.session.mode == mode and result.question is not None


# --- 2. 새 의도 ---------------------------------------------------------------------------------


def test_intents_are_24_with_three_new():
    assert len(I) == 24
    assert {I.UI_ACTION.value, I.EDIT_PLAN.value, I.DEPART.value} == {"ui_action", "edit_plan", "depart"}
    assert set(s.SLOT_MODELS) == set(I)
    assert s.SLOT_MODELS[I.DEPART] is s.NoSlots


@pytest.mark.parametrize("type_,slots", [
    (I.UI_ACTION, {"action": "show_overview"}),
    (I.UI_ACTION, {"action": "search_places", "text": "첨성대"}),
    (I.EDIT_PLAN, {"op": "reorder"}),
    (I.EDIT_PLAN, {"op": "add_stop", "place": "황리단길"}),
    (I.EDIT_PLAN, {"op": "remove_stop", "rank": 2}),
    (I.DEPART, {}),
    (I.SELECT_CANDIDATE, {"ranks": [1, 2]}),
    (I.SELECT_CANDIDATE, {"names": ["첨성대", "황리단길"]}),
])
def test_new_slot_shapes_pass(type_, slots):
    s.validate_slots(s.Intent(type=type_, slots=slots, confidence=0.8))


@pytest.mark.parametrize("type_,slots", [
    (I.UI_ACTION, {}),
    (I.UI_ACTION, {"action": "approve"}),             # 카탈로그 밖
    (I.UI_ACTION, {"action": "show_overview", "x": 1}),
    (I.EDIT_PLAN, {}),
    (I.EDIT_PLAN, {"op": "swap"}),
    (I.EDIT_PLAN, {"op": "remove_stop", "rank": 0}),
    (I.DEPART, {"place": "다음"}),
    (I.SELECT_CANDIDATE, {}),                          # 둘 다 없음
    (I.SELECT_CANDIDATE, {"ranks": [1], "names": ["첨성대"]}),  # 둘 다 있음
    (I.SELECT_CANDIDATE, {"ranks": []}),
    (I.SELECT_CANDIDATE, {"names": []}),
    (I.SELECT_CANDIDATE, {"names": [""]}),
    (I.SELECT_CANDIDATE, {"names": ["  "]}),            # 공백뿐인 이름
    (I.SELECT_CANDIDATE, {"names": ["첨성대", "\t"]}),
    (I.SELECT_CANDIDATE, {"ranks": [0]}),
])
def test_bad_new_slot_shapes_fail(type_, slots):
    with pytest.raises(ValidationError):
        s.validate_slots(s.Intent(type=type_, slots=slots, confidence=0.8))


@pytest.mark.parametrize("intent", [
    s.Intent(type=I.UI_ACTION, slots={"action": "show_map"}, confidence=0.8, source="llm"),
    s.Intent(type=I.EDIT_PLAN, slots={"op": "reorder"}, confidence=0.8, source="llm"),
    s.Intent(type=I.DEPART, slots={}, confidence=0.8, source="llm"),
])
def test_new_intents_do_not_break_the_current_pipeline(intent):
    """서버 연결 전: 새 의도가 와도 턴이 실패하지 않고 "아직 준비 중"으로 답한다(상태는 그대로)."""
    core, trip = fresh_core()
    before = (core.get_ledger(trip.id).version, core.store.get_trip(trip.id).trip.itinerary_version)
    record = say(core, intent)
    assert record.turn.state == "speaking" and record.reply.template_id == NOT_READY
    assert (core.get_ledger(trip.id).version, core.store.get_trip(trip.id).trip.itinerary_version) == before


# --- 3. 화면 동작 카탈로그 ---------------------------------------------------------------------

SCREEN_VERBS = {"show", "pause", "resume", "next", "prev", "search", "mute", "unmute"}  # 화면 동작이 쓸 수 있는 첫 낱말
STATE_NOUNS = {"trip", "proposal", "course", "plan", "stop", "destination"}  # 상태를 가리키는 낱말(첫 낱말 뒤에 오면 안 된다)


def is_screen_action_name(name):
    """허용 동사 방식: 첫 낱말이 화면 동사이고, 나머지 낱말에 여행 상태를 가리키는 말이 없다."""
    words = name.split("_")
    return words[0] in SCREEN_VERBS and not set(words[1:]) & STATE_NOUNS


def test_catalog_is_closed_and_described():
    names = typing.get_args(s.UiAction)
    assert len(names) == 12 and set(names) == set(s.UI_ACTIONS)
    assert all(s.UI_ACTIONS[name] for name in names)


def test_catalog_items_are_all_screen_actions():
    """카탈로그 항목은 모두 화면 동작이다: 의도 이름도, 상태를 바꾸는 말(승인·출발·종료·고르기 등)도 아니다."""
    intent_values = {i.value for i in I}
    for name in s.UI_ACTIONS:
        assert name not in intent_values
        assert is_screen_action_name(name), name


@pytest.mark.parametrize("name", ["accept_course", "leave_now", "ok_route", "close_course", "next_destination",
                                  "pick_first", "yes"])
def test_state_changing_names_fail_the_catalog_rule(name):
    assert not is_screen_action_name(name)


def test_reply_ui_action_is_action_and_text():
    reply = s.TurnReply(template_id="t", text="x", ui_action={"action": "search_places", "text": "<b>첨성대</b>"},
                        suggestions=["전체 코스 보여줘"])
    assert reply.ui_action == s.UiActionSlots(action="search_places", text="<b>첨성대</b>")  # 글자 그대로 넘긴다
    assert reply.suggestions == ["전체 코스 보여줘"]
    assert s.TurnReply(template_id="t", text="x", ui_action={"action": "show_overview"}).ui_action.text is None
    for bad in ("show_overview", {"action": "end_trip"}, {"action": "show_map", "x": 1}):
        with pytest.raises(ValidationError):
            s.TurnReply(template_id="t", text="x", ui_action=bad)
    old = s.TurnReply(template_id="t", text="x")
    assert old.ui_action is None and old.suggestions is None


def test_observed_ui_actions_take_any_name_within_limits():
    assert s.Observed(ui_actions=["show_map", "approve_and_go"]).ui_actions == ["show_map", "approve_and_go"]
    assert s.Observed().ui_actions is None
    assert len(s.Observed(ui_actions=["n%d" % i for i in range(32)]).ui_actions) == 32
    assert s.Observed(ui_actions=["a" * 40]).ui_actions == ["a" * 40]
    with pytest.raises(ValidationError):
        s.Observed(ui_actions=["n%d" % i for i in range(33)])   # 33개
    with pytest.raises(ValidationError):
        s.Observed(ui_actions=["a" * 41])                       # 41자


def test_unknown_ui_action_names_are_not_422():
    body = {"id": "t-ui-1", "session_id": "s-ui", "request_id": "r-ui-1", "input_mode": "voice", "text": "지도 보여줘",
            "barge_in": False, "observed": {"ui_actions": ["show_map", "future_button"]}}
    assert client.post("/v1/turns", json=body).status_code == 202  # 받는다(모르는 이름은 서버가 버린다)
    too_many = {**body, "id": "t-ui-2", "request_id": "r-ui-2",
                "observed": {"ui_actions": ["n%d" % i for i in range(33)]}}
    assert client.post("/v1/turns", json=too_many).status_code == 422
    too_long = {**body, "id": "t-ui-3", "request_id": "r-ui-3", "observed": {"ui_actions": ["a" * 41]}}
    assert client.post("/v1/turns", json=too_long).status_code == 422


def test_context_keeps_only_catalog_names_and_counts_the_rest():
    core, trip = fresh_core()
    turn_id = make_turn(core, observed=s.Observed(ui_actions=["show_map", "secret_button", "mute_voice", "<x>"]))
    ctx = core.turn_context(turn_id)
    assert ctx.observed.ui_actions == ["show_map", "mute_voice"] and ctx.ui_actions_dropped == 2
    assert core.turn_record(turn_id).observed.ui_actions[1] == "secret_button"  # 기록은 그대로, 문맥만 거른다
    clean = core.turn_context(make_turn(core, observed=s.Observed(ui_actions=["show_map"])))
    assert clean.observed.ui_actions == ["show_map"] and clean.ui_actions_dropped == 0
    assert core.turn_context(make_turn(core)).observed.ui_actions is None


def test_dropped_ui_action_count_goes_to_metrics_without_names():
    core, trip = fresh_core()
    intent = s.Intent(type=I.UI_ACTION, slots={"action": "show_map"}, confidence=0.8, source="llm")
    say(core, intent, observed=s.Observed(ui_actions=["show_map", "secret_button", "other_secret"]))
    say(core, intent, observed=s.Observed(ui_actions=["show_map"]))
    metrics = [e for e in core.metrics.all() if e.type == "turn_completed"]
    assert [m.payload.get("ui_actions_dropped") for m in metrics] == [2, None]
    dumped = json.dumps([m.model_dump(mode="json") for m in core.metrics.all()], ensure_ascii=False)
    assert "secret_button" not in dumped and "other_secret" not in dumped


def test_llm_sees_only_filtered_names():
    """문맥(UnderstandContext)에는 화면 동작 이름 칸이 없다. 걸러내기 전 이름은 M2에 가지 않는다."""
    seen = []

    class Spy(FixedM2):
        async def understand(self, text, ctx):
            seen.append(ctx.model_dump_json())
            return self.intent

    core, trip = fresh_core()
    turn_id = make_turn(core, observed=s.Observed(ui_actions=["show_map", "secret_button"]))
    asyncio.run(Pipeline(core, m2=lambda: Spy(s.Intent(type=I.DEPART, slots={}, confidence=0.8))).run(turn_id))
    assert seen and all("secret_button" not in text for text in seen)


def test_turn_create_accepts_ui_actions():
    body = {"id": "t1", "session_id": "s1", "request_id": "r1", "input_mode": "voice", "text": "지도 보여줘",
            "barge_in": False, "observed": {"ui_actions": ["show_map"]}}
    assert s.TurnCreate.model_validate(body).observed.ui_actions == ["show_map"]


# --- 4. 조건 키·보기 값 ------------------------------------------------------------------------


def test_condition_keys_and_reserved_choice_values():
    assert {"mood", "saved_places"} <= set(s.KNOWN_CONDITION_KEYS)
    text = s.PendingQuestion.model_fields["choices"].description
    for value in ("unlimited", "skip", "none"):
        assert value in text
    kinds = typing.get_args(s.PendingQuestion.model_fields["kind"].annotation)
    assert len(kinds) == 11  # 새 질문 종류는 만들지 않는다


# --- 5. 둘러보기 후보 --------------------------------------------------------------------------


def candidate(**extra):
    return {"id": "c1", "list_version": 1, "place_id": "kto:1", "rank": 1, "origin": "preference", "checks": [],
            "taste": {"score": 0.5, "reasons": []}, **extra}


def test_discover_origin_theme_and_themes():
    c = s.Candidate.model_validate(candidate(origin="discover", theme="바다 보며 쉬기"))
    assert c.origin == "discover" and c.theme == "바다 보며 쉬기"
    old = s.Candidate.model_validate(candidate())
    assert old.theme is None
    r = s.RecommendResponse(list_version=1, condition_version=1, candidates=[c], themes=["바다 보며 쉬기"])
    assert r.themes == ["바다 보며 쉬기"]
    assert s.RecommendResponse(list_version=1, condition_version=1, candidates=[]).themes is None
    assert "themes" in s.CandidatesReadyData.model_fields


# --- 6·7. 초안 고치기·경유·nearby -------------------------------------------------------------


def test_revise_via_options_replaced_by_and_max_stops():
    assert s.MAX_STOPS == 4
    body = s.ProposalRevise(request_id="r", base_version=0, op="add_stop", rank=1)
    assert body.place_id is None
    with pytest.raises(ValidationError):
        s.ProposalRevise(request_id="r", base_version=0, op="swap")
    with pytest.raises(ValidationError):
        s.ProposalRevise(request_id="r", base_version=0, op="remove_stop", rank=0)
    via = s.ViaOption(place_id="kto:9", name="경주 대릉원", extra_drive_min=12, return_eta=NOW)
    assert via.extra_drive_min == 12
    assert s.ViaOption(place_id="kto:9", extra_drive_min=0).extra_drive_min == 0
    with pytest.raises(ValidationError):
        s.ViaOption(place_id="kto:9", extra_drive_min=-1)
    assert s.ChangeProposal.model_fields["via_options"].default is None
    resolved = s.ProposalResolvedData(trip_id="t", proposal_id="p1", status="stale", replaced_by="p2")
    assert resolved.replaced_by == "p2"
    assert s.ProposalResolvedData(trip_id="t", proposal_id="p1", status="stale").replaced_by is None


@pytest.mark.parametrize("op", ["add_stop", "remove_stop", "reorder"])
def test_revise_place_id_and_rank_together_is_422(op):
    with pytest.raises(ValidationError):
        s.ProposalRevise(request_id="r", base_version=0, op=op, place_id="kto:9", rank=1)
    assert s.ProposalRevise(request_id="r", base_version=0, op=op, place_id="kto:9").rank is None
    assert s.ProposalRevise(request_id="r", base_version=0, op=op, rank=1).place_id is None
    neither = s.ProposalRevise(request_id="r", base_version=0, op=op)  # 둘 다 없음은 받는다(뜻은 서버 ⑦)
    assert neither.place_id is None and neither.rank is None
    response = client.post("/v1/proposals/p-1/revise", json={"request_id": "rv-" + op, "base_version": 0, "op": op,
                                                             "place_id": "kto:9", "rank": 1})
    assert response.status_code == 422


def test_voice_edit_plan_stays_loose():
    """음성 EditPlanSlots는 place와 rank를 함께 받는다(말한 것을 다 싣고 서버가 정한다)."""
    s.validate_slots(s.Intent(type=I.EDIT_PLAN, slots={"op": "add_stop", "place": "황리단길", "rank": 2},
                              confidence=0.8))
    s.validate_slots(s.Intent(type=I.EDIT_PLAN, slots={"op": "remove_stop"}, confidence=0.8))


def test_nearby_trigger_and_demo_kind():
    assert "nearby" in typing.get_args(s.ProposalTrigger)
    assert s.ProposalSummary(id="p", trigger="nearby", reason="근처에 찜한 곳").trigger == "nearby"
    response = client.post("/v1/demo/inject", json={"request_id": "inj-nearby", "kind": "nearby"})
    assert response.status_code == 200 and response.json()["kind"] == "nearby"
    assert "nearby" in typing.get_args(s.SituationDetectedData.model_fields["kind"].annotation)


# --- 8. 출발·진행 상태 -------------------------------------------------------------------------


def test_trip_progress_is_optional():
    trip = {"id": "t", "session_id": "s", "status": "active", "condition_version": 1, "started_at": NOW}
    assert s.Trip.model_validate(trip).progress is None
    with_progress = s.Trip.model_validate({**trip, "progress": {"stop_index": 1, "at_stop": True}})
    assert with_progress.progress.stop_index == 1 and with_progress.progress.at_stop
    with pytest.raises(ValidationError):
        s.TripProgress(stop_index=-1, at_stop=False)
    assert s.DepartRequest(request_id="r").base_version is None


# --- 9. 준비 질문 --------------------------------------------------------------------------------


@pytest.mark.parametrize("key,kind,reserved", [
    ("destination", "destination", "none"),
    ("arrive_by", "condition_value", "unlimited"),
    ("return_by", "condition_value", "unlimited"),
    ("companions", "condition_value", "skip"),
    ("mood", "condition_value", "skip"),
])
def test_ask_route_fixed_response(key, kind, reserved):
    response = client.post("/v1/trips/trip-x/ask", json={"request_id": "ask-" + key, "key": key})
    assert response.status_code == 200, response.text
    assert "question" not in response.json()
    result = s.AskResult.model_validate(response.json())
    question = result.reply.pending_question
    assert question.kind == kind and question.question_id == "prep:trip-x:" + key
    assert question.condition_key == (None if key == "destination" else key)
    assert reserved in [c.value for c in question.choices]
    assert result.reply.text


def test_ask_without_key_starts_over():
    response = client.post("/v1/trips/trip-x/ask", json={"request_id": "ask-all"})
    assert response.status_code == 200, response.text
    question = s.AskResult.model_validate(response.json()).reply.pending_question
    assert question.kind == "destination" and question.question_id == "prep:trip-x:destination"
    assert s.AskRequest(request_id="r").key is None
    with pytest.raises(ValidationError):
        s.AskResult(question=question, reply=s.TurnReply(template_id="t", text="x"))  # question 칸은 없다


def test_ask_rejects_unknown_key():
    assert client.post("/v1/trips/t/ask", json={"request_id": "r", "key": "budget"}).status_code == 422


def test_revise_and_depart_routes_fixed_response():
    response = client.post("/v1/proposals/p-1/revise", json={"request_id": "rv", "base_version": 0, "op": "reorder"})
    assert response.status_code == 200, response.text
    assert s.ProposalResult.model_validate(response.json()).proposal.status == "open"
    assert client.post("/v1/proposals/p-1/revise", json={"request_id": "rv", "base_version": 0,
                                                          "op": "swap"}).status_code == 422
    response = client.post("/v1/trips/trip-x/depart", json={"request_id": "dp"})
    assert response.status_code == 200, response.text
    trip = s.Trip.model_validate(response.json())
    assert trip.id == "trip-x" and trip.progress is not None


# --- 12. LLM 스키마 ------------------------------------------------------------------------------


def test_llm_schema_has_24_intents_and_catalog_enum():
    """③″(5갈래): 의도 24개가 갈래 type에 한 번씩. 합친 갈래의 정해진 값 칸은 그 갈래의 모든 의도가 쓰지 않으므로
    "unspecified"가 붙는다(그 의도의 필수 칸에 unspecified가 오면 llm_missing_required)."""
    schema = llm_schema()
    branches = {}
    for b in schema["properties"]["intent"]["anyOf"]:
        node = b["properties"]["type"]
        for name in node.get("enum") or [node["const"]]:
            branches[name] = b
    assert len(branches) == 24 and len(schema["properties"]["intent"]["anyOf"]) == 5
    action = branches["ui_action"]["properties"]["slots"]["properties"]["action"]
    assert action["enum"] == list(typing.get_args(s.UiAction)) + ["unspecified"]
    op = branches["edit_plan"]["properties"]["slots"]["properties"]["op"]
    assert op["enum"] == ["reorder", "add_stop", "remove_stop", "unspecified"]
    numbers = branches["edit_plan"]["properties"]["slots"]["properties"]["numbers"]
    assert numbers["items"] == {"type": "integer"}  # 번호는 공용 칸 numbers(정수 목록)
    assert branches["depart"]["properties"]["slots"]["properties"] == {}
    names = branches["select_candidate"]["properties"]["slots"]["properties"]["names"]
    assert names == {"type": "array", "items": {"type": "string"}, "description": names["description"]}
    modes = branches["set_mode"]["properties"]["slots"]["properties"]["mode"]["enum"]
    assert modes == ["travel", "care", "daily", "content", "thinq", "unspecified"]


@pytest.mark.parametrize("intent,slots", [
    (I.UI_ACTION, {"action": "search_places", "text": "첨성대"}),
    (I.UI_ACTION, {"action": "pause_guidance"}),
    (I.EDIT_PLAN, {"op": "add_stop", "place": "황리단길", "rank": 2}),
    (I.EDIT_PLAN, {"op": "reorder"}),
    (I.DEPART, {}),
    (I.SELECT_CANDIDATE, {"names": ["첨성대"]}),
    (I.SELECT_CANDIDATE, {"ranks": [2]}),
    (I.SET_MODE, {"mode": "thinq"}),
])
def test_llm_round_trip_for_new_shapes(intent, slots):
    data = json.loads(json.dumps(to_llm_output(intent, slots)))
    assert parse_llm_output(data) == (intent, slots, "clear")


def test_llm_rejects_both_or_neither_for_select_and_bad_rank():
    from nlu.llm_schema import LlmSlotError
    base = to_llm_output(I.SELECT_CANDIDATE, {"ranks": [1]})
    base["intent"]["slots"]["names"] = ["첨성대"]
    with pytest.raises(LlmSlotError):
        parse_llm_output(base)
    base["intent"]["slots"].update(numbers=[], names=[])  # ranks는 공용 칸 numbers
    with pytest.raises(LlmSlotError):
        parse_llm_output(base)
    bad = to_llm_output(I.EDIT_PLAN, {"op": "remove_stop"})
    bad["intent"]["slots"]["numbers"] = [2, 3]  # rank는 값 하나
    with pytest.raises(LlmSlotError):
        parse_llm_output(bad)


def test_prompt_describes_new_intents_and_modes():
    for word in ("ui_action", "edit_plan", "depart", "content", "thinq", "names", *s.UI_ACTIONS):
        assert word in SYSTEM_PROMPT, word


def test_llm_condition_keys_include_mood_and_saved_places():
    from nlu.llm_schema import CONDITION_KEYS
    assert {"mood", "saved_places"} <= set(CONDITION_KEYS) <= set(s.KNOWN_CONDITION_KEYS) | {"other"}
    for word in ("mood(", "saved_places(", "include", "exclude", "nearby"):
        assert word in SYSTEM_PROMPT, word


@pytest.mark.parametrize("key,value", [("mood", "휴식"), ("saved_places", "exclude"), ("saved_places", "include")])
def test_llm_round_trip_for_new_condition_keys(key, value):
    slots = {"conditions": [{"key": key, "value": value}]}
    data = json.loads(json.dumps(to_llm_output(I.RECOMMEND, slots)))
    intent, parsed, _ = parse_llm_output(data)
    assert intent == I.RECOMMEND and parsed["conditions"][0]["key"] == key
    assert parsed["conditions"][0]["value"] == value
