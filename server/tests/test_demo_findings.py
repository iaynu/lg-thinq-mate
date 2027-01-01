"""시연 검증에서 나온 네 가지. STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, 양평 fixture), LLM 키 없음."""

import asyncio

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
from app import main
from app.approval import resolve_decision_target
from app.errors import ApiError
from test_mvp_demo import MORNING, Demo, new_id
from test_mvp_flow import RAIN, confirmed_outdoor_course, inject, open_proposals, recommended
from travel.context import contexts
from travel.providers import FixtureProviders
from travel.providers.fixture import FIXTURE_DIR


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def rain_proposal(http):
    """실내 전시관 + 야외 산책로를 확정한 뒤 비를 넣어 변경안 1개가 열린 여행."""
    demo = confirmed_outdoor_course(http)
    assert inject(demo).status_code == 200
    [proposal] = open_proposals(demo)
    return demo, proposal


def version(demo):
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id).trip.itinerary_version


# --- 1. 말로 거절 -------------------------------------------------------------------


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["아니", "싫어"])
def test_no_rejects_the_only_open_proposal_the_user_is_seeing(http, text):
    demo, proposal = rain_proposal(http)
    assert demo.say(text, proposal_id=proposal.id).template_id == "ack.rejected"
    assert demo.proposal_status(proposal.id) == "rejected" and version(demo) == 1


@pytest.mark.pipeline
@pytest.mark.parametrize("observed", [{}, {"proposal_id": "proposal-other"}])
def test_no_without_seeing_that_proposal_asks_again(http, observed):
    demo, proposal = rain_proposal(http)
    assert demo.say("아니", **observed).template_id == "clarify.no_question"
    assert demo.proposal_status(proposal.id) == "open"


@pytest.mark.pipeline
def test_no_with_two_open_proposals_asks_again(http):
    demo, proposal = rain_proposal(http)
    listed = recommended(demo)
    other = demo.draft([listed["candidates"][0]["id"]], listed["list_version"])
    assert len(open_proposals(demo)) == 2
    assert demo.say("아니", proposal_id=proposal.id).template_id != "ack.rejected"
    assert [demo.proposal_status(i) for i in (proposal.id, other["id"])] == ["open", "open"]


@pytest.mark.pipeline
def test_yes_still_goes_through_the_confirm_question(http):
    demo, proposal = rain_proposal(http)
    reply = demo.say("응", proposal_id=proposal.id)
    assert reply.pending_question.question_id == "ask.confirm_course"
    assert demo.proposal_status(proposal.id) == "open" and version(demo) == 1
    assert demo.say("아니", proposal_id=proposal.id).template_id == "ack.rejected"


def decision(type_, pending=None, proposals=("p1",), seen="p1", confidence=1.0, trigger="rain"):
    opened = [s.ChangeProposal.model_construct(id=i, status="open", trigger=trigger) for i in proposals]
    intent = s.Intent(type=type_, slots={}, confidence=confidence, source="rule" if confidence >= 0.9 else "llm")
    return resolve_decision_target(intent, s.Observed(proposal_id=seen), opened, pending, False, 0.7)


def test_only_a_no_without_any_question_is_loosened():
    other = s.PendingQuestion(question_id="q", kind="more_candidates")
    assert decision(s.IntentType.REJECT) == ("approve", "p1")
    assert decision(s.IntentType.REJECT, pending=other) == ("ignore", "no_approval_question")
    assert decision(s.IntentType.REJECT, confidence=0.5)[0] != "approve"
    # 질문 없는 "아니"는 상황으로 열린 변경안에 대한 규칙 말(확신도 0.9 이상)만 거절이다(Fable 검토)
    assert decision(s.IntentType.REJECT, confidence=0.8)[0] != "approve"  # LLM이 읽은 거절(최대 0.8)
    for trigger in ("rain", "delay", "hours", "rest", "nearby"):
        assert decision(s.IntentType.REJECT, trigger=trigger) == ("approve", "p1")
    for trigger in ("user", "revert"):  # 사용자 초안·되돌리기는 예전 규칙(되묻기)
        assert decision(s.IntentType.REJECT, trigger=trigger)[0] != "approve"
    for type_ in (s.IntentType.APPROVE, s.IntentType.HOLD):
        assert decision(type_) == ("ignore", "no_approval_question")


