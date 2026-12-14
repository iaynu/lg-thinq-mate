"""서버 ⑦ 보강: 방문지 빼기(remove_stop), 이름으로 고르기("빵집 빼줘", "전시관 먼저 가자"), 번호로 만든 음성 초안의
경유 후보(via_options).

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다.
drafted()의 초안은 1·2번 후보(가상 소금빵 빵집(빵집), 가상 전시관(전시))다."""

import asyncio
import importlib

import pytest

import schemas as s
import stubs
from app import core as core_module, main
from app.errors import ApiError
from app.revise import named_stops, place_names
from nlu.edits import edit_name
from test_mvp_demo import MORNING, Demo, new_id
from test_server_revise import (at, demo_server, drafted, http, pending, resolved, revise, status, stops, version,  # noqa: F401
                                wide_corridor)
from travel.bridge import Call, to_engine_itinerary
from travel.engine.schemas import PlanStopInput

revise_module = importlib.import_module("planner.revise")


def names(proposal):
    return [x["place"]["name"] for x in proposal["proposed"]["stops"]]


def open_drafts(demo):
    return [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]


def one_stop_draft(http):
    demo = Demo(http)
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    first = sorted(listed["candidates"], key=lambda c: c["rank"])[0]["id"]
    return demo, demo.draft([first], listed["list_version"])


# --- 버튼(REST) 방문지 빼기 -------------------------------------------------------------------------


def test_remove_stop_opens_a_new_draft_without_it_and_closes_the_old_one(http):
    demo, old = drafted(http)
    gone, kept = stops(old)
    response = revise(demo, old, op="remove_stop", place_id=gone)
    assert response.status_code == 200, response.text
    new = response.json()["proposal"]
    assert stops(new) == [kept] and new["reason"] == "방문지 빼기"
    assert new["diff"]["removed_place_ids"] == [gone]
    assert status(old["id"]) == "stale"
    [closed] = resolved(demo)
    assert (closed.proposal_id, closed.replaced_by) == (old["id"], new["id"])
    assert (pending(demo)["kind"], pending(demo)["proposal_id"]) == ("approve_proposal", new["id"])
    assert version(demo) == 0  # 빼기만으로는 확정되지 않는다


def test_remove_stop_by_rank_is_the_stop_order(http):
    demo, old = drafted(http)
    new = revise(demo, old, op="remove_stop", rank=2).json()["proposal"]
    assert stops(new) == stops(old)[:1]


def test_removed_course_is_the_engine_value(http):
    demo, old = drafted(http)
    gone, kept = stops(old)
    new = revise(demo, old, op="remove_stop", place_id=gone).json()["proposal"]
    ledger = s.ConditionLedger.model_validate(demo.ledger())
    call = Call(ledger)
    course = to_engine_itinerary(s.Itinerary.model_validate(old["proposed"]))
    left = [PlanStopInput(place=call.places[x.place_id], dwell=x.dwell) for x in course.stops if x.place_id == kept]
    expected = call.engine.plan_best(left, call.position, call.ctx.home, call.snapshot, course.id, course.version + 1,
                                     fixed_order=True).itinerary
    assert abs((at(new["proposed"]["return_eta"]) - expected.return_eta).total_seconds()) < 1


@pytest.mark.parametrize("body, code", [
    ({"op": "remove_stop", "place_id": "fx-nowhere"}, (422, "VALIDATION_ERROR")),
    ({"op": "remove_stop", "rank": 3}, (422, "VALIDATION_ERROR")),
    ({"op": "remove_stop", "place_id": "fx-bakery", "rank": 1}, (422, "VALIDATION_ERROR")),
])
def test_refused_removals_change_nothing(http, body, code):
    demo, old = drafted(http)
    response = revise(demo, old, **body)
    assert (response.status_code, response.json()["code"]) == code
    assert status(old["id"]) == "open" and resolved(demo) == []


def test_the_last_remaining_stop_cannot_be_removed(http):
    demo, old = one_stop_draft(http)
    response = revise(demo, old, op="remove_stop", rank=1)
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert status(old["id"]) == "open"


