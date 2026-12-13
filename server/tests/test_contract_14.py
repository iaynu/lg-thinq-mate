"""계약 1.4 모양 검증: 새 의도·슬롯 모델, 질문 보기, choice 조건, 모드, 목적지, arrive_by, 후보 출처.
동작 연결(세션 상태·모드 검사·질문 답·목적지 확정)은 후속 PR이라 여기서는 모델과 고정 응답만 본다."""

import json
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

import schemas as s
from app.main import app

I = s.IntentType
NOW = "2026-12-12T09:00:00+09:00"
client = TestClient(app)


def turn(**extra):
    return {"id": "t1", "session_id": "s1", "request_id": "r1", "input_mode": "touch", "barge_in": False, **extra}


# --- 의도·슬롯 ----------------------------------------------------------------


def test_three_new_intents():
    assert len(I) == 21
    assert {I.SET_MODE.value, I.ASK_STATUS.value, I.ANSWER.value} == {"set_mode", "ask_status", "answer"}


def test_every_intent_has_a_slot_model():
    assert set(s.SLOT_MODELS) == set(I)


@pytest.mark.parametrize("type_,slots", [
    (I.SET_MODE, {"mode": "daily"}),
    (I.ASK_STATUS, {"what": "conditions"}),
    (I.ANSWER, {"value": "keep"}),
    (I.START_TRAVEL, {}),
    (I.START_TRAVEL, {"place": "양평", "conditions": [{"key": "arrive_by", "value": "15:00"}]}),
    (I.SET_DESTINATION, {"place": "양평", "area": "on_route"}),
    (I.SET_DESTINATION, {"place": "양평", "conditions": [{"key": "arrive_by", "value": "15:00"}]}),
    (I.FORGET, {"target": "saved_place"}),
    (I.SET_MARGIN, {"margin": "more", "amount": 20, "key": "arrive_by"}),
    # 지금 규칙 계층·골든셋이 내는 모양
    (I.SET_MARGIN, {"margin": "none"}),
    (I.SET_CONDITION, {"conditions": [{"key": "parking", "value": "주차", "unlimited": True}]}),
    (I.SET_CONDITION, {"conditions": [{"key": "place_type", "value": "공원", "replaces": "전시"}]}),
    (I.SET_CONDITION, {"conditions": [{"key": "parking", "remove": True}]}),
    (I.RECOMMEND, {}),
    (I.SELECT_CANDIDATE, {"ranks": [2]}),
    (I.APPROVE, {"proposal_id": "pr-1"}),
    (I.REJECT, {}),
    (I.REVERT, {"which": "previous"}),
    (I.MORE_DETAILS, {"what": "rest"}),
    (I.REMEMBER, {"content": "주차 편한 곳", "scope": "long_term"}),
    (I.FORGET, {"content": "그거"}),
    (I.FIND_SIMILAR, {"place": "거기", "keep_attrs": ["분위기"]}),
    (I.REQUEST_REST, {"place": "휴게소", "duration": "잠깐"}),
    (I.END_TRIP, {}),
    (I.UNKNOWN, {}),
])
def test_valid_slots(type_, slots):
    s.validate_slots(s.Intent(type=type_, slots=slots, confidence=1.0))


@pytest.mark.parametrize("type_,slots", [
    (I.SET_MODE, {}),                                    # mode 필수
    (I.SET_MODE, {"mode": "sleep"}),
    (I.ASK_STATUS, {"what": "weather"}),
    (I.ANSWER, {}),                                      # value 필수
    (I.SET_DESTINATION, {"area": "on_route"}),            # place 필수
    (I.SET_DESTINATION, {"place": "양평", "mode": "at"}),  # 1.3의 mode는 area로 바뀌었다
    (I.FORGET, {"target": "everything"}),
    (I.SET_MARGIN, {"margin": "more", "key": "max_distance"}),
    (I.SELECT_CANDIDATE, {}),
    (I.SELECT_CANDIDATE, {"ranks": []}),                  # 1개 이상
    (I.SELECT_CANDIDATE, {"ranks": [0]}),                 # 각 1 이상
    (I.SET_MARGIN, {"margin": "more", "amount": -5}),     # 0 이상
    (I.SET_DESTINATION, {"place": "양평", "area": "at"}),
    (I.END_TRIP, {"proposal_id": "pr-1"}),
    (I.SET_CONDITION, {"conditions": [{"value": "공원"}]}),  # key 필수
])
def test_invalid_slots(type_, slots):
    with pytest.raises(ValidationError):
        s.validate_slots(s.Intent(type=type_, slots=slots, confidence=1.0))


