"""계약 1.6(명세 시연 서버 1차): 초안 고치기 move·fastest, 경유 시간 내역·안내 칸, 시연 시계 읽기, 회고 질문 규칙.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다.
스냅샷 테스트: 지시문·LLM 모양이 1.5.3과 같다(holdout을 잰 시스템을 바꾸지 않는다). tests/snapshots/llm_shape_1_5_3.json은
계약 1.6 작업 전 main(5270b97)에서 뽑은 값이다.
"""

import asyncio
import json
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import schemas as s
import stubs
from app import core as core_module, main
from app.errors import ApiError
from nlu import llm_prompt, llm_schema
from test_mvp_demo import MORNING, Demo, new_id
from travel.bridge import Call, to_engine_itinerary
from travel.context import contexts
from travel.engine.schemas import PlanStopInput

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).resolve().parent / "snapshots" / "llm_shape_1_5_3.json"


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.delenv("TRAVEL_SIM_FREEZE", raising=False)
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


# --- 계약 모양 ---------------------------------------------------------------------------------------


def test_only_optional_fields_and_values_were_added():
    assert get_args(s.ProposalRevise.model_fields["op"].annotation) == (
        "reorder", "add_stop", "remove_stop", "move", "fastest")
    assert get_args(s.EditPlanSlots.model_fields["op"].annotation) == (
        "reorder", "add_stop", "remove_stop", "move", "fastest")
    for model, name in [(s.ProposalRevise, "to_rank"), (s.EditPlanSlots, "to_rank"), (s.ViaOption, "stay_min"),
                        (s.ViaOption, "wait_min"), (s.ChangeProposal, "detour"), (s.ChangeProposal, "advisories")]:
        assert not model.model_fields[name].is_required(), (model.__name__, name)
    for model in (s.DemoInject, s.DemoInjectResult, s.SituationDetectedData):
        assert get_args(model.model_fields["kind"].annotation) == ("rain", "delay", "hours", "rest", "nearby", "clock")
    assert "clock" not in get_args(s.ProposalTrigger)  # 시계는 변경안을 만들지 않는다
    assert set(s.DemoClock.model_fields) == {"now", "basis_clock", "frozen"}
    assert set(s.Advisory.model_fields) == {"kind", "place_ids", "until", "text", "simulated", "note"}
    assert not s.Advisory.model_fields["note"].is_required()  # 명세 서버 2차: 단서 문장(서버 값)


def test_old_bodies_still_validate():
    s.ProposalRevise(request_id="r", base_version=0, op="reorder")
    s.ProposalRevise(request_id="r", base_version=0, op="add_stop", rank=1)
    s.EditPlanSlots(op="add_stop", place="박물관")
    via = s.ViaOption(place_id="p", extra_drive_min=3)
    assert (via.stay_min, via.wait_min) == (None, None)


@pytest.mark.parametrize("body", [
    {"op": "move", "rank": 1},                       # to_rank 없음
    {"op": "move", "to_rank": 1},                    # 옮길 곳 없음
    {"op": "move", "place_id": "a", "rank": 1, "to_rank": 2},  # 둘 다
    {"op": "move", "rank": 1, "to_rank": 0},         # 1부터
    {"op": "reorder", "to_rank": 1},                 # to_rank는 move 전용
    {"op": "add_stop", "rank": 1, "to_rank": 1},
    {"op": "fastest", "rank": 1},                    # fastest는 인자 없음
    {"op": "fastest", "place_id": "a"},
])
def test_revise_argument_rules(body):
    with pytest.raises(ValidationError):
        s.ProposalRevise(request_id="r", base_version=0, **body)


def test_edit_plan_slots_follow_the_same_rules():
    assert s.EditPlanSlots(op="move", place="박물관", to_rank=1).to_rank == 1
    s.EditPlanSlots(op="fastest")
    for bad in ({"op": "move", "rank": 2}, {"op": "fastest", "place": "박물관"}, {"op": "reorder", "to_rank": 1}):
        with pytest.raises(ValidationError):
            s.EditPlanSlots(**bad)


