"""지역 먼저 묻기(216곳 지역 파일, app/prep.py REGION_KEY, 주인 결정 2026-12-21).

region_first 표시가 있는 지역 파일(places216)에서만 첫 준비 질문이 "어느 지역으로 가세요?"(목적지 질문)다.
- 보기는 "정해진 곳 없어요"(none)와 지역 이름 전부다. 보기 버튼(터치 턴 choice)과 말("경주", "경주 가자")이 같은 목적지
  저장 길(pipeline._destination)을 타서 원장 값이 같다.
- 지역으로 답하면 도착 시각을 묻지 않고 동행 → 분위기 → 귀가 시각을 잇고, 마지막 답 뒤 바로 추천한다.
  추천의 찜은 그 지역 것만 남는다(travel/region_first.py saved_in).
- 표시가 없는 지역 파일(시연 기본·spec)은 예전 순서(동행부터) 그대로다(test_prep_voice·test_spec_flow가 지킨다).
"""

import pytest
from fastapi.testclient import TestClient

from app import main, prep, scenario
from test_ask_questions import ask, press
from test_destination_voice import Voice, stored, waiting
from travel import region_first
from travel.providers import fixture

pytestmark = pytest.mark.pipeline

PLACES216 = "places216.json"


@pytest.fixture
def http(monkeypatch):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as client:
        yield client


def raw():
    import json
    return json.loads((fixture.FIXTURE_DIR / PLACES216).read_text(encoding="utf-8"))


def at_region(http):
    voice = Voice(http)
    reply = voice.start()
    assert (reply.template_id, reply.text) == ("ack.start_travel.region", "어느 지역으로 가세요?")
    assert reply.pending_question.kind == "destination"
    assert waiting(voice).question_id == "prep:%s:destination" % voice.trip_id
    return voice


def destination_of(voice):
    return stored(voice)[1]["destination"][0]


def saved_ids(listed):
    saved = set(raw()["saved"])
    return [c["place_id"] for c in listed["candidates"] if c["place_id"] in saved]


def test_region_names_are_the_destination_names_of_the_file():
    names = region_first.parse("x", raw()).names
    assert list(names) == list(raw()["destinations"]) and len(names) == 36
    assert names["경주"] == next(c["course_id"] for c in raw()["courses"] if c["region"] == "경주")


def test_voice_start_asks_the_region_first_with_every_region_as_a_choice(http):
    voice = at_region(http)
    choices = [(c["value"], c["label"]) for c in prep.question(voice.trip_id, "destination").model_dump()["choices"]]
    assert choices[0] == ("none", "정해진 곳 없어요")
    assert choices[1:] == [(name, name) for name in raw()["destinations"]]
    assert [(c.value, c.label) for c in waiting(voice).choices] == choices


@pytest.mark.parametrize("said", ["경주", "경주 가자", "경주요"])
def test_region_answer_asks_companions_instead_of_the_arrival_time(http, said):
    voice = at_region(http)
    reply = voice.say(said)
    assert (reply.template_id, reply.text) == ("dest.set.ask_companions", "경주, 목적지로 저장했어요. 누구와 함께 가세요?")
    assert reply.pending_question.condition_key == "companions"
    assert waiting(voice).question_id == "prep:%s:companions" % voice.trip_id
    assert destination_of(voice)["name"] == "경주"
    assert "arrive_by" not in stored(voice)[1]


def test_region_button_stores_what_the_voice_answer_stores(http):
    spoken = at_region(http)
    spoken.say("경주")
    touched = at_region(http)
    reply = press(touched, "경주", waiting(touched).question_id)
    assert (reply.template_id, reply.pending_question.condition_key) == ("dest.set.ask_companions", "companions")
    assert destination_of(touched) == destination_of(spoken)
    assert stored(touched)[0] == stored(spoken)[0]