def test_intent_slots_declaration_is_unchanged():
    # 슬롯 모양이 틀려도 Intent 자체는 받는다(검증은 validate_slots로 따로 한다)
    assert s.Intent(type=I.SET_MODE, slots={"anything": 1}, confidence=0.5).slots == {"anything": 1}


# --- 질문 ---------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["place_confirm", "rating", "mode_switch", "destination", "condition_value"])
def test_new_question_kinds(kind):
    assert s.PendingQuestion(question_id=kind + ":x", kind=kind).choices == []


def test_question_choices_target_and_condition_key():
    q = s.PendingQuestion(
        question_id="mode_switch:trip-1", kind="mode_switch", target_id="trip-1",
        choices=[{"value": "keep", "label": "유지"}, {"value": "end", "label": "종료"}],
    )
    assert [c.value for c in q.choices] == ["keep", "end"] and q.target_id == "trip-1"
    assert s.PendingQuestion(question_id="q", kind="condition_value", condition_key="arrive_by").condition_key == "arrive_by"
    with pytest.raises(ValidationError):
        s.QuestionChoice(value="keep")  # label 필수
    with pytest.raises(ValidationError):
        s.PendingQuestion(question_id="q", kind="unknown_kind")


def test_old_question_still_valid():
    q = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id="pr-1")
    assert q.choices == [] and q.target_id is None and q.condition_key is None


# --- 터치 턴의 choice ----------------------------------------------------------


def test_choice_with_touch_and_question_id():
    t = s.TurnCreate(**turn(choice="keep", observed={"question_id": "mode_switch:trip-1"}))
    assert t.choice == "keep" and t.observed.question_id == "mode_switch:trip-1"


@pytest.mark.parametrize("extra", [
    {"choice": "keep"},                                                          # question_id 없음
    {"choice": "keep", "observed": {"question_id": ""}},                          # 빈 question_id
    {"choice": "keep", "input_mode": "voice", "observed": {"question_id": "q"}},  # 터치가 아님
    {"choice": "keep", "input_mode": "text", "observed": {"question_id": "q"}},
    {"choice": "", "observed": {"question_id": "q"}},                            # 빈 choice
])
def test_choice_needs_touch_and_question_id(extra):
    with pytest.raises(ValidationError):
        s.TurnCreate(**turn(**extra))


def test_choice_rejected_over_http_as_validation_error():
    response = client.post("/v1/turns", json=turn(choice="keep"))
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_question_id_without_choice_is_fine():
    assert s.TurnCreate(**turn(input_mode="voice", observed={"question_id": "q"})).choice is None


# --- 모드 ---------------------------------------------------------------------


def test_session_state_mode_is_required():
    state = s.SessionState(session_id="s1", mode=s.DEFAULT_MODE, mode_version=0, updated_at=NOW)
    assert state.mode == "daily" and state.active_trip_id is None
    with pytest.raises(ValidationError):
        s.SessionState(session_id="s1", mode_version=0, updated_at=NOW)  # 기본값 없음: 서버가 채운다
    with pytest.raises(ValidationError):
        s.SessionState(session_id="s1", mode="sleep", mode_version=0, updated_at=NOW)


def test_mode_change_and_result():
    assert s.ModeChange(request_id="r", mode="care").mode == "care"
    with pytest.raises(ValidationError):
        s.ModeChange(mode="care")  # request_id 필수
    result = s.ModeChangeResult(session={"session_id": "s1", "mode": "daily", "mode_version": 2, "updated_at": NOW})
    assert result.trip is None and result.question is None and result.replayed is False