def test_advisory_is_not_a_violation():
    advisory = s.Advisory(kind="rain", place_ids=["p"], text="방문지에 비가 와요.", simulated=True)
    proposal_fields = s.ChangeProposal.model_fields
    assert proposal_fields["violations"].annotation == s.List[s.ConditionCheck]
    assert advisory.until is None and advisory.simulated is True


def test_rating_question_is_checked_against_the_mode_only():
    assert core_module.QUESTION_RULES["rating"] == ("mode",)  # 회고는 여행이 끝난 뒤: 진행 중 여행과 비교하지 않는다
    assert "rating" in s.PendingQuestion.model_fields["target_id"].description


def test_generated_contracts_and_bridge_doc():
    types = (ROOT / "contracts" / "types.ts").read_text(encoding="utf-8")
    events = (ROOT / "contracts" / "events.ts").read_text(encoding="utf-8")
    openapi = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    # 정확한 버전 값은 test_schemas 한 곳에서만 본다(다음 버전에서 여기가 깨지지 않게).
    version = s.CONTRACT_VERSION
    assert version in types and version in events and openapi["info"]["version"] == version
    assert "/v1/demo/clock" in openapi["paths"]
    assert {"to_rank"} <= set(openapi["components"]["schemas"]["ProposalRevise"]["properties"])
    assert {"detour", "advisories"} <= set(openapi["components"]["schemas"]["ChangeProposal"]["properties"])
    assert "export interface Advisory" in types and "export interface DemoClock" in types
    bridge = (ROOT / "contracts" / "BRIDGE.md").read_text(encoding="utf-8")
    assert "## 계약 1.6" in bridge and "/v1/demo/clock" in bridge and "to_rank" in bridge


# --- 지시문·LLM 모양 스냅샷(1.5.3과 같다) ------------------------------------------------------------


def current_shape():
    return json.loads(json.dumps({
        "system_prompt": llm_prompt.SYSTEM_PROMPT,
        "plain_output_guide": llm_prompt.plain_output_guide(),
        "llm_schema": llm_schema.llm_schema(),
        "per_intent_schema": llm_schema.per_intent_schema(),
    }, ensure_ascii=False))


def test_llm_prompt_and_shape_are_the_same_as_1_5_3():
    assert current_shape() == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_rule_only_values_are_not_in_the_llm_shape():
    text = json.dumps(llm_schema.llm_schema(), ensure_ascii=False)
    assert '"move"' not in text and '"fastest"' not in text and "to_rank" not in text
    assert llm_schema.RULE_ONLY == {("EditPlanSlots", "op"): ("move", "fastest")}
    assert llm_schema.FIELD_KINDS[("EditPlanSlots", "to_rank")] == "server"


@pytest.mark.parametrize("op", ["move", "fastest", "MOVE"])
def test_llm_cannot_give_rule_only_ops(op):
    out = llm_schema.to_llm_output(s.IntentType.EDIT_PLAN, {"op": "reorder"})
    out["intent"]["slots"]["op"] = op
    with pytest.raises((llm_schema.LlmShapeError, llm_schema.LlmSlotError)):
        llm_schema.parse_llm_output(out)
    with pytest.raises((llm_schema.LlmShapeError, llm_schema.LlmSlotError)):
        llm_schema.parse_llm_output(out, lenient=True)


def test_llm_cannot_send_to_rank():
    out = llm_schema.to_llm_output(s.IntentType.EDIT_PLAN, {"op": "reorder"})
    out["intent"]["slots"]["to_rank"] = "1"
    with pytest.raises(llm_schema.LlmShapeError):
        llm_schema.parse_llm_output(out)


# --- move·fastest(버튼) --------------------------------------------------------------------------------


def drafted(http, count=3):
    """귀가 18:00 조건으로 추천받아 앞 count곳으로 만든 코스 초안."""
    demo = Demo(http)
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("c16-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}],
    }).raise_for_status()
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = [c["id"] for c in sorted(listed["candidates"], key=lambda c: c["rank"])][:count]
    return demo, demo.draft(ids, listed["list_version"])


