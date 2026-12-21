"""서버 ⑦ 코스 초안 고치기: POST /v1/proposals/{id}/revise와 음성 edit_plan("방문 순서 바꿔줘", "가는 길에 한 곳 들르자").

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다.
fixture의 가는 길 후보는 기본 우회 한도(5분) 안에 없어, 경유 후보를 보는 테스트는 한도를 넓힌 엔진을 쓴다."""

import asyncio
import dataclasses
import importlib
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
import travel.engine as te
from app import core as core_module, main
from app.errors import ApiError
from nlu.edits import edit_op
from test_mvp_demo import MORNING, Demo, new_id
from test_mvp_flow import RAIN, confirmed_outdoor_course, inject
from travel.bridge import Call, to_engine_itinerary
from travel.engine.schemas import PlanStopInput

revise_module = importlib.import_module("planner.revise")


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


@pytest.fixture
def wide_corridor(monkeypatch):
    """가는 길 후보의 우회 한도를 60분으로 넓힌 엔진(fixture의 박물관이 경유 후보가 된다)."""
    original = te.TravelEngine
    policy = original(None).policy
    wide = dataclasses.replace(policy, corridor_detour_min=60) if dataclasses.is_dataclass(policy) \
        else policy.model_copy(update={"corridor_detour_min": 60})
    monkeypatch.setattr(te, "TravelEngine", lambda providers: original(providers, wide))


def drafted(http):
    """귀가 18:00 조건으로 추천받아 1·2번(빵집, 전시관)으로 만든 코스 초안."""
    demo = Demo(http)
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("rv-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}],
    }).raise_for_status()
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = [c["id"] for c in sorted(listed["candidates"], key=lambda c: c["rank"])][:2]
    return demo, demo.draft(ids, listed["list_version"])


def revise(demo, proposal, request_id=None, **body):
    return demo.http.post("/v1/proposals/%s/revise" % proposal["id"], json={
        "request_id": request_id or new_id("rv"), "base_version": proposal["base_version"], "op": "reorder", **body})


def stops(proposal):
    return [x["place_id"] for x in proposal["proposed"]["stops"]]


def status(proposal_id):
    with main.core.store.transaction():
        return main.core.store.get_proposal(proposal_id).status


def resolved(demo):
    return [e.data for e in main.core.bus.history(demo.session) if e.type == "proposal.resolved"]


def pending(demo):
    return demo.http.get("/v1/sessions/%s" % demo.session).json()["pending_question"]


def version(demo):
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id).trip.itinerary_version