def visited_first(proposal):
    itinerary = s.Itinerary.model_validate(proposal["proposed"])
    return itinerary.model_copy(update={"stops": [itinerary.stops[0].model_copy(update={"visited": True}),
                                                  *itinerary.stops[1:]]})


def test_a_visited_stop_cannot_be_removed_or_moved(http):
    demo, old = drafted(http)
    itinerary = visited_first(old)
    for op in ("remove_stop", "reorder"):
        with pytest.raises(ApiError) as refused:
            core_module._pick_stop(itinerary, op, itinerary.stops[0].place_id, None, "r")
        assert refused.value.code == s.ErrorCode.INVALID_STATE
    # 남은 방문지가 하나뿐이면(들른 곳 + 1곳) 뺄 수 없다
    with pytest.raises(ApiError) as last:
        core_module._pick_stop(itinerary, "remove_stop", itinerary.stops[1].place_id, None, "r")
    assert last.value.code == s.ErrorCode.INVALID_STATE


def test_planner_keeps_visited_stops_in_front_and_refuses_them(http):
    demo, old = drafted(http)
    ledger = s.ConditionLedger.model_validate(demo.ledger())
    itinerary = visited_first(old)
    with pytest.raises(ApiError) as refused:
        revise_module.revise_draft("remove_stop", itinerary, ledger, itinerary.stops[0].place_id)
    assert refused.value.code == s.ErrorCode.INVALID_STATE
    with pytest.raises(ApiError):
        revise_module.revise_draft("remove_stop", itinerary, ledger, None)


def test_return_violation_after_removal_is_kept_on_the_new_draft(http, monkeypatch):
    demo, old = drafted(http)
    real = stubs.load("m5").revise_draft
    broken = s.ConditionCheck(key="return_by", state="violated", reason_code="late", data_source="computed",
                              fetched_at=MORNING, basis_time=MORNING, basis_clock="sim")

    def late(*args):
        draft = real(*args)
        draft["proposed"] = draft["proposed"].model_copy(update={"checks": [broken]})
        return draft

    monkeypatch.setattr(stubs.load("m5"), "revise_draft", late)
    new = revise(demo, old, op="remove_stop", rank=1).json()["proposal"]
    assert [(v["key"], v["state"]) for v in new["violations"]] == [("return_by", "violated")]


def test_same_remove_request_gives_the_same_result(http):
    demo, old = drafted(http)
    first = revise(demo, old, request_id="rm-same", op="remove_stop", rank=1)
    second = revise(demo, old, request_id="rm-same", op="remove_stop", rank=1)
    assert first.json()["proposal"]["id"] == second.json()["proposal"]["id"]
    assert len(open_drafts(demo)) == 1
    other = revise(demo, old, request_id="rm-same", op="remove_stop", rank=2)
    assert (other.status_code, other.json()["code"]) == (409, "REQUEST_ID_REUSED")


def test_remove_and_reorder_racing_on_one_draft_open_only_one(http):
    demo, old = drafted(http)
    proposal = s.ChangeProposal.model_validate(old)

    async def both():
        return await asyncio.gather(
            main.core.revise(proposal.id, s.ProposalRevise(request_id="race-rm", base_version=0, op="remove_stop",
                                                           rank=1), main.fixed_revise),
            main.core.revise(proposal.id, s.ProposalRevise(request_id="race-ro", base_version=0, op="reorder"),
                             main.fixed_revise),
            return_exceptions=True)

    results = asyncio.run(both())
    opened = [r for r in results if isinstance(r, s.ProposalResult)]
    failed = [r for r in results if isinstance(r, ApiError)]
    assert len(opened) == 1 and len(failed) == 1 and failed[0].code == s.ErrorCode.PROPOSAL_NOT_OPEN
    assert [p.id for p in open_drafts(demo)] == [opened[0].proposal.id]


# --- 버튼(REST) 맨 앞으로 옮기기 ----------------------------------------------------------------------


