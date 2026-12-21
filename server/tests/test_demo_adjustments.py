"""시연 코스 조정과 승인 시각 재검증."""
from test_places216_scene import Screen, clean, http
from test_mvp_demo import new_id


def test_adjustments_recheck_before_approval(http):
    screen = Screen(http)
    screen.ensure_trip()
    screen.save_plan("21:00")
    ids = [screen.search(name)[0]["place_id"] for name in ("해운대해수욕장", "성심당 본점", "죽녹원")]
    listing = screen.post(screen.url + "recommend", {"base_version": screen.ledger, "include_place_ids": ids})
    pool = {c["place_id"]: c["id"] for c in listing["candidates"]}
    preview = screen.url + "preview"
    drafts = screen.post(preview, {"groups": [ids], "alternatives": list(pool)})
    assert any(d["kind"] == "trim" and d["saved"] > 0 for d in drafts)
    assert len([d for d in drafts if d["kind"] == "drop"]) == 3
    multi = [d for d in drafts if d["kind"] == "multi"]
    assert len(multi) == 3
    order = next(d["order"] for d in multi if d["estimated_ok"] and d["order"][0] in pool)
    assert len(order) == 1
    plan, = screen.post(preview, {"groups": [order], "fixed": True})
    body = dict(trip_id=screen.trip, candidate_ids=[pool[i] for i in order],
                list_version=listing["list_version"], trim=False, expected_return=plan["return_at"])
    url = "/v1/demo/adjusted-course"
    stale = http.post(url, json=dict(body, request_id=new_id("r216"), expected_return="stale"))
    assert 400 <= stale.status_code < 500
    proposal = screen.post(url, body)["proposal"]
    assert screen.decide(proposal, "approve")["itinerary"]["return_eta"] == plan["return_at"]