def revise(demo, proposal, request_id=None, **body):
    return demo.http.post("/v1/proposals/%s/revise" % proposal["id"], json={
        "request_id": request_id or new_id("c16"), "base_version": proposal["base_version"], **body})


def stops(proposal):
    return [x["place_id"] for x in proposal["proposed"]["stops"]]


def status(proposal_id):
    with main.core.store.transaction():
        return main.core.store.get_proposal(proposal_id).status


def open_ids(demo):
    return [p.id for p in main.core.proposals(demo.trip_id) if p.status == "open"]


def engine_plan(demo, proposal, order, fixed):
    """같은 원장·위치로 엔진 plan_best를 직접 부른 결과(서버 숫자와 비교한다)."""
    ledger = s.ConditionLedger.model_validate(demo.ledger())
    call = Call(ledger)
    course = to_engine_itinerary(s.Itinerary.model_validate(proposal["proposed"]))
    by_id = {x.place_id: x for x in course.stops}
    inputs = [PlanStopInput(place=call.places[i], dwell=by_id[i].dwell, required=by_id[i].required) for i in order]
    return call.engine.plan_best(inputs, call.position, call.ctx.home, call.snapshot, course.id, course.version + 1,
                                 fixed_order=fixed).itinerary


def same_minute(a, b):
    a = s.Itinerary.model_validate({"id": "x", "version": 1, "status": "draft", "stops": [], "condition_version": 1,
                                    "return_eta": a, "checks": []}).return_eta if isinstance(a, str) else a
    return abs((a - b).total_seconds()) < 60


@pytest.mark.parametrize("body", [{"rank": 3, "to_rank": 1}, {"place_id": None, "to_rank": 1}])
def test_move_puts_the_stop_at_to_rank_and_keeps_that_order(http, body):
    demo, old = drafted(http)
    before = stops(old)
    assert len(before) == 3
    if "place_id" in body:
        body = {"place_id": before[2], "to_rank": 1}
    response = revise(demo, old, op="move", **body)
    assert response.status_code == 200, response.text
    new = response.json()["proposal"]
    assert stops(new) == [before[2], before[0], before[1]]
    assert (new["status"], new["trigger"], new["base_version"]) == ("open", "user", 0)
    assert status(old["id"]) == "stale" and open_ids(demo) == [new["id"]]
    # 숫자는 엔진 값 그대로(그 순서 고정 계산)
    expected = engine_plan(demo, old, stops(new), fixed=True)
    assert same_minute(new["proposed"]["return_eta"], expected.return_eta)
    # 비교는 새 칸 없이 diff의 전후 귀가 예정
    assert {"return_eta_before", "return_eta_after", "return_delta_min"} <= set(new["diff"])
    assert same_minute(new["diff"]["return_eta_after"], expected.return_eta)
    pending = demo.http.get("/v1/sessions/%s" % demo.session).json()["pending_question"]
    assert (pending["kind"], pending["proposal_id"]) == ("approve_proposal", new["id"])


def test_fastest_uses_the_engine_order(http):
    demo, old = drafted(http)
    response = revise(demo, old, op="fastest")
    assert response.status_code == 200, response.text
    new = response.json()["proposal"]
    expected = engine_plan(demo, old, stops(old), fixed=False)
    assert stops(new) == [x.place_id for x in expected.stops]
    assert same_minute(new["proposed"]["return_eta"], expected.return_eta)
    assert new["reason"] == "빠른 순서로 바꾸기" and status(old["id"]) == "stale"
    # 처음 초안이 이미 엔진 순서라 순서는 그대로다: 화면은 order_changed=false로 "이미 그 순서"를 알린다(BRIDGE.md)
    assert stops(new) == stops(old) and new["diff"]["order_changed"] is False