def test_reorder_with_a_place_moves_it_first(http):
    demo, old = drafted(http)
    first, second = stops(old)
    new = revise(demo, old, place_id=second).json()["proposal"]
    assert stops(new) == [second, first] and new["diff"]["order_changed"] is True
    again = revise(demo, new, place_id=second)  # 이미 다음 방문지
    assert (again.status_code, again.json()["code"]) == (409, "INVALID_STATE")


# --- 음성: 이름으로 고르기 -------------------------------------------------------------------------


@pytest.mark.pipeline
def test_saying_remove_by_name_gives_the_same_draft_as_the_button(http):
    spoken, old = drafted(http)
    reply = spoken.say("빵집 빼줘")
    [new] = open_drafts(spoken)
    assert (reply.template_id, reply.text) == ("revise.removed", "가상 소금빵 빵집, 코스에서 뺐어요. 이 코스로 확정할까요?")
    assert reply.pending_question.proposal_id == new.id and status(old["id"]) == "stale"

    pressed, other = drafted(http)
    button = revise(pressed, other, op="remove_stop", place_id="fx-bakery").json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)

    # 옛 초안의 늦은 "응"은 승인이 아니고, 새 초안은 그 질문으로만 확정된다
    assert spoken.say("응", proposal_id=old["id"]).template_id != "ack.approved"
    assert version(spoken) == 0
    assert spoken.say("응", proposal_id=new.id).template_id == "ack.approved"
    assert version(spoken) == 1


@pytest.mark.pipeline
def test_saying_move_first_by_name_gives_the_same_draft_as_the_button(http):
    spoken, old = drafted(http)
    reply = spoken.say("전시관 먼저 가자")
    [new] = open_drafts(spoken)
    assert (reply.template_id, reply.text) == ("revise.moved_first", "가상 전시관부터 가는 코스로 바꿨어요. 이 코스로 확정할까요?")
    pressed, other = drafted(http)
    button = revise(pressed, other, place_id="fx-gallery").json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button) == ["fx-gallery", "fx-bakery"]


@pytest.mark.pipeline
@pytest.mark.parametrize("said, template_id", [
    ("가상 빼줘", "revise.which_place"),        # 두 곳 다 맞는다: 어느 곳인지 묻는다
    ("카페 빼줘", "revise.no_place"),            # 코스에 없다
    ("빵집 먼저 가자", "revise.already_first"),  # 이미 다음 방문지
])
def test_named_edits_that_change_nothing(http, said, template_id):
    demo, old = drafted(http)
    asked = pending(demo)
    reply = demo.say(said)
    assert reply.template_id == template_id
    assert status(old["id"]) == "open" and resolved(demo) == [] and pending(demo) == asked


@pytest.mark.pipeline
def test_which_place_names_both(http):
    demo, _ = drafted(http)
    assert demo.say("가상 빼줘").text == "가상 소금빵 빵집, 가상 전시관 중 어느 곳인가요? 장소 이름으로 말씀해 주세요."


@pytest.mark.pipeline
def test_saying_remove_on_a_one_stop_draft(http):
    demo, old = one_stop_draft(http)
    assert demo.say("빵집 빼줘").template_id == "revise.last_stop"
    assert status(old["id"]) == "open"


@pytest.mark.pipeline
@pytest.mark.parametrize("said", ["빵집 안 빼줘", "빵집 말고 전시관 먼저 가자", "빵집 빼지 마"])
def test_negated_named_edits_change_nothing(http, said):
    demo, old = drafted(http)
    demo.say(said)
    assert status(old["id"]) == "open" and resolved(demo) == [] and version(demo) == 0


@pytest.mark.pipeline
def test_named_edit_without_a_draft_is_not_an_edit(http):
    demo = Demo(http)
    reply = demo.say("빵집 빼줘")
    assert not reply.template_id.startswith("revise.") and main.core.proposals(demo.trip_id) == []


