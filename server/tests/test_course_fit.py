"""자동으로 묶는 추천 코스(코스 비교 카드)를 너무 멀지 않게(app/course_fit.py, 주인 결정 2026-12-22).

장면: 통합 시연(unified), 울산 태화강역 출발 10:30, 지역 없이 조건만 저장(귀가 21:00·자정·18:00) → 둘러보기 목록.
화면(web/demo/ride.js compare)이 고르는 세 묶음을 그대로 만들어 POST /v1/trips/{id}/preview를 부른다.
실제 외부 호출·서버 기동은 없다(TestClient, 구간 시간은 추정).
"""

from types import SimpleNamespace

import pytest

from app import course_fit
from test_places216_scene import Screen
from test_unified_places216_scene import *  # noqa: F401,F403  (clean·every_spoken_sentence_is_listed·http)

FAR = course_fit.FAR_FIRST_MIN


def screen_groups(listed):
    """ride.js compare()의 세 묶음(취향 맞춤 = course_pick, 여유롭게 = 가까운 3곳, 다채롭게 = 종류가 다른 3곳)."""
    fit = [c for c in listed["candidates"] if c.get("place") and not any(k["state"] == "violated" for k in c["checks"])]
    favorite = [c for i in listed["course_pick"] for c in fit if c["id"] == i]
    close = sorted([c for c in fit if c.get("travel_min") is not None], key=lambda c: (c["travel_min"], c["rank"]))
    chosen = {c["id"] for c in favorite}
    seen, mixed = set(), []
    for c in sorted(fit, key=lambda c: (c["id"] in chosen, c["rank"])):
        tag = c["place"].get("category") or c.get("theme")
        if tag not in seen:
            mixed.append(c)
            seen.add(tag)
    groups, used = [], set()
    for items in (favorite, close[:3], mixed[:3]):
        sig = tuple(sorted(c["id"] for c in items))
        if sig and sig not in used:
            used.add(sig)
            groups.append(items)
    return groups


def compared(http, return_by, region=None):
    screen = Screen(http)
    screen.ensure_trip(region)
    if region:
        said = screen.post(screen.url + "destination", {"base_version": screen.ledger, "query": region})
        screen.ledger = said["ledger"]["version"]
    listed = screen.save_plan(return_by)
    groups = screen_groups(listed)
    results = http.post(screen.url + "preview", json=[[c["place_id"] for c in g] for g in groups]).json()
    travel = {c["place_id"]: c.get("travel_min") for c in listed["candidates"]}
    return listed, groups, results, travel


@pytest.mark.parametrize("return_by", ["21:00", "18:00"])
def test_auto_courses_keep_the_return_time_and_skip_far_first_places(http, return_by):
    """전(main 56c71b3): 21:00에 취향 맞춤 22:32·다채롭게 23:54 귀가 주의, 첫 곳 212·233분. 후: 셋 다 귀가 안, 먼 곳 없음."""
    _, groups, results, travel = compared(http, return_by)
    assert len(results) == 3 and all(results)
    for group, result in zip(groups, results):
        assert "return_by" not in result["warnings"], result
        assert set(result["order"]) <= {c["place_id"] for c in group}  # 빼기만 한다(더하지 않는다)
        assert all(travel[p] <= FAR for p in result["order"])


def test_midnight_all_far_pick_keeps_its_places_but_comes_home_in_time(http):
    """자정: 취향 맞춤(course_pick)이 모두 먼 찜이면 그대로 두고 귀가를 넘기는 곳만 뺀다(전: 06:20 귀가 주의)."""
    listed, groups, results, travel = compared(http, "00:00")
    pick = set(listed["course_pick"])
    favorite = next(r for g, r in zip(groups, results) if {c["id"] for c in g} == pick)
    assert all(travel[p] > FAR for p in favorite["order"]) and "return_by" not in favorite["warnings"]
    assert all("return_by" not in r["warnings"] for r in results)


def test_far_saved_places_stay_in_the_list_and_course_pick_is_unchanged(http):
    """찜은 목록에서 빼지 않는다. course_pick(계약 1.5.3: 위반 없는 곳 점수 순)도 그대로다."""
    listed, _, _, travel = compared(http, "21:00")
    far_saved = [c for c in listed["candidates"] if c["origin"] == "saved_exact" and c["travel_min"] > FAR]
    assert far_saved and listed["candidates"][0]["origin"] == "saved_exact"
    fit = [c for c in listed["candidates"] if not any(k["state"] == "violated" for k in c["checks"])]
    assert listed["course_pick"] == [c["id"] for c in sorted(fit, key=lambda c: (-c["taste"]["score"], c["rank"]))[:3]]
    assert any(travel[next(c["place_id"] for c in listed["candidates"] if c["id"] == i)] > FAR
               for i in listed["course_pick"])


@pytest.mark.parametrize("region", ["부산", "경주"])
def test_region_courses_are_not_trimmed(http, region):
    """지역을 정하면 후보가 그 지역 안이라 세 묶음을 그대로 계산한다(빼는 곳 없음)."""
    _, groups, results, _ = compared(http, "21:00", region)
    assert results and all(results)
    for group, result in zip(groups, results):
        assert sorted(result["order"]) == sorted(c["place_id"] for c in group)


# --- 기준 단위 ---------------------------------------------------------------------------------------


def plan(late, ids):
    state = "violated" if late(ids) else "met"
    return SimpleNamespace(return_eta="x", order=list(ids), checks=[SimpleNamespace(key="return_by", state=state)])


def test_near_first_drops_far_places_only_when_a_near_one_exists():
    travel = {"a": 212, "b": 56, "c": 67, "d": None, "e": FAR}
    assert course_fit.near_first(["a", "b", "c"], travel) == ["b", "c"]
    assert course_fit.near_first(["a", "d"], travel) == ["d"]          # 분을 모르는 곳은 빼지 않는다
    assert course_fit.near_first(["e", "a"], travel) == ["e"]          # 상한과 같은 분은 가깝다
    assert course_fit.near_first(["a"], travel) == ["a"]               # 모두 멀면 그대로


def test_late_groups_drop_the_farthest_place_until_on_time_but_keep_one():
    travel = {"a": 100, "b": 50, "c": 70}
    got = course_fit.fitted_plan(["a", "b", "c"], travel, lambda ids: plan(lambda x: len(x) > 1, ids))
    assert got.order == ["b"]
    got = course_fit.fitted_plan(["a", "b", "c"], travel, lambda ids: plan(lambda x: "a" in x, ids))
    assert got.order == ["b", "c"]
    got = course_fit.fitted_plan(["a"], travel, lambda ids: plan(lambda x: True, ids))
    assert got.order == ["a"] and course_fit.runs_late(got)          # 한 곳이면 그대로(귀가 주의를 보여 준다)


def test_on_time_groups_are_computed_once_and_unchanged():
    calls = []

    def plan_of(ids):
        calls.append(ids)
        return plan(lambda x: False, ids)

    assert course_fit.fitted_plan(["a", "b"], {"a": 10, "b": 20}, plan_of).order == ["a", "b"] and calls == [["a", "b"]]