def test_mode_changed_event():
    event = TypeAdapter(s.WsEvent).validate_python({
        "type": "mode.changed", "session_id": "s1", "seq": 1,
        "data": {"session": {"session_id": "s1", "mode": "daily", "mode_version": 2, "updated_at": NOW},
                 "previous_mode": "travel",
                 "announce": {"template_id": "ask.mode_switch", "text": "진행 중인 여행은 그대로 둘까요?",
                              "pending_question": {"question_id": "mode_switch:trip-1", "kind": "mode_switch"}}},
    })
    assert isinstance(event, s.ModeChangedEvent) and event.data.announce.pending_question.kind == "mode_switch"


def test_understand_context_mode_defaults_to_travel():
    assert s.UnderstandContext(session_id="s1").mode == "travel"
    assert s.UnderstandContext(session_id="s1", mode="care").mode == "care"


# --- 목적지 ---------------------------------------------------------------------


def test_destination_requires_place_name_and_area():
    d = s.Destination(place_id="kakao:1", name="양평역", area="both", query="양평")
    assert d.lat is None and d.lng is None and d.query == "양평"
    assert s.Destination(place_id="kakao:1", name="양평역", area="on_route").query is None
    with pytest.raises(ValidationError):
        s.Destination(place_id="kakao:1", name="양평역")  # area 필수
    with pytest.raises(ValidationError):
        s.Destination(place_id="kakao:1", name="양평역", area="anywhere")
    with pytest.raises(ValidationError):
        s.Destination(place_id="kakao:1", name="양평역", area="both", search_area="양평")  # 없어진 이름


def test_area_values_match_between_voice_and_button():
    slot = s.SetDestinationSlots.model_fields["area"].annotation
    assert s.DestinationSet.model_fields["area"].annotation is s.DestinationArea
    assert s.Destination.model_fields["area"].annotation is s.DestinationArea
    assert slot == Optional[s.DestinationArea]


@pytest.mark.parametrize("extra", [{"query": "양평"}, {"place_id": "kakao:1"}])
def test_destination_set_takes_one_of_query_or_place(extra):
    body = s.DestinationSet(request_id="r", base_version=1, **extra)
    assert body.set == [] and body.area == "both"


@pytest.mark.parametrize("extra", [{}, {"query": "양평", "place_id": "kakao:1"}])
def test_destination_set_rejects_none_or_both(extra):
    with pytest.raises(ValidationError):
        s.DestinationSet(request_id="r", base_version=1, **extra)


def test_destination_set_carries_conditions():
    body = s.DestinationSet(request_id="r", base_version=1, query="양평", set=[
        {"key": "arrive_by", "value": "15:00", "scope": "trip", "source": "touch", "margin_min": 10}])
    assert body.set[0].key == "arrive_by"


def test_destination_result():
    ledger = {"trip_id": "tr", "version": 2, "conditions": []}
    assert s.DestinationResult(status="not_found", ledger=ledger).destination is None
    with pytest.raises(ValidationError):
        s.DestinationResult(status="maybe", ledger=ledger)


# --- 조건 키 arrive_by ------------------------------------------------------------


def test_arrive_by_is_a_known_time_key():
    assert "arrive_by" in s.KNOWN_CONDITION_KEYS and s.TIME_CONDITION_KEYS == ("return_by", "arrive_by")
    c = s.TripCondition(key="arrive_by", value="15:00", scope="trip", source="utterance", margin_min=10,
                        updated_at=NOW, version=1)
    assert c.margin_min == 10
    assert "arrive_by" in s.TripCondition.model_fields["margin_min"].description


# --- 후보 출처 ---------------------------------------------------------------------


CANDIDATE = {
    "id": "c1", "list_version": 1, "place_id": "kakao:123", "rank": 1, "origin": "destination_area",
    "checks": [], "taste": {"score": 0.5, "reasons": []},
}