def test_fastest_undoes_a_worse_move(http):
    """처음 초안은 이미 가장 좋은 순서라 바로 fastest를 하면 순서가 그대로다. move로 순서를 나쁘게 만든 뒤
    fastest가 엔진 순서(원래 순서)로 되돌리고 귀가가 당겨지는지 본다."""
    demo, old = drafted(http)
    before = stops(old)
    assert before == [x.place_id for x in engine_plan(demo, old, before, fixed=False).stops]  # 출발점이 가장 좋은 순서
    worse = revise(demo, old, op="move", rank=1, to_rank=3).json()["proposal"]
    assert stops(worse) == [before[1], before[2], before[0]]
    assert worse["diff"]["return_delta_min"] > 0  # 나빠졌다(귀가가 늦어짐)
    response = revise(demo, worse, op="fastest")
    assert response.status_code == 200, response.text
    back = response.json()["proposal"]
    assert stops(back) == before and back["diff"]["order_changed"] is True
    assert back["diff"]["return_delta_min"] < 0  # 귀가가 당겨졌다
    assert same_minute(back["proposed"]["return_eta"], s.Itinerary.model_validate(old["proposed"]).return_eta)
    assert status(worse["id"]) == "stale" and open_ids(demo) == [back["id"]]


def test_move_refuses_a_draft_made_before_a_visit(http):
    """초안을 연 뒤 출발해 그 초안의 방문지를 다녀왔으면 순번 기준(초안의 visited)이 어긋난다: 고치지 않는다."""
    from test_mvp_flow import confirmed_outdoor_course, recommended
    demo = confirmed_outdoor_course(http)
    listed = recommended(demo)
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    picks = ["fx-gallery", "fx-riverwalk"] + [p for p in ids if p not in ("fx-gallery", "fx-riverwalk")][:1]
    draft = demo.draft([ids[p] for p in picks], listed["list_version"])
    first = demo.post("/v1/trips/%s/depart" % demo.trip_id)  # 확정본 첫 방문지(초안에도 있다)를 다녀왔다
    assert first["progress"]["stop_index"] == 1
    response = revise(demo, draft, op="move", rank=3, to_rank=1)
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert "다녀온 곳" in response.json()["message"] and status(draft["id"]) == "open"


@pytest.mark.parametrize("body, code", [
    ({"op": "move", "rank": 4, "to_rank": 1}, (422, "VALIDATION_ERROR")),
    ({"op": "move", "rank": 1, "to_rank": 4}, (422, "VALIDATION_ERROR")),
    ({"op": "move", "place_id": "fx-nowhere", "to_rank": 1}, (422, "VALIDATION_ERROR")),
    ({"op": "move", "rank": 1}, (422, "VALIDATION_ERROR")),
    ({"op": "fastest", "rank": 1}, (422, "VALIDATION_ERROR")),
    ({"op": "move", "rank": 1, "to_rank": 2, "base_version": 3}, (409, "STALE_VERSION")),
])
def test_refused_moves_change_nothing(http, body, code):
    demo, old = drafted(http)
    response = revise(demo, old, **body)
    assert (response.status_code, response.json()["code"]) == code, response.text
    assert status(old["id"]) == "open" and open_ids(demo) == [old["id"]]


@pytest.mark.parametrize("body", [{"op": "fastest"}, {"op": "move", "rank": 1, "to_rank": 1}])
def test_one_stop_cannot_be_reordered(http, body):
    demo, old = drafted(http, count=1)
    response = revise(demo, old, **body)
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert status(old["id"]) == "open"


def test_move_is_idempotent_by_request_id(http):
    demo, old = drafted(http)
    first = revise(demo, old, request_id="c16-same", op="move", rank=2, to_rank=1)
    again = revise(demo, old, request_id="c16-same", op="move", rank=2, to_rank=1)
    assert first.status_code == again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["proposal"]["id"] == first.json()["proposal"]["id"]
    assert len(open_ids(demo)) == 1
    other = revise(demo, old, request_id="c16-same", op="fastest")  # 같은 ID, 다른 본문
    assert other.status_code == 409