# --- 2. 영업시간 --------------------------------------------------------------------


def hours_of(checks):
    return [(c["state"], c["reason_code"]) for c in checks if c["key"] == "hours"]


def at(monkeypatch, clock_text):
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T%s+09:00" % clock_text)


def listed_places(http, **conditions):
    demo = Demo(http)
    listed = recommended(demo, destination={"place_id": "fx-dest-양평", "name": "양평", "area": "both"}, **conditions)
    return demo, listed, {c["place_id"]: c for c in listed["candidates"]}


def test_opening_hours_are_checked_without_being_asked(http):
    demo, listed, places = listed_places(http)
    assert [c["key"] for c in demo.ledger()["conditions"]] == ["destination"]  # 원장에는 넣지 않는다
    assert all(len(hours_of(c["checks"])) == 1 for c in listed["candidates"])
    assert hours_of(places["fx-gallery"]["checks"]) == [("met", "open_during_visit")]
    assert hours_of(places["fx-museum"]["checks"]) == [("violated", "closed_today")]
    assert listed["candidates"][-1]["place_id"] == "fx-museum"  # 열린 곳보다 아래


def test_a_place_without_hours_is_unknown_not_met(http):
    demo, listed, places = listed_places(http, mood="food")  # 시장이 5곳 안에 든다
    assert hours_of(places["fx-market"]["checks"]) == [("unknown", "hours_unknown")]


@pytest.mark.parametrize("start, reason", [("16:00:00", "closes_before_departure"), ("17:30:00", "closed_at_arrival")])
def test_a_place_closing_on_us_is_a_violation(http, monkeypatch, start, reason):
    at(monkeypatch, start)
    demo, listed, places = listed_places(http)
    assert hours_of(places["fx-gallery"]["checks"]) == [("violated", reason)]
    ids = [c["place_id"] for c in listed["candidates"]]
    assert ids.index("fx-cafe") < ids.index("fx-gallery")  # 찜이어도 닫힌 곳은 열린 곳 아래
    course = demo.draft([places["fx-gallery"]["id"]], listed["list_version"])
    assert hours_of(course["proposed"]["checks"]) == [("violated", reason)]
    assert [c["key"] for c in course["violations"]] == ["hours"]


def test_hours_said_by_the_user_is_not_doubled(http):
    demo, listed, places = listed_places(http, hours="open_during_visit")
    assert all(len(hours_of(c["checks"])) == 1 for c in listed["candidates"])


def test_hours_unlimited_drops_the_default(http):
    demo = Demo(http)
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("find"), "base_version": demo.ledger()["version"],
        "set": [{"key": "hours", "value": None, "scope": "trip", "source": "touch", "stated_unlimited": True}],
    }).raise_for_status()
    listed = recommended(demo, destination={"place_id": "fx-dest-양평", "name": "양평", "area": "both"})
    assert {tuple(hours_of(c["checks"])) for c in listed["candidates"]} == {(("not_applicable", "stated_unlimited"),)}


def test_rain_does_not_swap_to_a_closed_place(http):
    demo = confirmed_outdoor_course(http)
    ctx = contexts.get(demo.trip_id)
    bakery = ctx.places["fx-bakery"]
    shut = bakery.model_copy(update={"hours": bakery.hours.model_copy(update={"value": []})})
    contexts.add_places(demo.trip_id, [shut])  # 비 대안으로 먼저 고르던 빵집이 오늘 닫혔다. 카페는 열려 있다
    # 사용자가 hours를 말하지 않은 여행이어야 한다
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("find"), "base_version": demo.ledger()["version"], "remove": ["hours"]}).raise_for_status()
    assert inject(demo).status_code == 200
    [proposal] = open_proposals(demo)
    added = [x.place_id for x in proposal.proposed.stops if x.place_id not in ("fx-gallery", "fx-riverwalk")]
    assert added and "fx-bakery" not in added and "fx-museum" not in added
    assert not [c for c in proposal.violations if c.key == "hours"]


