"""분위기(mood)가 추천 순위와 이유만 바꾼다. STUB_MODE=m3,m7(실제 엔진, 양평 fixture), TRAVEL_SIM_START 2026-12-19 10:00."""

import pytest
from fastapi.testclient import TestClient

import schemas as s
import stubs
from app import main
from test_mvp_demo import MORNING, Demo, new_id

HOME_SET = ["fx-bakery", "fx-gallery"]  # 찜 2곳은 늘 앞 묶음이다
PLAIN = HOME_SET + ["fx-museum", "fx-cafe", "fx-riverwalk"]
ORDERS = {
    "relaxed": HOME_SET + ["fx-cafe", "fx-museum", "fx-riverwalk"],
    "food": HOME_SET + ["fx-market", "fx-cafe", "fx-museum"],
    "view": HOME_SET + ["fx-riverwalk", "fx-cafe", "fx-museum"],
    "culture": ["fx-gallery", "fx-bakery", "fx-museum", "fx-cafe", "fx-riverwalk"],
}
YANGPYEONG = {"place_id": "fx-dest-양평", "name": "양평", "area": "both"}


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def patch(demo, remove=(), unlimited=(), **conditions):
    sets = [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in conditions.items()]
    sets += [{"key": k, "value": None, "scope": "trip", "source": "touch", "stated_unlimited": True} for k in unlimited]
    return demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": new_id("mood"), "base_version": demo.ledger()["version"], "set": sets, "remove": list(remove)})


def recommend(demo):
    return demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])


def order(listed):
    return [c["place_id"] for c in listed["candidates"]]


def start(http, **conditions):
    demo = Demo(http)
    # 분위기만 보려고 영업시간은 "상관없음"으로 둔다(말하지 않으면 늘 확인해 닫힌 곳이 내려간다)
    patch(demo, unlimited=["hours"], destination=YANGPYEONG, **conditions).raise_for_status()
    return demo


@pytest.mark.parametrize("mood", sorted(ORDERS))
def test_mood_changes_only_ranks_and_reasons(http, mood):
    demo = start(http)
    plain = recommend(demo)
    assert order(plain) == PLAIN
    assert all(c["taste"] == {"score": 0, "reasons": []} for c in plain["candidates"])

    patch(demo, mood=mood).raise_for_status()
    listed = recommend(demo)
    assert order(listed) == ORDERS[mood]
    assert all("mood" not in [x["key"] for x in c["checks"]] for c in listed["candidates"])
    assert all(c["origin"] in ("saved_exact", "preloaded") for c in listed["candidates"][:2])
    for c in listed["candidates"]:
        assert bool(c["taste"]["reasons"]) == (c["taste"]["score"] > 0)
        assert not any(":" in reason for reason in c["taste"]["reasons"])


def test_reasons_say_what_added_to_the_score(http):
    demo = start(http, mood="relaxed")
    tastes = {c["place_id"]: c["taste"] for c in recommend(demo)["candidates"]}
    assert tastes["fx-cafe"] == {"score": 0.8, "reasons": [
        "느긋한 휴식에 어울리는 카페", "느긋한 휴식에 어울리는 걷기 편한 곳"]}
    assert tastes["fx-museum"] == {"score": 0, "reasons": []}


@pytest.mark.parametrize("mood, place_id, reasons", [
    ("culture", "fx-gallery", ["전시·역사에 어울리는 전시 장소"]),
    ("view", "fx-riverwalk", ["풍경·산책에 어울리는 산책 장소"]),
    ("view", "fx-cafe", ["풍경·산책에 어울리는 강변 전망 장소"]),
    ("food", "fx-bakery", ["맛집에 어울리는 빵집", "맛집에 어울리는 베이커리"]),
])
def test_a_reason_is_a_noun_phrase_said_once(http, mood, place_id, reasons):
    demo = start(http, mood=mood)
    tastes = {c["place_id"]: c["taste"]["reasons"] for c in recommend(demo)["candidates"]}
    assert tastes[place_id] == reasons