def test_move_and_fastest_racing_on_one_draft_open_only_one(http):
    """둘이 같은 초안을 읽고 동시에 계산한다. 먼저 반영한 것만 열리고 늦은 것은 PROPOSAL_NOT_OPEN이다."""
    demo, old = drafted(http)
    proposal = s.ChangeProposal.model_validate(old)
    move = s.ProposalRevise(request_id="c16-race-1", base_version=0, op="move", rank=3, to_rank=1)
    fastest = s.ProposalRevise(request_id="c16-race-2", base_version=0, op="fastest")

    async def both(first, second):
        return await asyncio.gather(main.core.revise(proposal.id, first, main.fixed_revise),
                                    main.core.revise(proposal.id, second, main.fixed_revise), return_exceptions=True)

    results = asyncio.run(both(move, fastest))
    opened = [r for r in results if isinstance(r, s.ProposalResult)]
    failed = [r for r in results if isinstance(r, ApiError)]
    assert len(opened) == 1 and len(failed) == 1 and failed[0].code == s.ErrorCode.PROPOSAL_NOT_OPEN
    assert open_ids(demo) == [opened[0].proposal.id]


def test_late_move_after_approval_does_not_reopen(http, monkeypatch):
    """계산하는 동안 초안이 승인되면 늦게 끝난 move는 새 초안을 열지 않는다(확정은 승인 게이트 하나)."""
    demo, old = drafted(http)
    proposal = s.ChangeProposal.model_validate(old)
    real = main.fixed_revise
    approved = {}

    def slow(*args, **kwargs):
        approved["itinerary"] = demo.approve(old)  # 계산 중에 승인
        return real(*args, **kwargs)

    body = s.ProposalRevise(request_id="c16-late", base_version=0, op="move", rank=2, to_rank=1)
    with pytest.raises(ApiError) as error:
        asyncio.run(main.core.revise(proposal.id, body, slow))
    assert error.value.code in (s.ErrorCode.PROPOSAL_NOT_OPEN, s.ErrorCode.STALE_VERSION)
    assert approved["itinerary"]["version"] == 1 and open_ids(demo) == []


def test_old_four_argument_revise_functions_still_work(http):
    """기존 호출 모양(op, 초안, 원장, place_id)의 M5 함수도 그대로 돈다: to_rank는 move일 때만 넘긴다."""
    demo, old = drafted(http)
    proposal = s.ChangeProposal.model_validate(old)
    seen = []

    def four(op, itinerary, snapshot, place_id):
        seen.append(op)
        return stubs.load("m5").revise_draft(op, itinerary, snapshot, place_id)

    body = s.ProposalRevise(request_id="c16-four", base_version=0, op="fastest")
    asyncio.run(main.core.revise(proposal.id, body, four))
    assert seen == ["fastest"]


@pytest.mark.parametrize("stub_mode", ["1", ""])
def test_stub_m5_moves_without_recomputing(monkeypatch, stub_mode):
    monkeypatch.setenv("STUB_MODE", stub_mode)
    m5 = stubs.load("m5")
    itinerary = s.Itinerary.model_validate(m5.plan(["a", "b", "c"], ledger_stub()).model_dump(mode="json"))
    ids = [x.place_id for x in itinerary.stops]
    if len(ids) < 2:
        pytest.skip("stub 일정의 방문지가 둘 미만")
    moved = m5.revise_draft("move", itinerary, ledger_stub(), ids[-1], to_rank=1)
    assert [x.place_id for x in moved["proposed"].stops] == [ids[-1]] + ids[:-1]
    fastest = m5.revise_draft("fastest", itinerary, ledger_stub())
    assert [x.place_id for x in fastest["proposed"].stops] == ids
    assert m5.revise_draft("reorder", itinerary, ledger_stub(), None)["proposed"].stops[0].place_id == ids[-1]


def ledger_stub():
    return s.ConditionLedger.model_validate({"trip_id": "t", "version": 1, "conditions": []})


# --- 말(edit_plan, 규칙 전용 값) -------------------------------------------------------------------------


