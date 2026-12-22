"""216곳(전국) 시연에서 추천 코스와 주행 중 제안이 가까운 곳에 머무는지. 숫자는 고정하지 않고 규칙만 본다."""
import pytest

from test_places216_scene import Screen, clean, http  # noqa: F401  (같은 시연 프로필·화면 호출)
from travel import region_first
from travel.context import contexts
from travel.engine.conditions import haversine_m
from travel.engine.policy import DEFAULT_POLICY
from travel.providers.fixture import load_fixture

PLACES = {p["place_id"]: p for p in load_fixture("places216.json")["places"]}


def region(place_id):
    return PLACES[place_id]["provenance"]["course_id"]


def course(http):
    """출발 지역을 고르지 않은 여행(집 = 태화강역), 귀가 18시, 서버가 고른 코스를 승인한 상태."""
    screen = Screen(http)
    screen.ensure_trip()
    listing = screen.save_plan("18:00")
    drafted = screen.post("/v1/itineraries", {"trip_id": screen.trip, "candidate_ids": listing["course_pick"],
                                              "list_version": listing["list_version"]})["proposal"]
    return screen, listing, drafted


def approve(screen, proposal):
    return screen.post("/v1/proposals/%s/decision" % proposal["id"], {
        "base_version": proposal["base_version"], "decision": "approve", "input_mode": "touch"})["itinerary"]


def opened(http, screen, kind, params):
    screen.post("/v1/demo/inject", {"trip_id": screen.trip, "kind": kind, "params": params})
    return http.get("/v1/sessions/%s/snapshot" % screen.session).json()["open_proposals"]


def test_candidates_stay_within_the_day_trip_radius_when_no_region_is_chosen(http):
    screen, listing, _ = course(http)
    home = contexts.get(screen.trip).home
    from travel.engine.schemas import GeoPoint
    far = [c["place"]["name"] for c in listing["candidates"]
           if haversine_m(home, GeoPoint(**PLACES[c["place_id"]]["location"])) > DEFAULT_POLICY.discover_radius_m]
    assert listing["candidates"] and far == []


def test_the_picked_course_stays_in_one_region_and_keeps_the_return_time(http):
    _, _, drafted = course(http)
    stops = drafted["proposed"]["stops"]
    assert len(stops) == 3 and len({region(s["place_id"]) for s in stops}) == 1
    assert [c["key"] for c in drafted["violations"]] == []


def test_a_chosen_region_still_wins_over_the_radius(http):
    screen = Screen(http)
    screen.ensure_trip("제천")
    screen.save_return_by("21:00")
    screen.post(screen.url + "destination", {"base_version": screen.ledger, "query": "제천"})
    ledger = http.get(screen.url + "conditions").json()["version"]
    listing = screen.post(screen.url + "recommend", {"base_version": ledger})
    assert {c["place"]["region"] for c in listing["candidates"][:3]} == {"제천"}


def test_removing_a_stop_makes_room_to_add_another(http):
    screen, _, drafted = course(http)
    assert not drafted["via_options"]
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


def test_region_grouping_is_off_without_the_flag(monkeypatch):
    monkeypatch.setattr(region_first, "regions", lambda: None)
    assert region_first.together(["a", "b", "c", "d"], 3) == ["a", "b", "c"]
    assert region_first.saved_in(["x"], None, object(), 1) == ["x"]