def test_old_candidate_still_valid():
    c = s.Candidate(**CANDIDATE)
    assert c.place is None and c.travel_min is None and c.detour_min is None and c.area is None


def test_candidate_new_fields():
    c = s.Candidate(**CANDIDATE, place={"name": "두물머리", "data_source": "kto", "as_of": "2026-11-30"},
                    travel_min=40, detour_min=8, area="on_route")
    assert c.place.data_source == "kto" and str(c.place.as_of) == "2026-11-30"
    with pytest.raises(ValidationError):
        s.Candidate(**CANDIDATE, area="somewhere")
    with pytest.raises(ValidationError):
        s.PlaceSummary(name="x", data_source="naver")
    with pytest.raises(ValidationError):
        s.PlaceSummary(data_source="kakao")  # name 필수


@pytest.mark.parametrize("place_id,provider", [
    ("kakao:123", "kakao"), ("kto:456", "kto"), ("stub-place-1", None), ("", None),
])
def test_place_id_provider(place_id, provider):
    assert s.place_id_provider(place_id) == provider


# --- 고정 응답 경로 -------------------------------------------------------------------


def mode_change(mode):
    return s.ModeChangeResult.model_validate(
        client.put("/v1/sessions/s9/mode", json={"request_id": "r", "mode": mode}).json())


def test_fixed_session_routes():
    assert client.get("/v1/sessions/s9").json()["session_id"] == "s9"


@pytest.mark.parametrize("mode", ["care", "daily"])
def test_fixed_mode_change_out_of_travel_asks_mode_switch(mode):
    result = mode_change(mode)
    assert result.session.session_id == "s9" and result.session.mode == mode
    assert result.trip.id == "trip-stub-1"
    q = result.question
    assert (q.kind, q.question_id, q.target_id) == ("mode_switch", "mode_switch:trip-stub-1", "trip-stub-1")
    assert [c.value for c in q.choices] == ["keep", "end"]


def test_fixed_mode_change_to_travel_has_no_question():
    result = mode_change("travel")
    assert result.trip.id == "trip-stub-1" and result.question is None


def test_fixed_destination_values_are_destination_objects():
    """고정 원장·WS 녹화의 destination 값이 Destination 모양이다(고정 응답끼리 어긋나지 않게)."""
    from app import ws
    from app.fixtures import load
    ledger = load("ledger", s.ConditionLedger)
    [value] = [c.value for c in ledger.conditions if c.key == "destination"]
    assert s.Destination.model_validate(value) == load("destination", s.Destination)
    lines = (ws.FIXTURES_DIR / "ws" / "demo02.jsonl").read_text(encoding="utf-8").splitlines()
    recorded = [c["value"] for line in lines for c in json.loads(line).get("data", {}).get("ledger", {}).get(
        "conditions", []) if c["key"] == "destination"]
    assert recorded and all(s.Destination.model_validate(v) for v in recorded)


def test_destination_route_checks_one_of(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "1")  # stub M5는 받은 말로 예시 1곳을 낸다
    trip = client.post("/v1/trips", json={"request_id": "c14-trip", "session_id": "c14-destination"}).json()
    url = "/v1/trips/%s/destination" % trip["id"]
    ok = client.post(url, json={"request_id": "c14-place", "base_version": 1, "place_id": "kakao:9"})
    picked = s.DestinationResult.model_validate(ok.json()).destination
    assert picked.place_id == "kakao:9" and picked.area == "both" and picked.query is None
    said = client.post(url, json={"request_id": "c14-query", "base_version": 2, "query": "양평",
                                  "area": "near_destination"})
    destination = s.DestinationResult.model_validate(said.json()).destination
    assert (destination.query, destination.area) == ("양평", "near_destination")
    both = client.post(url, json={"request_id": "c14-both", "base_version": 3, "query": "양평", "place_id": "kakao:9"})
    assert both.status_code == 422 and both.json()["code"] == "VALIDATION_ERROR"