@pytest.mark.pipeline
def test_a_rule_move_gives_the_same_draft_as_the_button(http, monkeypatch):
    """지금은 move를 내는 말 규칙이 없다. 규칙이 낸 의도라고 가정하고 같은 연산을 타는지 본다."""
    m2 = stubs.load("m2")
    real = m2.understand

    async def understand(text, ctx):
        if text == "세 번째를 맨 앞으로":
            return s.Intent(type=s.IntentType.EDIT_PLAN, slots={"op": "move", "rank": 3, "to_rank": 1},
                            confidence=1.0, source="rule")
        return await real(text, ctx) if asyncio.iscoroutinefunction(real) else real(text, ctx)

    monkeypatch.setattr(m2, "understand", understand)
    spoken, old = drafted(http)
    reply = spoken.say("세 번째를 맨 앞으로")
    [new] = [p for p in main.core.proposals(spoken.trip_id) if p.status == "open"]
    assert reply.pending_question.proposal_id == new.id
    if new.violations:  # 옮긴 순서가 영업시간에 걸리면 숨기지 않고 확정 질문에 말한다
        assert reply.template_id.startswith("ask.confirm_course.")
    else:
        assert reply.template_id == "revise.reordered"
    pressed, other = drafted(http)
    button = revise(pressed, other, op="move", rank=3, to_rank=1).json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)
    assert status(old["id"]) == "stale"


@pytest.mark.pipeline
@pytest.mark.parametrize("slots", [{"op": "move", "rank": 3, "to_rank": 1}, {"op": "fastest"},
                                   {"op": "reorder", "rank": 3, "to_rank": 1}])
def test_llm_source_cannot_use_rule_only_values_in_the_pipeline(http, monkeypatch, slots):
    """LLM 모양(llm_schema)을 거치지 않고 source=llm 의도가 바로 들어와도 규칙 전용 값은 쓰지 않고 되묻는다."""
    m2 = stubs.load("m2")
    real = m2.understand

    async def understand(text, ctx):
        if text == "순서 바꿔줘":
            return s.Intent(type=s.IntentType.EDIT_PLAN, slots=slots, confidence=0.8, source="llm")
        return await real(text, ctx) if asyncio.iscoroutinefunction(real) else real(text, ctx)

    monkeypatch.setattr(m2, "understand", understand)
    demo, old = drafted(http)
    reply = demo.say("순서 바꿔줘")
    assert reply.pending_question is None or reply.pending_question.proposal_id in (None, old["id"])
    assert status(old["id"]) == "open" and open_ids(demo) == [old["id"]]  # 새 초안이 열리지 않았다
    [metric] = [e for e in main.core.metrics.all() if e.type == "turn_completed"][-1:]
    assert metric.payload["fallback_reason"] == "llm_invalid_slots"
    assert metric.payload["invalid_slots"]["intent"] == "edit_plan"


# --- 시연 시계 읽기(주입은 tests/test_demo_clock.py) -----------------------------------------------


def test_demo_clock_frozen(http, monkeypatch):
    monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    demo = Demo(http)
    before = dict(contexts._trips)
    body = http.get("/v1/demo/clock", params={"session_id": demo.session}).json()
    assert body == {"now": MORNING.isoformat(), "basis_clock": "sim", "frozen": True}
    assert contexts._trips == before  # 읽기만: 문맥·시계를 만들지 않는다


def test_demo_clock_running_and_real(http, monkeypatch):
    demo = Demo(http)
    body = http.get("/v1/demo/clock", params={"session_id": demo.session}).json()
    assert (body["basis_clock"], body["frozen"]) == ("sim", False)
    monkeypatch.delenv("TRAVEL_SIM_START")
    body = http.get("/v1/demo/clock", params={"session_id": "c16-nobody"}).json()
    assert (body["basis_clock"], body["frozen"]) == ("real", False)
    assert http.get("/v1/demo/clock").status_code == 422  # session_id 필수


def test_demo_clock_reads_the_trip_context_clock(http, monkeypatch):
    monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    demo, _ = drafted(http)  # 계산했으므로 여행 문맥(과 멈춘 시연 시계)이 있다
    ctx = contexts._trips[demo.trip_id]
    assert ctx.sim is not None and ctx.sim.paused
    body = http.get("/v1/demo/clock", params={"session_id": demo.session}).json()
    assert body == {"now": MORNING.isoformat(), "basis_clock": "sim", "frozen": True}