# --- 3. 주입한 비의 출처 ------------------------------------------------------------


def test_injected_rain_is_not_shown_as_a_real_forecast(http):
    demo, back = revert_to_outdoor_in_rain(http)
    [rain] = [c for c in back["violations"] if c["key"] == "weather"]
    assert (rain["reason_code"], rain["data_source"]) == ("rain_expected", "injected")


# --- 4. 위반이 있는 확정 질문 --------------------------------------------------------


def revert_to_outdoor_in_rain(http):
    demo, proposal = rain_proposal(http)
    demo.post("/v1/proposals/%s/decision" % proposal.id, base_version=1, decision="approve", input_mode="touch")
    return demo, demo.post("/v1/trips/%s/revert" % demo.trip_id, base_version=2)["proposal"]


@pytest.mark.pipeline
def test_confirm_question_says_the_rain_when_going_back_outdoors(http):
    demo, back = revert_to_outdoor_in_rain(http)
    assert "weather" in [c["key"] for c in back["violations"]]
    reply = demo.say("응", proposal_id=back["id"])
    assert reply.text == "비 예보가 있어요. 그래도 이 코스로 확정할까요?"
    assert reply.pending_question.question_id == "ask.confirm_course"
    assert demo.say("응", proposal_id=back["id"]).template_id == "ack.approved"


@pytest.mark.pipeline
def test_confirm_question_for_a_picked_course_says_the_violation(http):
    demo = confirmed_outdoor_course(http)
    listed = recommended(demo)  # 비를 넣기 전에 본 목록: 비가 오면 산책로는 5곳 밖으로 밀린다
    rank = {c["place_id"]: c["rank"] for c in listed["candidates"]}["fx-riverwalk"]
    assert inject(demo).status_code == 200
    reply = demo.say("%d번으로 해줘" % rank, list_version=listed["list_version"])
    assert reply.text.startswith("비 예보가 있어요.") and reply.text.endswith("확정할까요?")


@pytest.mark.pipeline
def test_confirm_question_is_plain_when_nothing_is_violated(http):
    demo = confirmed_outdoor_course(http)
    listed = recommended(demo)
    rank = {c["place_id"]: c["rank"] for c in listed["candidates"]}["fx-gallery"]
    reply = demo.say("%d번으로 해줘" % rank, list_version=listed["list_version"])
    assert (reply.template_id, reply.text) == ("ask.confirm_course", "이 코스로 확정할까요?")


@pytest.mark.pipeline
def test_no_rejects_after_an_earlier_question_was_settled_on_screen(http):
    demo = confirmed_outdoor_course(http)
    listed = recommended(demo)
    ids = {c["place_id"]: c["rank"] for c in listed["candidates"]}
    assert demo.say("%d번으로 해줘" % ids["fx-gallery"], list_version=listed["list_version"]).pending_question
    [asked] = open_proposals(demo)
    demo.post("/v1/proposals/%s/decision" % asked.id, base_version=1, decision="reject", input_mode="touch")
    assert inject(demo).status_code == 200
    [proposal] = open_proposals(demo)
    assert demo.say("아니", proposal_id=proposal.id).template_id == "ack.rejected"
    assert demo.proposal_status(proposal.id) == "rejected"


# --- D1. REST 보류·거절 뒤의 걸린 음성 질문 -------------------------------------------