def test_no_region_goes_on_with_companions_and_stores_nothing(http):
    voice = at_region(http)
    before = stored(voice)
    reply = press(voice, "none", waiting(voice).question_id)
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.no_destination.ask_companions",
                                                                         "companions")
    assert stored(voice) == before


def test_full_flow_recommends_only_the_saved_places_of_the_chosen_region(http):
    voice = at_region(http)
    voice.say("경주")
    assert voice.say("혼자").template_id == "prep.set.ask_mood"
    assert voice.say("여유롭게").template_id == "prep.set.ask_return_by"
    reply = voice.say("여섯 시까지 돌아와야 해")
    assert reply.template_id.startswith("rec."), reply.template_id
    assert reply.pending_question is None and waiting(voice) is None
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    gyeongju = {p["place_id"] for p in raw()["places"] if p["provenance"]["region"] == "경주"}
    assert saved_ids(listed) and set(saved_ids(listed)) <= gyeongju


def test_start_over_asks_the_region_again_and_one_key_asks_only_that(http):
    voice = at_region(http)
    voice.say("경주")
    again = ask(voice).json()["reply"]
    assert again["text"] == "어느 지역으로 가세요?"
    assert again["pending_question"]["question_id"] == "prep:%s:destination:again" % voice.trip_id
    one = ask(voice, "companions").json()["reply"]["pending_question"]
    assert one["condition_key"] == "companions"


def test_known_answers_are_skipped_after_the_region(http):
    voice = at_region(http)
    voice.http.patch("/v1/trips/%s/conditions" % voice.trip_id, json={
        "request_id": "rq-known-1", "base_version": voice.ledger()["version"], "remove": [],
        "set": [{"key": "companions", "value": "solo", "scope": "trip", "source": "touch"}]}).raise_for_status()
    reply = voice.say("경주")
    assert (reply.template_id, reply.pending_question.condition_key) == ("dest.set.ask_mood", "mood")


@pytest.fixture
def no_profile(monkeypatch):
    monkeypatch.delenv(prep.REGION_QUESTION_ENV, raising=False)
    monkeypatch.setattr(scenario, "_active_overlays", {})


def test_order_and_text_are_unchanged_without_the_region_flag(monkeypatch, no_profile):
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16.json")
    assert prep.order() == prep.ORDER and prep.text("destination") == "어디로 가세요?"
    assert [c.value for c in prep.question("t1", "destination").choices] == ["none"]
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    assert prep.order() == ("destination",) + prep.ORDER and prep.text("destination") == "어느 지역으로 가세요?"


def test_switch_turns_it_on_or_off_and_the_unified_profile_keeps_script_01(monkeypatch, no_profile):
    """비우면 216곳 시연은 켜고 통합 프로필(덧씌우기가 있는 서버)은 끈다. on|off가 둘 다 이긴다. 표시 없는 파일은 늘 끔."""
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    assert prep.region_mode()
    monkeypatch.setattr(scenario, "_active_overlays", {"/spec": {"TRAVEL_FIXTURE": "demo16-spec.json"}})
    assert not prep.region_mode() and prep.order() == prep.ORDER
    monkeypatch.setenv(prep.REGION_QUESTION_ENV, "on")
    assert prep.region_mode()
    monkeypatch.setattr(scenario, "_active_overlays", {})
    monkeypatch.setenv(prep.REGION_QUESTION_ENV, "off")
    assert not prep.region_mode() and prep.text("destination") == "어디로 가세요?"
    monkeypatch.setenv(prep.REGION_QUESTION_ENV, "on")
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16.json")
    assert not prep.region_mode()


@pytest.mark.parametrize("said", ["끝내자", "이제 끝내자"])
def test_end_words_are_not_read_as_a_region(http, said):
    voice = at_region(http)
    reply = voice.say(said)
    assert reply.template_id not in ("dest.set.ask_companions", "dest.not_found"), reply.template_id
    assert "destination" not in stored(voice)[1]
