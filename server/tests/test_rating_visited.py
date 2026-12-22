"""회고(평가) 질문과 마무리 화면의 "들른 곳"은 주행 중 고친 코스(더한 곳 포함, 뺀 곳 제외)를 따른다(2026-12-22 주인 보고).

명세 시연 세계(TRAVEL_DEMO_SCENARIO=spec): 확정 → 첫 곳 출발 → 주행 중 변경안을 고쳐(빼기·더하기) 승인 → 남은 곳 출발 →
여행 끝내기. 회고 보기와 TripSummary.visits가 실제로 다녀온 곳(고친 코스에서 출발까지 한 곳)인지 본다.
"""

import pytest

from app import main
from test_mvp_flow import inject
from test_spec_flow import confirmed_with_rain_reconfirm, http, proposal, record  # noqa: F401 (http: 고정 장치)
from test_spec_profile import clean  # noqa: F401 (autouse)
from test_server_revise import wide_corridor  # noqa: F401 (고정 장치)

pytestmark = pytest.mark.pipeline


def revise(demo, target, op, place_id):
    response = demo.http.post("/v1/proposals/%s/revise" % target.id, json={
        "request_id": "rv-%s-%s" % (op, place_id), "base_version": target.base_version, "op": op, "place_id": place_id})
    assert response.status_code == 200, response.text
    return proposal(response.json()["proposal"]["id"])


def approve(demo, target):
    response = demo.http.post("/v1/proposals/%s/decision" % target.id, json={
        "request_id": "ap-" + target.id, "base_version": target.base_version, "decision": "approve", "input_mode": "touch"})
    assert response.status_code == 200, response.text
    return response.json()["itinerary"]


def edited_while_driving(http):
    """첫 곳을 다녀온 뒤 둘째 곳 조기 마감 변경안이 열리면 남은 곳 하나를 빼고 경유지를 하나 더해 승인한다."""
    demo, _ = confirmed_with_rain_reconfirm(http)
    first = record(demo).itineraries[record(demo).trip.itinerary_version]
    demo.post("/v1/trips/%s/depart" % demo.trip_id)  # 첫 곳을 다녀왔다
    visited, closing, last = [s.place_id for s in first.stops]
    assert inject(demo, kind="hours", params={"place_id": closing, "close": "10:40"}).status_code == 200
    with main.core.store.transaction():
        [opened] = [p for p in main.core.store.proposals_for_trip(demo.trip_id) if p.status == "open" and p.trigger == "hours"]
    left = [s.place_id for s in opened.proposed.stops if not s.visited]
    shorter = revise(demo, opened, "remove_stop", left[-1])
    added = shorter.via_options[0].place_id
    longer = revise(demo, shorter, "add_stop", added)
    final = [s["place_id"] for s in approve(demo, longer)["stops"]]
    return demo, first, final, added


def test_rating_and_visits_follow_the_course_edited_while_driving(http):
    demo, first, final, added = edited_while_driving(http)
    assert added in final and final != [s.place_id for s in first.stops]
    trip = record(demo).trip
    for _ in range(len(final) - trip.progress.stop_index):  # 남은 곳을 모두 다녀온다
        demo.post("/v1/trips/%s/depart" % demo.trip_id)
    ended = demo.post("/v1/trips/%s/end" % demo.trip_id)
    summary = ended.json() if hasattr(ended, "json") else ended
    visits = [v["place_id"] for v in summary["visits"]]
    assert visits == final  # 마무리 화면의 "오늘 들른 곳"
    rated = [c["value"].split(":", 1)[1] for c in summary["reply"]["pending_question"]["choices"] if c["value"] != "skip"]
    assert list(dict.fromkeys(rated)) == final  # 회고 보기(again·good)도 같은 곳·같은 순서


# --- 코스 초안(코스 비교 화면 → [코스 확인] → 초안 화면)에서 빼고 더한 뒤 승인 (기본 세계, 2026-12-22 주인 답) ---------------


def test_rating_and_visits_follow_the_draft_edited_before_approval(monkeypatch, wide_corridor):  # noqa: F811
    import test_server_revise as sr
    from fastapi.testclient import TestClient

    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", sr.MORNING.isoformat())
    monkeypatch.setenv("TRAVEL_DEMO_FLOW", "spec")
    main.state.clear()
    with TestClient(main.app) as client:
        demo, draft = sr.drafted(client)
        first = sr.stops(draft)
        shorter = sr.revise(demo, draft, op="remove_stop", place_id=first[-1]).json()["proposal"]
        assert shorter["via_options"], "빼고 나면 경유 후보가 와야 한다"
        added = shorter["via_options"][0]["place_id"]
        longer = sr.revise(demo, shorter, op="add_stop", place_id=added).json()["proposal"]
        approved = client.post("/v1/proposals/%s/decision" % longer["id"], json={
            "request_id": "ap-draft", "base_version": longer["base_version"], "decision": "approve", "input_mode": "touch"})
        assert approved.status_code == 200, approved.text
        final = [s["place_id"] for s in approved.json()["itinerary"]["stops"]]
        assert added in final and first[-1] not in final
        for _ in final:
            demo.post("/v1/trips/%s/depart" % demo.trip_id)
        summary = demo.post("/v1/trips/%s/end" % demo.trip_id)
        assert [v["place_id"] for v in summary["visits"]] == final
        rated = [c["value"].split(":", 1)[1] for c in summary["reply"]["pending_question"]["choices"] if c["value"] != "skip"]
        assert list(dict.fromkeys(rated)) == final