def asked_course(http, place="fx-gallery"):
    """번호를 말해 "이 코스로 확정할까요?"까지 들은 여행."""
    demo = Demo(http)
    listed = recommended(demo, destination={"place_id": "fx-dest-양평", "name": "양평", "area": "both"})
    rank = {c["place_id"]: c["rank"] for c in listed["candidates"]}[place]
    assert demo.say("%d번으로 해줘" % rank, list_version=listed["list_version"]).pending_question
    [proposal] = open_proposals(demo)
    return demo, proposal


@pytest.mark.pipeline
@pytest.mark.parametrize("decision_", ["hold", "reject"])
def test_yes_after_a_screen_decision_does_not_answer_the_old_question(http, decision_):
    demo, proposal = asked_course(http)
    demo.post("/v1/proposals/%s/decision" % proposal.id, base_version=0, decision=decision_, input_mode="touch")
    status = demo.proposal_status(proposal.id)
    assert demo.say("좋아", proposal_id=proposal.id).template_id != "ack.approved"
    assert demo.proposal_status(proposal.id) == status and version(demo) == 0


# --- D3. 추천 말 --------------------------------------------------------------------


def spoken(*states, names=("가상 빵집", "가상 카페")):
    """판정 상태만 다른 후보들의 추천 문장."""
    from app import pipeline
    from nlu import templates

    def check(state):
        return s.ConditionCheck(key="return_by", state=state, reason_code="x", data_source="engine",
                                fetched_at=MORNING, basis_time=MORNING, basis_clock="sim")

    found = tuple(s.Candidate(id="c%d" % i, list_version=1, place_id="p%d" % i, rank=i + 1, origin="saved_exact",
                              checks=[check("met"), check(state)], taste=s.Taste(score=0, reasons=[]),
                              place=s.PlaceSummary(name=names[i], data_source="team"))
                  for i, state in enumerate(states))
    plan = pipeline._recommend_reply(pipeline.Chained(candidates=found), False, False, None)
    return templates.render(plan.template_id, plan.values)


@pytest.mark.parametrize("states, text", [
    (("met", "met"), "가장 잘 맞는 곳은 가상 빵집이에요. 그다음은 가상 카페예요."),
    (("met", "violated"), "가장 잘 맞는 곳은 가상 빵집이에요."),
    (("met", "unknown"), "가장 잘 맞는 곳은 가상 빵집이에요."),
    (("violated", "violated"), "가상 빵집부터 보여 드려요. 다만 조건에 맞지 않는 점이 있어요."),
    (("unknown", "met"), "가상 빵집부터 보여 드려요. 다만 확인이 필요한 조건이 있어요."),
    (("met",), "조건에 맞는 곳은 가상 빵집 한 곳이에요."),
    (("violated",), "가상 빵집부터 보여 드려요. 다만 조건에 맞지 않는 점이 있어요."),
    (("unknown",), "가상 빵집부터 보여 드려요. 다만 확인이 필요한 조건이 있어요."),
])
def test_recommendation_does_not_call_a_doubtful_place_fitting(states, text):
    assert spoken(*states) == text


def test_the_particle_follows_the_last_consonant():
    assert spoken("met", "met", names=("가상 카페", "가상 빵집")).endswith("그다음은 가상 빵집이에요.")


# --- D4. 지역 파일의 후보는 모두 코스로 짜진다 -----------------------------------------


def region_places():
    return [(path.name, p.place_id) for path in sorted(FIXTURE_DIR.glob("*.json"))
            for p in FixtureProviders(path.name).places if p.location]


@pytest.mark.parametrize("region, place_id", region_places())
def test_every_place_of_a_region_file_makes_a_course_alone(monkeypatch, region, place_id):
    monkeypatch.setenv("TRAVEL_FIXTURE", region)
    ledger = s.ConditionLedger(trip_id=new_id("region"), version=1, conditions=[])
    course = stubs.load("m5").plan([place_id], ledger)
    assert [x.place_id for x in course.stops] == [place_id]


# --- D5. 변경 이유는 풀린 위반에서 ----------------------------------------------------