def at(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- 버튼(REST) -------------------------------------------------------------------------------------


def test_reorder_opens_a_new_draft_and_closes_the_old_one_as_replaced(http):
    demo, old = drafted(http)
    response = revise(demo, old)
    assert response.status_code == 200, response.text
    new = response.json()["proposal"]

    assert (new["status"], new["trigger"], new["base_version"]) == ("open", "user", 0)
    assert new["id"] != old["id"] and stops(new) == stops(old)[::-1]
    assert status(old["id"]) == "stale"
    [closed] = resolved(demo)
    assert (closed.proposal_id, closed.status, closed.replaced_by) == (old["id"], "stale", new["id"])
    # 옛 초안의 질문은 치우고 새 초안을 묻는다
    assert (pending(demo)["kind"], pending(demo)["proposal_id"]) == ("approve_proposal", new["id"])
    assert version(demo) == 0  # 고치기만으로는 확정되지 않는다


def test_reversed_order_and_return_eta_are_the_engine_values(http):
    demo, old = drafted(http)
    new = revise(demo, old).json()["proposal"]

    ledger = s.ConditionLedger.model_validate(demo.ledger())
    call = Call(ledger)
    course = to_engine_itinerary(s.Itinerary.model_validate(old["proposed"]))
    reversed_stops = [PlanStopInput(place=call.places[x.place_id], dwell=x.dwell) for x in course.stops][::-1]
    expected = call.engine.plan_best(reversed_stops, call.position, call.ctx.home, call.snapshot, course.id,
                                     course.version + 1, fixed_order=True).itinerary
    assert stops(new) == [x.place_id for x in expected.stops]
    # 시연 시계는 실제 시간으로 흐르므로 두 계산 사이의 몇 밀리초만 다를 수 있다
    assert abs((at(new["proposed"]["return_eta"]) - expected.return_eta).total_seconds()) < 1
    assert new["diff"]["order_changed"] is True and new["reason"] == "방문 순서 바꾸기"


@pytest.mark.pipeline
def test_late_yes_for_the_old_draft_is_not_an_approval(http):
    demo, old = drafted(http)
    new = revise(demo, old).json()["proposal"]

    reply = demo.say("응", proposal_id=old["id"])
    assert reply.template_id != "ack.approved"
    assert (status(old["id"]), status(new["id"]), version(demo)) == ("stale", "open", 0)
    late = demo.http.post("/v1/proposals/%s/decision" % old["id"], json={
        "request_id": new_id("rv-late"), "base_version": 0, "decision": "approve", "input_mode": "touch"})
    assert (late.status_code, late.json()["code"]) == (409, "PROPOSAL_NOT_OPEN")
    assert version(demo) == 0


@pytest.mark.pipeline
def test_the_new_draft_is_approved_only_through_its_question(http):
    demo, old = drafted(http)
    new = revise(demo, old).json()["proposal"]
    assert pending(demo)["proposal_id"] == new["id"]

    assert demo.say("응", proposal_id=new["id"]).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
    assert (status(new["id"]), version(demo)) == ("approved", 1)
    with main.core.store.transaction():
        confirmed = main.core.store.get_trip(demo.trip_id).itineraries[1]
    assert [x.place_id for x in confirmed.stops] == stops(new)  # 만든 그대로 확정된다


def test_same_request_id_gives_the_same_result(http):
    demo, old = drafted(http)
    first = revise(demo, old, request_id="rv-same")
    second = revise(demo, old, request_id="rv-same")
    assert first.status_code == second.status_code == 200
    assert first.json()["proposal"]["id"] == second.json()["proposal"]["id"]
    assert len([p for p in main.core.proposals(demo.trip_id) if p.status == "open"]) == 1
    other = revise(demo, old, request_id="rv-same", op="add_stop")
    assert (other.status_code, other.json()["code"]) == (409, "REQUEST_ID_REUSED")


def test_two_revisions_of_the_same_draft_open_only_one(http):
    demo, old = drafted(http)
    assert revise(demo, old).status_code == 200
    again = revise(demo, old)  # 다른 request_id, 이미 닫힌 옛 초안
    assert (again.status_code, again.json()["code"]) == (409, "PROPOSAL_NOT_OPEN")
    assert len([p for p in main.core.proposals(demo.trip_id) if p.status == "open"]) == 1


def test_revisions_racing_on_one_draft_open_only_one(http, monkeypatch):
    """두 고치기가 같은 초안을 읽고 동시에 계산한다. 먼저 반영한 것만 열리고, 늦은 것은 PROPOSAL_NOT_OPEN이다."""
    demo, old = drafted(http)
    proposal = s.ChangeProposal.model_validate(old)
    body = lambda rid: s.ProposalRevise(request_id=rid, base_version=0, op="reorder")  # noqa: E731

    async def both():
        return await asyncio.gather(main.core.revise(proposal.id, body("race-1"), main.fixed_revise),
                                    main.core.revise(proposal.id, body("race-2"), main.fixed_revise),
                                    return_exceptions=True)

    results = asyncio.run(both())
    opened = [r for r in results if isinstance(r, s.ProposalResult)]
    failed = [r for r in results if isinstance(r, ApiError)]
    assert len(opened) == 1 and len(failed) == 1 and failed[0].code == s.ErrorCode.PROPOSAL_NOT_OPEN
    assert [p.id for p in main.core.proposals(demo.trip_id) if p.status == "open"] == [opened[0].proposal.id]


def test_a_situation_proposal_cannot_be_revised(http):
    demo = confirmed_outdoor_course(http)
    assert inject(demo, params=RAIN).status_code == 200
    [rain] = [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]
    response = demo.http.post("/v1/proposals/%s/revise" % rain.id, json={
        "request_id": new_id("rv"), "base_version": rain.base_version, "op": "reorder"})
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert status(rain.id) == "open"


@pytest.mark.parametrize("body, code", [
    ({"op": "remove_stop"}, (409, "INVALID_STATE")),  # 뺄 곳이 없다(계약 1.5). 빼기 자체는 tests/test_remove_stop.py
    ({"base_version": 3}, (409, "STALE_VERSION")),
    ({"op": "add_stop", "place_id": "fx-museum", "rank": 1}, (422, "VALIDATION_ERROR")),
])
def test_refused_revisions_change_nothing(http, body, code):
    demo, old = drafted(http)
    response = revise(demo, old, **body)
    assert (response.status_code, response.json()["code"]) == code
    assert status(old["id"]) == "open" and resolved(demo) == []
    assert unknown_draft(demo).status_code == 404


def unknown_draft(demo):
    return demo.http.post("/v1/proposals/nope/revise", json={"request_id": new_id("rv"), "base_version": 0,
                                                                "op": "reorder"})


def test_violations_are_kept_on_the_new_draft(http, monkeypatch):
    demo, old = drafted(http)
    real = stubs.load("m5").revise_draft
    broken = s.ConditionCheck(key="return_by", state="violated", reason_code="late", data_source="computed",
                              fetched_at=MORNING, basis_time=MORNING, basis_clock="sim")

    def late(*args):
        draft = real(*args)
        draft["proposed"] = draft["proposed"].model_copy(update={"checks": [broken]})
        return draft

    monkeypatch.setattr(stubs.load("m5"), "revise_draft", late)
    new = revise(demo, old).json()["proposal"]
    assert [(v["key"], v["state"]) for v in new["violations"]] == [("return_by", "violated")]


# --- 경유 후보와 경유지 더하기 ----------------------------------------------------------------------


def test_via_options_are_engine_values_within_return_time(http, wide_corridor):
    demo, draft = drafted(http)
    options = draft["via_options"]
    assert 1 <= len(options) <= 2
    for option in options:
        assert option["extra_drive_min"] >= 0 and at(option["return_eta"]) <= at("2026-12-19T18:00:00+09:00")
    added = revise(demo, draft, op="add_stop", rank=1).json()["proposal"]
    assert stops(added)[0] == options[0]["place_id"] and len(stops(added)) == len(stops(draft)) + 1
    assert abs((at(added["proposed"]["return_eta"]) - at(options[0]["return_eta"])).total_seconds()) < 1


def test_without_corridor_places_the_draft_opens_with_no_options(http):
    demo, draft = drafted(http)
    assert draft["via_options"] == [] and draft["status"] == "open"
    response = revise(demo, draft, op="add_stop")
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")


@pytest.mark.parametrize("failure", ["error", "timeout"])
def test_via_failure_or_timeout_opens_the_draft_with_an_empty_list(http, monkeypatch, wide_corridor, failure):
    def broken(*args):
        if failure == "timeout":
            import time
            time.sleep(0.6)
            return []
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "조회 실패")

    monkeypatch.setattr(stubs.load("m5"), "via_options", broken)
    monkeypatch.setattr(main.core, "engine_timeout_s", 0.5)
    demo, draft = drafted(http)
    assert draft["status"] == "open" and draft["via_options"] == []


