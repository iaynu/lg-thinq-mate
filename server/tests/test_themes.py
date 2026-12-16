"""둘러보기 추천 묶음(계약 1.5 Candidate.theme, RecommendResponse.themes). 규칙은 docs/iaynu/themes.md.

엔진 단위 테스트는 경주 fixture(80곳)를 직접 읽고, 서버 흐름 테스트는 TRAVEL_FIXTURE=gyeongju.json(STUB_MODE=m3,m7)로 돈다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import schemas as s
from schemas import MAX_CANDIDATES
from app import core as core_module
from app import main
from test_mvp_demo import MORNING, Demo
from travel.engine import (CandidateInput, EngineSnapshot, PlaceInfo, TasteProfile, TravelEngine, recommend_themed,
                           theme_fits)
from travel.engine.policy import DEFAULT_POLICY, THEMES
from travel.providers import FixtureProviders

KST = timezone(timedelta(hours=9))
TITLES = [t.title for t in THEMES]
GJ = FixtureProviders("gyeongju.json")
PLACES = {p.place_id: p for p in GJ.places}


def snapshot():
    return EngineSnapshot(trip_id="t", conditions_version=1, now=datetime(2026, 12, 19, 10, 0, tzinfo=KST), conditions=[])


def themed(saved=("tour-2658227", "tour-126207"), fixture=GJ):
    engine = TravelEngine(fixture)
    places = {p.place_id: p for p in fixture.places}
    found, _, _ = engine.recommend_for(snapshot(), fixture.points["home"], fixture.points["home"],
                                       [places[i] for i in saved], TasteProfile())
    return found


def by_theme(found):
    out = {}
    for c in found:
        out.setdefault(c.theme, []).append(c)
    return out


def item(place_id, category, drive_s, tags=(), indoor=None, origin="discover"):
    place = PlaceInfo(place_id=place_id, name=place_id, category=category, tags=list(tags))
    if indoor is not None:
        place.indoor.value = indoor
    return CandidateInput(place=place, origin=origin, drive_s=drive_s)


# --- 엔진: 경주 fixture ------------------------------------------------------------


def test_gyeongju_gives_four_themes_of_four():
    found = themed()
    groups = by_theme(found)
    assert list(groups) == TITLES                       # 묶음 순서 = 화면 순서
    assert all(len(g) == DEFAULT_POLICY.theme_size == 4 for g in groups.values())
    assert len(found) == 16
    assert [c.rank for c in found] == list(range(1, 17))  # 카드 번호는 목록 전체에서 1~16


def test_a_place_appears_once_and_its_theme_is_in_the_list():
    found = themed()
    assert len({c.place_id for c in found}) == len(found)
    assert {c.theme for c in found} <= set(TITLES)
    assert all(c.origin in ("saved_exact", "preloaded", "discover") for c in found)


def test_themes_follow_category_rules_on_gyeongju():
    groups = {theme: {PLACES[c.place_id].category for c in g} for theme, g in by_theme(themed()).items()}
    assert groups["바다가 보고 싶은 오늘, 동해안은 어때요?"] == {"해변"}
    assert groups["쉼이 필요한 오늘, 대숲 산책은 어때요?"] <= {"산책", "공원"}
    assert groups["당일치기 여행으로 경주는 어때요?"] <= {"관광지", "시장", "식당"}
    assert groups["비가 오는 오늘, 실내 나들이는 어때요?"] <= {"전시", "문화시설", "쇼핑", "카페", "빵집"}


def test_saved_places_lead_their_theme():
    groups = by_theme(themed())
    assert groups["쉼이 필요한 오늘, 대숲 산책은 어때요?"][0].place_id == "tour-2658227"    # 황리단길(찜, 산책)
    assert groups["당일치기 여행으로 경주는 어때요?"][0].place_id == "tour-126207"    # 첨성대(찜, 관광지)


def test_same_input_gives_the_same_list():
    first, second = themed(), themed()
    assert [(c.place_id, c.theme, c.rank) for c in first] == [(c.place_id, c.theme, c.rank) for c in second]


def test_destination_flow_has_no_theme():
    engine = TravelEngine(GJ)
    found, _, _ = engine.recommend_for(snapshot(), GJ.points["home"], GJ.points["home"], [], TasteProfile(),
                                       destination=GJ.points["gyeongju"])
    assert found and all(c.theme is None for c in found)
    assert len(found) <= DEFAULT_POLICY.max_candidates


# --- 엔진: 규칙 하나씩 ----------------------------------------------------------------


def test_short_theme_keeps_what_it_has_and_empty_theme_is_left_out():
    pool = [item("sea-1", "해변", 100), item("sea-2", "해변", 200), item("hall", "전시", 300)]
    found = recommend_themed(snapshot(), pool, TasteProfile())
    assert [(c.theme, c.place_id) for c in found] == [
        ("비가 오는 오늘, 실내 나들이는 어때요?", "hall"), ("바다가 보고 싶은 오늘, 동해안은 어때요?", "sea-1"), ("바다가 보고 싶은 오늘, 동해안은 어때요?", "sea-2")]
    assert [c.rank for c in found] == [1, 2, 3]


def test_overflow_fills_a_short_theme_that_also_fits():
    """카페 6곳: 가장 맞는 실내 나들이에 4곳, 남은 2곳은 카페도 받는 쉼 묶음으로 간다(장소는 한 번만)."""
    pool = [item("cafe-%d" % i, "카페", 100 * i) for i in range(1, 7)]
    groups = by_theme(recommend_themed(snapshot(), pool, TasteProfile()))
    assert [c.place_id for c in groups["비가 오는 오늘, 실내 나들이는 어때요?"]] == ["cafe-1", "cafe-2", "cafe-3", "cafe-4"]
    assert [c.place_id for c in groups["쉼이 필요한 오늘, 대숲 산책은 어때요?"]] == ["cafe-5", "cafe-6"]


def test_best_fit_goes_first_within_a_theme():
    """묶음 안에서는 찜 → 맞는 정도 → 이동시간 순이다. 가까운 카페보다 먼 전시가 앞이다."""
    pool = [item("cafe", "카페", 100), item("hall", "전시", 900), item("saved-bakery", "빵집", 950, origin="saved_exact")]
    found = recommend_themed(snapshot(), pool, TasteProfile())
    assert [c.place_id for c in found] == ["saved-bakery", "hall", "cafe"]


def test_tags_and_indoor_change_the_theme():
    sea_cafe = item("sea-cafe", "카페", 100, tags=["바다 전망"])
    outdoor_cafe = item("garden-cafe", "카페", 200, indoor=False)
    assert theme_fits(sea_cafe.place)[0][0] == TITLES.index("바다가 보고 싶은 오늘, 동해안은 어때요?")
    assert TITLES.index("비가 오는 오늘, 실내 나들이는 어때요?") not in dict(theme_fits(outdoor_cafe.place))  # 실외 확인은 실내 묶음 아님
    found = {c.place_id: c.theme for c in recommend_themed(snapshot(), [sea_cafe, outdoor_cafe], TasteProfile())}
    assert found == {"sea-cafe": "바다가 보고 싶은 오늘, 동해안은 어때요?", "garden-cafe": "쉼이 필요한 오늘, 대숲 산책은 어때요?"}


def test_a_place_that_fits_no_theme_is_not_listed():
    found = recommend_themed(snapshot(), [item("camp", "레포츠", 100), item("mart", "마트", 100)], TasteProfile())
    assert found == []


def test_the_same_place_from_two_origins_is_listed_once():
    pool = [item("hall", "전시", 300), item("hall", "전시", 300, origin="saved_exact")]
    [only] = recommend_themed(snapshot(), pool, TasteProfile())
    assert (only.place_id, only.origin) == ("hall", "saved_exact")


# --- M6: 상한·번호·themes ---------------------------------------------------------------


def candidate(place_id, theme=None, rank=1):
    return s.Candidate(id="candidate-" + place_id, list_version=1, place_id=place_id, rank=rank, origin="discover",
                       checks=[], taste=s.Taste(score=0, reasons=[]), theme=theme)


def test_core_cuts_each_theme_to_four_and_renumbers():
    rows = ([candidate("a%d" % i, "A", rank=i) for i in range(6)] + [candidate("b1", "B", rank=7)]
            + [candidate("a0", "B", rank=8), candidate("x", None, rank=9)])
    kept, themes, shortage = core_module.shape_candidates(rows)
    assert themes == ["A", "B"]
    assert [(c.place_id, c.theme) for c in kept] == [("a0", "A"), ("a1", "A"), ("a2", "A"), ("a3", "A"), ("b1", "B")]
    assert [c.rank for c in kept] == [1, 2, 3, 4, 5]   # 자른 뒤 빈 번호 없이
    assert shortage                                       # 묶음이 4개보다 적고 B가 덜 찼다


def test_core_keeps_at_most_four_themes_and_groups_them():
    rows = [candidate("%s%d" % (t, i), t) for i in range(4) for t in "ABCDE"]
    kept, themes, shortage = core_module.shape_candidates(rows)
    assert themes == ["A", "B", "C", "D"] and len(kept) == 16 and not shortage
    assert [c.theme for c in kept] == [t for t in "ABCD" for _ in range(4)]


def test_core_plain_list_has_no_themes_and_one_cap():
    rows = [candidate("p%d" % i, rank=i + 1) for i in range(6)]
    kept, themes, shortage = core_module.shape_candidates(rows)
    assert themes is None and len(kept) == MAX_CANDIDATES == 5 and not shortage
    assert [c.rank for c in kept] == [1, 2, 3, 4, 5]


# --- 화면까지: REST 응답과 candidates.ready ---------------------------------------------


@pytest.fixture
def gyeongju(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.setenv("TRAVEL_FIXTURE", "gyeongju.json")
    main.state.clear()
    with TestClient(main.app) as http:
        yield Demo(http)


def ready_events(demo):
    return [e.data for e in main.core.bus.history(demo.session) if e.type == "candidates.ready"]


def check_listed(listed):
    assert listed["themes"] == TITLES
    assert len(listed["candidates"]) == 16 and listed["shortage"] is False
    assert all(c["theme"] in listed["themes"] for c in listed["candidates"])
    assert [c["rank"] for c in listed["candidates"]] == list(range(1, 17))
    assert len({c["place_id"] for c in listed["candidates"]}) == 16


def test_rest_recommend_carries_themes(gyeongju):
    listed = gyeongju.post("/v1/trips/%s/recommend" % gyeongju.trip_id, base_version=gyeongju.ledger()["version"])
    check_listed(listed)
    again = gyeongju.post("/v1/trips/%s/recommend" % gyeongju.trip_id, base_version=gyeongju.ledger()["version"])
    assert [c["place_id"] for c in again["candidates"]] == [c["place_id"] for c in listed["candidates"]]


@pytest.mark.pipeline
def test_voice_recommend_publishes_themes_in_candidates_ready(gyeongju):
    assert gyeongju.say("추천해 줘").template_id.startswith("rec.")
    [ready] = ready_events(gyeongju)
    check_listed(ready if isinstance(ready, dict) else ready.model_dump())


@pytest.mark.pipeline
def test_condition_change_recommends_again_with_themes(gyeongju):
    gyeongju.say("추천해 줘")
    gyeongju.say("여섯 시까지 돌아와야 해")   # 조건이 바뀌면 같은 턴에서 다시 추천한다
    events = ready_events(gyeongju)
    assert len(events) == 2
    last = events[-1] if isinstance(events[-1], dict) else events[-1].model_dump()
    assert last["themes"] and all(c["theme"] in last["themes"] for c in last["candidates"])


# --- 분위기에 따른 묶음 순서(UI 1216 topicOrder) -----------------------------------------------

UI_TITLES = {"rain": "비가 오는 오늘, 실내 나들이는 어때요?", "rest": "쉼이 필요한 오늘, 대숲 산책은 어때요?",
             "day": "당일치기 여행으로 경주는 어때요?", "sea": "바다가 보고 싶은 오늘, 동해안은 어때요?"}
# 서버 계약의 단일 값(relaxed·food·culture·view)과 없음
LEAD = {"relaxed": "rest", "food": "day", "culture": "day", None: "rain", "view": "sea"}


def expected_order(lead):
    keys = [lead] + [k for k in UI_TITLES if k != lead]
    return [UI_TITLES[k] for k in keys]


def themed_for(mood):
    engine = TravelEngine(GJ)
    saved = [PLACES[i] for i in ("tour-2658227", "tour-126207")]
    found, _, _ = engine.recommend_for(snapshot(), GJ.points["home"], GJ.points["home"], saved, TasteProfile(), mood=mood)
    return found


def test_theme_titles_match_the_ui():
    assert [t.title for t in THEMES] == list(UI_TITLES.values())


@pytest.mark.parametrize("mood", list(LEAD))
def test_mood_decides_the_first_theme_and_the_rest_keep_default_order(mood):
    found = themed_for(mood)
    assert list(by_theme(found)) == expected_order(LEAD[mood])
    assert [c.rank for c in found] == list(range(1, 17))
    assert len(found) == 16 and len({c.place_id for c in found}) == 16


def test_no_mood_equals_default_order():
    assert [c.place_id for c in themed_for(None)] == [c.place_id for c in themed()]


def test_mood_does_not_change_which_places_a_theme_holds_when_no_ties_move():
    assert {c.place_id for c in themed_for("relaxed")} == {c.place_id for c in themed_for(None)}


def mood_patch(demo, **kw):
    return demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": "mood-%d" % len(str(kw)) + demo.trip_id + str(sorted(kw.items())), "base_version": demo.ledger()["version"],
        "set": [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in kw.items()], "remove": []})


def test_changing_mood_reorders_themes_and_ranks_on_recommend_again(gyeongju):
    url = "/v1/trips/%s/recommend" % gyeongju.trip_id
    first = gyeongju.post(url, base_version=gyeongju.ledger()["version"])
    assert first["themes"] == expected_order("rain")
    for mood in ("relaxed", "culture", "food"):
        mood_patch(gyeongju, mood=mood).raise_for_status()
        listed = gyeongju.post(url, base_version=gyeongju.ledger()["version"])
        assert listed["themes"] == expected_order(LEAD[mood])
        assert [c["theme"] for c in listed["candidates"]] == [t for t in listed["themes"] for _ in range(4)]
        assert [c["rank"] for c in listed["candidates"]] == list(range(1, 17))
        assert listed["candidates"][0]["theme"] == expected_order(LEAD[mood])[0]


# --- 분위기 값들의 집합(계약 relaxed·food·culture·view, 여러 개): view > relaxed > culture·food > 나머지 -----

@pytest.mark.parametrize("moods, lead", [
    # 단일 값(문자열이나 집합이나 목록)
    ({"view"}, "sea"), ({"relaxed"}, "rest"), ({"food"}, "day"), ({"culture"}, "day"),
    ("view", "sea"), ("relaxed", "rest"), (["culture"], "day"),
    # 여러 개: 우선순위가 높은 값이 이긴다
    ({"view", "relaxed", "culture", "food"}, "sea"), ({"view", "food"}, "sea"), ({"relaxed", "food"}, "rest"),
    ({"relaxed", "culture"}, "rest"), ({"culture", "food"}, "day"), (["food", "relaxed", "view"], "sea"),
    # 화면 값 nature·any·rest는 서버 값이 아니다(맨 앞에 영향 없음)
    ({"any"}, "rain"), ({"nature"}, "rain"), ({"rest"}, "rain"), ({"any", "culture"}, "day"),
    # 비어 있음·없음·모르는 값
    (set(), "rain"), ([], "rain"), (None, "rain"), ({"분위기 좋은"}, "rain"), ({"분위기 좋은", "food"}, "day"),
])
def test_theme_lead_from_a_set_of_moods(moods, lead):
    assert DEFAULT_POLICY.theme_lead_for(moods) == lead
    assert [t.title for t in DEFAULT_POLICY.themes_for(moods)] == expected_order(lead)


@pytest.mark.parametrize("lead, rest", [
    ("rain", ["rest", "day", "sea"]), ("rest", ["rain", "day", "sea"]),
    ("day", ["rain", "rest", "sea"]), ("sea", ["rain", "rest", "day"]),
])
def test_the_other_themes_keep_the_default_order_after_the_lead(lead, rest):
    mood = {"rain": "x", "rest": "relaxed", "day": "food", "sea": "view"}[lead]
    assert [t.key for t in DEFAULT_POLICY.themes_for({mood})] == [lead] + rest


def test_set_of_moods_orders_the_engine_list_and_ranks():
    found = themed_for(["culture", "view"])
    assert list(by_theme(found)) == expected_order("sea")
    assert [c.rank for c in found] == list(range(1, 17))
    assert [c.place_id for c in themed_for(["x"])] == [c.place_id for c in themed_for(None)]
    assert [c.place_id for c in themed_for(set())] == [c.place_id for c in themed_for(None)]


@pytest.mark.pipeline
def test_card_number_picks_the_place_at_that_position_of_the_themed_list(gyeongju):
    """번호 약속: 목록에 놓인 순서 = rank = 말한 번호. 주제 묶음 목록에서도 7번은 일곱 번째 카드다."""
    from test_mvp_flow import open_proposals
    gyeongju.say("여행 모드로 가자")
    listed = gyeongju.post("/v1/trips/%s/recommend" % gyeongju.trip_id, base_version=gyeongju.ledger()["version"])
    assert [c["rank"] for c in listed["candidates"]] == list(range(1, 17))
    reply = gyeongju.say("7번으로 해줘", list_version=listed["list_version"], condition_version=gyeongju.ledger()["version"])
    assert reply.template_id == "ask.confirm_course", reply.template_id
    [draft] = open_proposals(gyeongju)
    assert [x.place_id for x in draft.proposed.stops] == [listed["candidates"][6]["place_id"]]


def test_spoken_best_place_is_card_one_even_when_the_engine_output_is_messy():
    """계산 결과를 받을 때 shape_candidates를 한 번 거친다: 말("가장 잘 맞는 곳")과 저장되는 1번 카드가 같다.
    엔진 출력에 주제 없는 후보·중복 장소·상한 초과가 섞이고 rank가 어긋나 있어도 그렇다. 두 번 거쳐도 결과가 같다."""
    import asyncio
    from app import pipeline
    from test_pipeline_3b3 import fresh_core

    rows = ([candidate("no-theme", None, rank=1), candidate("a0", "A", rank=9), candidate("a0", "B", rank=2)]
            + [candidate("a%d" % i, "A", rank=10 + i) for i in range(1, 6)]
            + [candidate("b%d" % i, "B", rank=3 + i) for i in range(1, 3)])
    core, trip = fresh_core()
    chained = asyncio.run(pipeline.recommend_compute(core.get_ledger(trip.id), lambda ledger: list(rows))(None))
    kept = list(chained.candidates)
    assert [c.place_id for c in kept] == ["a0", "a1", "a2", "a3", "b1", "b2"]   # 주제 없는 후보·중복·A의 5번째 이후가 빠진다
    assert [c.rank for c in kept] == [1, 2, 3, 4, 5, 6]
    assert core_module.shape_candidates(kept)[0] == kept                       # 두 번 거쳐도 같다
    ranked = sorted(kept, key=lambda c: c.rank)
    assert pipeline._spoken_name(ranked[0]) == pipeline._spoken_name(kept[0])
    saved, themes, _ = core_module.shape_candidates(rows)
    assert [c.place_id for c in saved] == [c.place_id for c in kept] and themes == ["A", "B"]