# --- 코스 비교 화면(초안 전)에서 말로 한 빼기·추가(2026-12-22 주인 답: 말로 했다, 여행 기록에 첨성대 1곳) ---------------------
# 초안이 없을 때 서버는 이 말로 코스를 바꾸지 못한다. 화면이 [코스 확인]과 같은 길로 초안을 먼저 만들고 같은 말을 다시 보낸다
# (web/demo/travel.js, travel.test.js). 여기서는 그 서버 쪽: 안내 문장, 초안을 만든 뒤의 같은 말, 승인 없이는 확정이 안 바뀜.


def sr_proposal(draft):
    with main.core.store.transaction():
        return main.core.store.get_proposal(draft["id"])


def listed(sr, client):
    """귀가 18:00 조건으로 추천받은 목록(코스 비교 화면에 해당, 초안 없음)."""
    demo = sr.Demo(client)
    demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": sr.new_id("rt-cond"), "base_version": demo.ledger()["version"],
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).raise_for_status()
    return demo, demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])


@pytest.fixture
def spoken_world(monkeypatch, wide_corridor):  # noqa: F811
    import test_server_revise as sr
    from fastapi.testclient import TestClient

    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", sr.MORNING.isoformat())
    main.state.clear()
    with TestClient(main.app) as client:
        yield sr, client


@pytest.mark.parametrize("said", ["가상 전시관 빼 줘", "가상 오일장 추가해 줘", "가상 오일장도 넣어 줘"])
def test_named_edit_without_a_draft_says_confirm_the_course_first_and_changes_nothing(spoken_world, said):
    sr, client = spoken_world
    demo, listed_ = listed(sr, client)
    before = demo.ledger()["version"]
    reply = demo.say(said, list_version=listed_["list_version"])
    assert (reply.template_id, reply.text) == ("revise.no_draft.named", "먼저 코스를 확인해 주세요. 그다음에 빼거나 더할 수 있어요.")
    assert reply.pending_question is None
    assert main.core.proposals(demo.trip_id) == [] and sr.version(demo) == 0 and demo.ledger()["version"] == before


def test_named_edit_with_a_confirmed_course_and_no_draft_is_not_the_new_sentence(spoken_world):
    """확정본이 있으면(주행 중) "먼저 코스를 확인해 주세요."는 틀린 말이다: 예전 그대로."""
    sr, client = spoken_world
    demo, draft = sr.drafted(client)
    approve(demo, sr_proposal(draft))
    reply = demo.say("가상 전시관 빼 줘")
    assert reply.template_id != "revise.no_draft.named"
    assert sr.version(demo) == 1


def test_a_waiting_question_keeps_its_answer_path(spoken_world):
    """걸린 질문이 있으면 안내로 가로채지 않는다(그 질문의 몫)."""
    sr, client = spoken_world
    demo, listed_ = listed(sr, client)
    first = sorted(listed_["candidates"], key=lambda c: c["rank"])[0]["id"]
    draft = demo.draft([first], listed_["list_version"])  # 초안이 열리면 이 말은 초안 고치기다(안내가 아니다)
    reply = demo.say("가상 전시관 빼 줘", proposal_id=draft["id"])
    assert reply.template_id != "revise.no_draft.named"


def test_screen_path_card_draft_then_the_same_words_then_approval_then_the_record(spoken_world):
    """화면 길 그대로: 카드 두 곳으로 초안([코스 확인]) → 같은 말("가상 전시관 빼 줘") → 새 초안, 확정은 그대로 →
    "응"(승인 질문의 답) → 확정 → 출발 → 여행 끝내기. 여행 기록(확정 코스)과 종료 요약이 뺀 코스를 따른다."""
    sr, client = spoken_world
    demo, draft = sr.drafted(client)
    first = sr.stops(draft)
    gone = [s for s in draft["proposed"]["stops"] if s["place_id"] == first[-1]][0]["place"]["name"]
    reply = demo.say(gone + " 빼 줘", proposal_id=draft["id"])
    assert reply.template_id == "revise.removed" and reply.pending_question.kind == "approve_proposal"
    assert sr.version(demo) == 0  # 승인 없이는 확정되지 않는다
    [new] = [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]
    assert [s.place_id for s in new.proposed.stops] == first[:-1]
    assert sr.status(draft["id"]) == "stale"  # 화면의 [승인하고 출발]이 옛 초안을 눌러도 확정되지 않는다
    late = client.post("/v1/proposals/%s/decision" % draft["id"], json={
        "request_id": sr.new_id("rt-late"), "base_version": 0, "decision": "approve", "input_mode": "touch"})
    assert (late.status_code, late.json()["code"]) == (409, "PROPOSAL_NOT_OPEN")
    assert demo.say("응", proposal_id=new.id).template_id == "ack.approved.course"
    with main.core.store.transaction():
        confirmed = main.core.store.get_trip(demo.trip_id).itineraries[sr.version(demo)]
    final = [s.place_id for s in confirmed.stops]
    assert final == first[:-1]
    for _ in final:
        demo.post("/v1/trips/%s/depart" % demo.trip_id)
    demo.post("/v1/trips/%s/end" % demo.trip_id)
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
    assert [s.place_id for s in record.itineraries[record.trip.itinerary_version].stops] == final
    assert first[-1] not in final