def test_add_stop_with_a_place_not_in_the_options_is_refused(http, wide_corridor):
    demo, draft = drafted(http)
    response = revise(demo, draft, op="add_stop", place_id="fx-market")
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert status(draft["id"]) == "open"


# --- 음성 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, op", [
    ("방문 순서 바꿔줘", "reorder"), ("방문 순서 바꿔 주세요", "reorder"), ("순서 바꾸자", "reorder"),
    ("가는 길에 한 곳 들르자", "add_stop"), ("가는 길에 한 군데 들를래", "add_stop"),
    ("거기도 들렀다 가자", None), ("방문 순서 바꾸지 마", None), ("순서", None), ("가는 길", None),
])
def test_edit_phrases(text, op):
    assert edit_op(text) == op


@pytest.mark.pipeline
def test_saying_reorder_gives_the_same_draft_as_the_button(http):
    spoken, old = drafted(http)
    reply = spoken.say("방문 순서 바꿔줘")
    [new] = [p for p in main.core.proposals(spoken.trip_id) if p.status == "open"]
    assert (reply.template_id, reply.text) == ("revise.reordered", "방문 순서를 바꿨어요. 이 코스로 확정할까요?")
    assert reply.pending_question.proposal_id == new.id and status(old["id"]) == "stale"
    assert resolved(spoken)[-1].replaced_by == new.id

    pressed, other = drafted(http)
    button = revise(pressed, other).json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)
    assert abs((new.proposed.return_eta - at(button["proposed"]["return_eta"])).total_seconds()) < 60

    assert spoken.say("응", proposal_id=new.id).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
    assert version(spoken) == 1