@pytest.mark.parametrize("text, expected", [
    ("빵집 빼줘", ("remove_stop", "빵집")), ("빵집은 빼 주세요", ("remove_stop", "빵집")),
    ("코스에서 빵집 빼줘", ("remove_stop", "빵집")), ("전시관은 안 갈래", ("remove_stop", "전시관")),
    ("가상 전시관 빼자", ("remove_stop", "가상전시관")), ("전시관 먼저 가자", ("reorder", "전시관")),
    ("전시관부터 가자", ("reorder", "전시관")), ("전시관에 먼저 가 주세요", ("reorder", "전시관")),
    ("빵집 안 빼줘", None), ("빵집 말고 전시관 먼저 가자", None), ("빵집 빼지 마", None), ("2번 빼줘", None),
    ("실내 빼줘", None), ("거기 빼줘", None), ("빼줘", None), ("두 번째 빼줘", None),
])
def test_edit_name_phrases(text, expected):
    assert edit_name(text) == expected


def test_named_stops_prefers_an_exact_name_then_parts_and_category(http):
    demo, old = drafted(http)
    target = s.ChangeProposal.model_validate(old)
    with main.core.store.transaction():
        names = place_names(target, main.core.store.get_trip(demo.trip_id).candidates)
    stops_ = target.proposed.stops

    def found(said):
        return [x.place_id for x in named_stops(stops_, said, names)]

    assert found("가상 전시관") == ["fx-gallery"]
    assert found("전시") == ["fx-gallery"]  # 종류
    assert found("소금빵") == ["fx-bakery"]  # 이름 일부
    assert len(found("가상")) == 2 and found("카페") == []


# --- 번호로 만든 음성 초안의 경유 후보 ------------------------------------------------------------------


@pytest.mark.pipeline
def test_voice_numbered_draft_carries_the_same_via_options_as_the_button(http, wide_corridor):
    spoken, pressed = Demo(http), Demo(http)
    for demo in (spoken, pressed):
        demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
            "request_id": new_id("rv-cond"), "base_version": demo.ledger()["version"],
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}],
        }).raise_for_status()
    listed = spoken.post("/v1/trips/%s/recommend" % spoken.trip_id, base_version=spoken.ledger()["version"])
    reply = spoken.say("1번으로 해줘", list_version=listed["list_version"])  # 여러 번호는 규칙이 아니라 LLM 몫
    [voiced] = open_drafts(spoken)
    assert reply.pending_question.proposal_id == voiced.id

    other = pressed.post("/v1/trips/%s/recommend" % pressed.trip_id, base_version=pressed.ledger()["version"])
    ids = [c["id"] for c in sorted(other["candidates"], key=lambda c: c["rank"])][:1]
    button = pressed.draft(ids, other["list_version"])
    assert voiced.via_options and [o.place_id for o in voiced.via_options] == [o["place_id"] for o in button["via_options"]]

    # 그 경유 후보로 "가는 길에 한 곳 들르자"가 된다
    assert spoken.say("가는 길에 한 곳 들르자").pending_question.proposal_id != voiced.id
    assert status(voiced.id) == "stale"


@pytest.mark.pipeline
def test_voice_numbered_draft_opens_with_no_via_when_via_fails(http, monkeypatch, wide_corridor):
    def broken(*args):
        raise ApiError(s.ErrorCode.INTERNAL, "via 실패")

    monkeypatch.setattr(stubs.load("m5"), "via_options", broken)
    demo = Demo(http)
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    reply = demo.say("1번으로 해줘", list_version=listed["list_version"])
    [draft] = open_drafts(demo)
    assert reply.pending_question.proposal_id == draft.id and draft.via_options == []


def test_stub_m5_removes_and_moves_too(http, monkeypatch):
    demo, old = drafted(http)
    monkeypatch.setenv("STUB_MODE", "m3")  # m5는 stub
    first, second = stops(old)
    assert stops(revise(demo, old, op="remove_stop", place_id=first).json()["proposal"]) == [second]
    demo2, old2 = drafted(http)
    assert stops(revise(demo2, old2, place_id=second).json()["proposal"]) == [second, first]
