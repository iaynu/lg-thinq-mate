"""⑧ 주행: 출발(depart)과 근처 제안(nearby). 버튼(REST)과 말이 같은 코어 동작을 쓴다.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다."""

import pytest

import schemas as s
from app import main
from test_mvp_demo import Demo
from test_mvp_flow import (confirmed_outdoor_course, demo_server, events, http, inject,  # noqa: F401
                           itinerary_version, open_proposals, proposals)
from travel.context import contexts

RAIN = {"start": "10:00", "end": "16:00", "prob": 90}


def depart(demo, request_id=None, **body):
    return demo.http.post("/v1/trips/%s/depart" % demo.trip_id,
                          json={"request_id": request_id or "dp-%d" % len(body) + demo.session, **body})


def stored(demo):
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        return record.trip, record.itineraries[record.trip.itinerary_version]


def test_two_departs_walk_a_two_stop_course_to_the_home_leg(http):
    demo = confirmed_outdoor_course(http)
    ids = [x.place_id for x in stored(demo)[1].stops]
    assert len(ids) == 2 and itinerary_version(demo) == 1

    first = depart(demo, "dp-1", base_version=1)
    assert first.status_code == 200, first.text
    trip = s.Trip.model_validate(first.json())
    assert (trip.progress.stop_index, trip.progress.at_stop) == (1, False) and trip.itinerary_version == 1
    assert [x.visited for x in stored(demo)[1].stops] == [True, False]
    assert contexts.get(demo.trip_id).visited_ids == (ids[0],)

    second = s.Trip.model_validate(depart(demo, "dp-2").json())
    assert second.progress.stop_index == 2 and second.itinerary_version == 1  # 귀가 구간
    assert [x.visited for x in stored(demo)[1].stops] == [True, True]
    assert contexts.get(demo.trip_id).visited_ids == tuple(ids)
    assert len(events(demo, "situation.detected")) == 0

    nothing = depart(demo, "dp-3")
    assert (nothing.status_code, nothing.json()["code"]) == (409, "INVALID_STATE")
    assert stored(demo)[0].progress.stop_index == 2


def test_same_request_gives_the_same_result_and_moves_once(http):
    demo = confirmed_outdoor_course(http)
    first, again = depart(demo, "dp-same"), depart(demo, "dp-same")
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    assert stored(demo)[0].progress.stop_index == 1


def test_without_a_confirmed_course_or_with_a_stale_version(http):
    empty = Demo(http)
    response = depart(empty, "dp-empty")
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    demo = confirmed_outdoor_course(http)
    response = depart(demo, "dp-stale", base_version=7)
    assert response.status_code == 409 and response.json()["code"] == "STALE_VERSION"
    assert stored(demo)[0].progress is None or stored(demo)[0].progress.stop_index == 0


def test_a_visited_place_is_not_inserted_again(http):
    demo = confirmed_outdoor_course(http)
    depart(demo, "dp-1")
    gallery = stored(demo)[1].stops[0].place_id
    assert inject(demo, "rain", RAIN).status_code == 200
    for proposal in open_proposals(demo):
        assert [x.place_id for x in proposal.proposed.stops].count(gallery) <= 1
        assert [x.visited for x in proposal.proposed.stops][0] is True


@pytest.mark.parametrize("decision, version", [("approve", 2), ("reject", 1)])
def test_nearby_opens_a_proposal_with_trigger_nearby(http, decision, version):
    demo = confirmed_outdoor_course(http)
    response = inject(demo, "nearby", {})
    assert response.status_code == 200, response.text
    [proposal] = open_proposals(demo)
    assert proposal.trigger == "nearby" and itinerary_version(demo) == 1
    assert "fx-bakery" in [x.place_id for x in proposal.proposed.stops]
    demo.post("/v1/proposals/%s/decision" % proposal.id, base_version=1, decision=decision, input_mode="touch")
    assert itinerary_version(demo) == version