@pytest.mark.pipeline
def test_saying_add_stop_gives_the_same_draft_as_the_button(http, wide_corridor):
    spoken, old = drafted(http)
    reply = spoken.say("가는 길에 한 곳 들르자")
    [new] = [p for p in main.core.proposals(spoken.trip_id) if p.status == "open"]
    assert reply.pending_question.proposal_id == new.id
    if new.violations:  # fixture의 박물관은 영업 시간 판정이 걸린다: 위반을 숨기지 않고 확정 질문에 말한다
        assert reply.template_id.startswith("ask.confirm_course.")
    else:
        name = old["via_options"][0]["name"]
        assert (reply.template_id, reply.text) == ("revise.added", "%s에 들르는 코스로 바꿨어요. 이 코스로 확정할까요?" % name)

    pressed, other = drafted(http)
    button = revise(pressed, other, op="add_stop").json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)


@pytest.mark.pipeline
def test_saying_it_without_a_draft_changes_nothing(http):
    demo = Demo(http)
    reply = demo.say("방문 순서 바꿔줘")
    assert reply.template_id == "revise.no_draft" and main.core.proposals(demo.trip_id) == []


@pytest.mark.pipeline
def test_late_yes_after_a_spoken_revision_does_not_approve_the_old_draft(http):
    demo, old = drafted(http)
    demo.say("방문 순서 바꿔줘")
    assert demo.say("응", proposal_id=old["id"]).template_id != "ack.approved"
    assert version(demo) == 0


@pytest.mark.pipeline
def test_spoken_revision_of_a_situation_proposal_is_not_possible(http):
    demo = confirmed_outdoor_course(http)
    assert inject(demo, params=RAIN).status_code == 200
    reply = demo.say("방문 순서 바꿔줘")
    assert reply.template_id == "revise.no_draft"
    assert [p.trigger for p in main.core.proposals(demo.trip_id) if p.status == "open"] == ["rain"]


def test_planner_exposes_the_m5_revise_functions():
    planner = importlib.import_module("planner")
    assert planner.revise_draft is revise_module.revise_draft and planner.via_options is revise_module.via_options
    assert core_module.VIA_MAX == revise_module.VIA_MAX == 2


def test_stub_m5_reorders_too(http, monkeypatch):
    """STUB_MODE 기본값(m5가 stub)에서도 버튼이 500이 되지 않는다."""
    demo, old = drafted(http)
    monkeypatch.setenv("STUB_MODE", "1")
    response = revise(demo, old)
    assert response.status_code == 200, response.text
    assert stops(response.json()["proposal"]) == stops(old)[::-1]


def test_added_place_is_named_when_there_is_no_violation():
    from app import revise as voice
    from nlu import render

    old = s.ChangeProposal.model_validate({**FAKE_DRAFT})
    revised = voice.Revised(draft={"proposed": old.proposed.model_copy(update={"checks": []})}, via=[],
                            added=s.ViaOption(place_id="fx-museum", name="가상 박물관", extra_drive_min=10))
    plan = voice._reply(revised, old, "add_stop")
    assert render(plan.template_id, plan.values) == "가상 박물관에 들르는 코스로 바꿨어요. 이 코스로 확정할까요?"
    assert plan.pending_question.kind == "approve_proposal" and plan.pending_question.proposal_id != old.id
    for template_id in voice.TEMPLATE_IDS:
        assert render(template_id, {"name": "가상 박물관", "home": "오후 3시"})


FAKE_DRAFT = {
    "id": "p-old", "trip_id": "t", "itinerary_id": "i", "created_by_request_id": "r", "base_version": 0,
    "condition_version": 1, "trigger": "user", "reason": "코스 초안", "diff": {}, "violations": [], "status": "open",
    "proposed": {"id": "i", "version": 1, "status": "draft", "condition_version": 1, "checks": [],
                 "return_eta": "2026-12-19T15:00:00+09:00", "stops": []},
}