@pytest.mark.parametrize("params", [RAIN, {"start": "10:00", "end": "16:00", "prob": 10}])
def test_the_reason_names_what_was_broken_not_the_button(http, params):
    """실내만 있는 코스에서 귀가 시각만 어긴다. 비를 넣어도 이유는 귀가다."""
    demo = Demo(http)
    listed = recommended(demo, destination={"place_id": "fx-dest-양평", "name": "양평", "area": "both"},
                         weather={"avoid": "rain"}, hours="open_during_visit")
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    demo.approve(demo.draft([ids["fx-gallery"], ids["fx-bakery"]], listed["list_version"]))
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("find"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": "13:00", "scope": "trip", "source": "touch"}]}).raise_for_status()
    assert inject(demo, params=params).status_code == 200
    [proposal] = open_proposals(demo)
    assert proposal.reason == "귀가 시각에 맞춘 변경"


def test_a_rain_change_still_says_rain(http):
    demo, proposal = rain_proposal(http)
    assert proposal.reason == "비 예보에 맞춘 변경"


# --- D2. 상황이 들어오면 그 전에 계산한 변경안은 닫는다 ---------------------------------


def with_open_draft(http):
    """비를 피하는 조건의 확정 코스 위에, 비를 넣기 전에 만든 야외 초안이 열려 있는 여행."""
    demo = confirmed_outdoor_course(http)
    listed = recommended(demo)
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    old = demo.draft([ids["fx-riverwalk"]], listed["list_version"])
    assert old["violations"] == []
    return demo, old, ids, listed["list_version"]


def decide(demo, proposal, decision="approve"):
    return demo.http.post("/v1/proposals/%s/decision" % proposal["id"], json={
        "request_id": new_id("find"), "base_version": proposal["base_version"], "decision": decision,
        "input_mode": "touch"})


def test_a_situation_closes_the_proposals_computed_before_it(http):
    demo, old, _, _ = with_open_draft(http)
    ledger = demo.ledger()
    assert inject(demo).status_code == 200
    assert demo.proposal_status(old["id"]) == "stale" and demo.ledger() == ledger
    refused = decide(demo, old)
    assert (refused.status_code, refused.json()["code"]) == (409, "PROPOSAL_NOT_OPEN")  # 조건 변경의 stale과 같다
    [new] = open_proposals(demo)
    assert (new.trigger, new.base_version, version(demo)) == ("rain", 1, 1)
    closed = [e.data for e in main.core.bus.history(demo.session) if e.type == "proposal.resolved"
              and e.data.proposal_id == old["id"]]
    assert [c.status for c in closed] == ["stale"]


def test_a_condition_change_and_a_situation_send_the_same_events(http):
    def resolved(demo, proposal):
        [event] = [e for e in main.core.bus.history(demo.session) if e.type == "proposal.resolved"
                   and e.data.proposal_id == proposal["id"]]
        return set(event.data.model_dump()), event.data.status

    first, old, _, _ = with_open_draft(http)
    first.http.patch("/v1/trips/%s/conditions" % first.trip_id, json={
        "request_id": new_id("find"), "base_version": first.ledger()["version"],
        "set": [{"key": "parking", "value": True, "scope": "trip", "source": "touch"}]}).raise_for_status()
    by_condition = resolved(first, old)
    refused = decide(first, old).json()["code"]
    main.state.clear()
    second, other, _, _ = with_open_draft(http)
    assert inject(second).status_code == 200
    assert resolved(second, other) == by_condition
    assert decide(second, other).json()["code"] == refused == "PROPOSAL_NOT_OPEN"


def test_bad_situation_values_leave_the_open_proposal(http):
    demo, old, _, _ = with_open_draft(http)
    assert inject(demo, params={"start": "12:00", "end": "10:00", "prob": 90}).status_code == 422
    assert demo.proposal_status(old["id"]) == "open"
    assert decide(demo, old).status_code == 200


@pytest.mark.pipeline
def test_a_situation_drops_the_pending_voice_question(http):
    demo, proposal = asked_course(http)
    demo.approve(demo.draft([demo.http.post("/v1/trips/%s/recommend" % demo.trip_id, json={
        "request_id": new_id("find"), "base_version": demo.ledger()["version"]}).json()["candidates"][0]["id"]], 2))
    listed = recommended(demo)
    asked = demo.say("1번으로 해줘", list_version=listed["list_version"]).pending_question.proposal_id
    assert inject(demo, "delay", {"minutes": 30}).status_code == 200
    assert demo.say("좋아", proposal_id=asked).template_id != "ack.approved"
    assert demo.proposal_status(asked) == "stale" and version(demo) == 1


def injecting_during(monkeypatch, demo, name, act):
    """엔진의 name 계산이 끝난 직후(반영 전)에 act를 1번 부른다."""
    real = getattr(stubs.load("m5"), name)
    done = []

    def slow(*args):
        result = real(*args)
        if not done:
            done.append(True)
            done.append(act())
        return result

    monkeypatch.setattr(stubs.load("m5"), name, slow)
    return done


def inject_now(params=RAIN):
    body = s.DemoInject(request_id=new_id("find"), kind="rain", params=params, simulated=True)
    return asyncio.run(main.core.inject_situation(body, main.fixed_replan))


def test_a_draft_computed_before_the_situation_does_not_open(http, monkeypatch):
    demo, old, ids, list_version = with_open_draft(http)
    injecting_during(monkeypatch, demo, "plan", inject_now)
    response = demo.http.post("/v1/itineraries", json={
        "request_id": new_id("find"), "trip_id": demo.trip_id, "candidate_ids": [ids["fx-riverwalk"]],
        "list_version": list_version})
    assert (response.status_code, response.json()["code"]) == (409, "STALE_VERSION")
    assert [p.trigger for p in open_proposals(demo)] == ["rain"]


@pytest.mark.pipeline
def test_a_spoken_course_computed_before_the_situation_is_recomputed(http, monkeypatch):
    demo, old, ids, list_version = with_open_draft(http)
    rank = {c["place_id"]: c["rank"] for c in recommended(demo)["candidates"]}["fx-riverwalk"]
    listed = recommended(demo)
    injecting_during(monkeypatch, demo, "plan", inject_now)
    reply = demo.say("%d번으로 해줘" % rank, list_version=listed["list_version"])
    assert reply.text.startswith("비 예보가 있어요.")  # 새 상황으로 다시 계산한 초안을 묻는다


def test_approval_and_a_second_situation_wait_for_the_first(http, monkeypatch):
    demo, old, _, _ = with_open_draft(http)

    def meanwhile():
        with pytest.raises(ApiError) as second:
            inject_now()
        return decide(demo, old), second.value.code

    done = injecting_during(monkeypatch, demo, "replan", meanwhile)
    assert inject(demo).status_code == 200
    refused, second = done[1]
    assert (refused.status_code, refused.json()["code"]) == (409, "INVALID_STATE")
    assert second == s.ErrorCode.INVALID_STATE
    assert demo.proposal_status(old["id"]) == "stale" and version(demo) == 1
    assert inject(demo).status_code == 200  # 끝난 뒤에는 다시 받는다


def test_a_failed_computation_still_closes_and_lets_the_next_one_in(http, monkeypatch):
    demo, old, _, _ = with_open_draft(http)
    real = stubs.load("m5").replan

    def broken(*args):
        real(*args)  # 상황은 반영됐다
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "장소·경로 정보를 가져오지 못했습니다")

    with monkeypatch.context() as patch:
        patch.setattr(stubs.load("m5"), "replan", broken)
        assert inject(demo).status_code == 503
    assert demo.proposal_status(old["id"]) == "stale"
    assert inject(demo).status_code == 200 and len(open_proposals(demo)) == 1
