"""216곳(전국) 시연에서 주행 중 제안이 가까운 곳에 머물고, 코스와 상황 변경안을 고칠 수 있는지. 숫자는 고정하지 않고 규칙만 본다."""
import pytest

from test_places216_scene import Screen, clean, http  # noqa: F401  (같은 시연 프로필·화면 호출)
from travel.providers.fixture import load_fixture

PLACES = {p["place_id"]: p for p in load_fixture("places216.json")["places"]}


def region(place_id):
    return PLACES[place_id]["provenance"]["course_id"]


def course(http):
    """경주를 고른 여행(집 = 태화강역), 귀가 18시, 가까운 3곳으로 만든 초안."""
    screen = Screen(http)
    screen.ensure_trip("경주")
    said = screen.post(screen.url + "destination", {"base_version": screen.ledger, "query": "경주"})
    screen.ledger = said["ledger"]["version"]
    listing = screen.save_plan("18:00")
    near = sorted((c for c in listing["candidates"] if c["place"]["region"] == "경주"), key=lambda c: c["travel_min"])
    picked = [c["id"] for c in near[:3]]
    drafted = screen.post("/v1/itineraries", {"trip_id": screen.trip, "candidate_ids": picked,
                                              "list_version": listing["list_version"]})["proposal"]
    return screen, listing, drafted


def approve(screen, proposal):
    return screen.post("/v1/proposals/%s/decision" % proposal["id"], {
        "base_version": proposal["base_version"], "decision": "approve", "input_mode": "touch"})["itinerary"]


def opened(http, screen, kind, params):
    screen.post("/v1/demo/inject", {"trip_id": screen.trip, "kind": kind, "params": params})
    return http.get("/v1/sessions/%s/snapshot" % screen.session).json()["open_proposals"]


def test_a_place_can_be_removed_and_places_to_add_are_offered(http):
    screen, _, drafted = course(http)
    gone = drafted["proposed"]["stops"][0]["place_id"]
    shorter = screen.post("/v1/proposals/%s/revise" % drafted["id"], {
        "base_version": drafted["base_version"], "op": "remove_stop", "place_id": gone})["proposal"]
    assert gone not in [s["place_id"] for s in shorter["proposed"]["stops"]] and shorter["via_options"]


@pytest.mark.parametrize("kind", ["nearby", "rest"])
def test_no_far_away_suggestion_while_driving(http, kind):
    screen, _, drafted = course(http)
    approve(screen, drafted)
    assert opened(http, screen, kind, {}) == []   # 30km 안에 일정에 없는 찜도 카페도 없다: 먼 곳을 내지 않는다


def test_an_early_closing_is_replaced_by_a_place_close_by(http):
    screen, _, drafted = course(http)
    first = approve(screen, drafted)["stops"][0]["place_id"]
    proposal, = opened(http, screen, "hours", {"place_id": first, "close": "10:40"})
    ids = [s["place_id"] for s in proposal["proposed"]["stops"]]
    assert first not in ids and len(ids) == 3 and {region(i) for i in ids} == {region(first)}


def test_a_change_opened_while_driving_can_be_edited_and_approved(http):
    """주행 중 조기 마감 변경안: 방문지를 빼면 더할 곳이 다시 나오고, 더한 뒤 승인된다. 들른 곳은 그대로 남는다."""
    screen, _, drafted = course(http)
    booked = approve(screen, drafted)
    screen.post(screen.url + "depart", {"base_version": booked["version"]})   # 첫 방문지를 다녀왔다
    visited, closing, last = [s["place_id"] for s in booked["stops"]]
    proposal, = opened(http, screen, "hours", {"place_id": closing, "close": "10:40"})
    assert proposal["trigger"] == "hours" and proposal["via_options"] is not None

    def revise(target, body):
        return screen.post("/v1/proposals/%s/revise" % target["id"], {"base_version": target["base_version"], **body})["proposal"]

    left = [s["place_id"] for s in proposal["proposed"]["stops"] if not s["visited"]]
    shorter = revise(proposal, {"op": "remove_stop", "place_id": left[-1]})
    longer = revise(shorter, {"op": "add_stop", "place_id": shorter["via_options"][0]["place_id"]})
    final = approve(screen, longer)["stops"]
    assert final[0]["place_id"] == visited and final[0]["visited"] and closing not in [s["place_id"] for s in final]
    assert shorter["via_options"][0]["place_id"] in [s["place_id"] for s in final]