def test_nearby_without_a_saved_place_left_opens_nothing(http):
    demo = confirmed_outdoor_course(http)
    inject(demo, "nearby", {"place_id": "fx-bakery"})
    [first] = open_proposals(demo)
    demo.post("/v1/proposals/%s/decision" % first.id, base_version=1, decision="approve", input_mode="touch")
    assert inject(demo, "nearby", {}).status_code == 200
    assert open_proposals(demo) == []


@pytest.mark.pipeline
def test_voice_depart_and_visit_use_the_same_operations(http):
    demo = confirmed_outdoor_course(http)
    assert demo.say("다음 목적지로 가자").template_id == "ack.depart"
    assert stored(demo)[0].progress.stop_index == 1

    inject(demo, "nearby", {})
    [proposal] = open_proposals(demo)
    heard = demo.say("들렀다 가자", proposal_id=proposal.id)
    assert heard.pending_question is not None and demo.proposal_status(proposal.id) == "open"  # 확인 질문 한 번
    assert demo.say("응", proposal_id=proposal.id).template_id == "ack.approved"
    assert demo.proposal_status(proposal.id) == "approved" and itinerary_version(demo) == 2


@pytest.mark.pipeline
def test_voice_later_rejects_the_nearby_proposal(http):
    demo = confirmed_outdoor_course(http)
    inject(demo, "nearby", {})
    [proposal] = open_proposals(demo)
    demo.say("다음에 갈게", proposal_id=proposal.id)
    demo.say("응", proposal_id=proposal.id)
    assert demo.proposal_status(proposal.id) == "rejected" and itinerary_version(demo) == 1


@pytest.mark.pipeline
def test_visit_phrase_does_not_approve_a_user_draft(http):
    demo = Demo(http)
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    draft = demo.draft([listed["candidates"][0]["id"]], listed["list_version"])
    demo.say("들렀다 가자", proposal_id=draft["id"])
    assert demo.proposal_status(draft["id"]) == "open"
    assert itinerary_version(demo) == 0


# --- 출발 기준 0.9(주인 결정 2026-12-16): LLM의 depart는 실행하지 않는다 ---------------------------------------


def llm_depart(monkeypatch, certainty):
    """규칙이 못 읽은 말을 LLM이 depart로 읽었다(실제 호출 없음)."""
    import importlib

    from nlu.llm_types import LlmIntent

    async def fake(text, ctx, *args):
        return LlmIntent(type=s.IntentType.DEPART, slots={}, certainty=certainty)

    monkeypatch.setattr(importlib.import_module("nlu.understand"), "understand_llm", fake)


def test_depart_threshold_is_the_approve_and_end_threshold():
    from app.pipeline import MIN_CONFIDENCE_DEPART, MIN_CONFIDENCE_END, min_confidence
    assert MIN_CONFIDENCE_DEPART == MIN_CONFIDENCE_END == min_confidence(s.IntentType.APPROVE) == 0.9
    assert min_confidence(s.IntentType.DEPART) == 0.9


@pytest.mark.pipeline
@pytest.mark.parametrize("certainty", ["clear", "likely", "unsure"])
def test_llm_depart_is_not_run_and_asks_again(http, monkeypatch, certainty):
    demo = confirmed_outdoor_course(http)
    llm_depart(monkeypatch, certainty)
    heard = demo.say("슬슬 움직여 볼까")  # 규칙 목록에 없는 말
    assert heard.template_id == "clarify.unknown" and heard.pending_question is None
    trip = stored(demo)[0]
    assert trip.progress is None or trip.progress.stop_index == 0
    assert [x.visited for x in stored(demo)[1].stops] == [False, False]


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["출발해", "다음 목적지로 가자"])
def test_rule_depart_still_runs_even_with_llm_patched(http, monkeypatch, text):
    demo = confirmed_outdoor_course(http)
    llm_depart(monkeypatch, "clear")  # 규칙이 먼저 읽으므로 부르지 않는다
    assert demo.say(text).template_id == "ack.depart"
    assert stored(demo)[0].progress.stop_index == 1


def test_button_depart_is_not_affected(http):
    demo = confirmed_outdoor_course(http)
    assert depart(demo, "dp-button").status_code == 200
    assert stored(demo)[0].progress.stop_index == 1