@pytest.mark.parametrize("clear", [{"remove": ["mood"]}, {"unlimited": ["mood"]}])
def test_clearing_the_mood_restores_the_order(http, clear):
    demo = start(http, mood="view")
    assert order(recommend(demo)) == ORDERS["view"]
    patch(demo, **clear).raise_for_status()
    assert order(recommend(demo)) == PLAIN


def test_a_violating_place_does_not_go_up(http):
    demo = start(http, walking="avoid", mood="view")  # 산책로는 분위기에 가장 맞지만 많이 걸어야 한다
    listed = recommend(demo)
    assert order(listed) == HOME_SET + ["fx-cafe", "fx-museum", "fx-riverwalk"]
    last = listed["candidates"][-1]
    assert last["taste"]["score"] == max(c["taste"]["score"] for c in listed["candidates"])
    assert "violated" in [x["state"] for x in last["checks"]]


@pytest.mark.parametrize("value", ["분위기 좋은", "Relaxed", "", None, [], ["food", "x"], {"food": 1}, 1])
def test_a_value_outside_the_list_changes_nothing(http, value):
    demo = start(http)
    before = demo.ledger()
    response = patch(demo, mood=value, parking=True)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert demo.ledger() == before


def test_stub_m4_has_no_value_check(http, monkeypatch):
    """값 검사는 진짜 M4의 선택 함수(check_conditions)다. stub은 분위기를 쓰지 않으므로 검사하지 않는다."""
    monkeypatch.setenv("STUB_MODE", "")
    demo = start(http)
    patch(demo, mood="분위기 좋은").raise_for_status()
    assert "mood" in [c["key"] for c in demo.ledger()["conditions"]]


def test_destination_with_a_bad_mood_stores_nothing(http):
    demo = Demo(http)
    before = demo.ledger()
    response = http.post("/v1/trips/%s/destination" % demo.trip_id, json={
        "request_id": new_id("mood"), "base_version": before["version"], "query": "양평",
        "set": [{"key": "mood", "value": "조용한", "scope": "trip", "source": "touch"}]})
    assert response.status_code == 422
    assert demo.ledger() == before


@pytest.mark.pipeline
def test_a_bad_mood_from_speech_fails_the_turn(http, monkeypatch):
    async def understand(text, ctx):
        return s.Intent(type=s.IntentType.SET_CONDITION, slots={"conditions": [{"key": "mood", "value": "조용한"}]},
                        confidence=0.95, source="llm")

    monkeypatch.setattr(stubs.load("m2"), "understand", understand)
    demo = Demo(http)
    before = demo.ledger()
    with pytest.raises(AssertionError):  # Demo.say는 턴이 끝까지 가야 답을 돌려준다
        demo.say("조용한 데로")
    assert demo.ledger() == before


def test_mood_does_not_change_the_course_or_its_replacement(http):
    demo = start(http, return_by="18:00", weather={"avoid": "rain"})
    listed = recommend(demo)
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    demo.approve(demo.draft([ids["fx-gallery"], ids["fx-riverwalk"]], listed["list_version"]))

    def rain():
        http.post("/v1/demo/inject", json={"request_id": new_id("mood-rain"), "kind": "rain", "simulated": True,
                                           "params": {"start": "10:00", "end": "16:00", "prob": 90}}).raise_for_status()
        [proposal] = [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]
        return proposal

    def seen(proposal):
        return ([x.place_id for x in proposal.proposed.stops],
                [(x.key, x.state, x.reason_code) for x in proposal.proposed.checks])

    first = rain()
    patch(demo, mood="view").raise_for_status()
    # 조건이 바뀌면 열린 변경안을 닫는 기존 규칙은 mood에도 같다
    assert [p.status for p in main.core.proposals(demo.trip_id) if p.id == first.id] == ["stale"]
    second = rain()
    assert seen(second) == seen(first)
    assert "mood" not in [x.key for x in second.proposed.checks]
