"""엔진 서비스 계층(추천 연결·코스 선택·가는 길 후보)과 도로·주행 계산 테스트. 키 없이 fixture로 돈다.

개발 C 저장소 01b46c8의 travel/tests/test_mvp.py·test_drive.py에서 옮겼다. 시연 런타임(mvp.py, drive_runtime.py)을
쓰는 테스트는 그 코드를 옮기지 않아 뺐다. 변경안(replan) 계산은 test_engine_connect.py가 서버 연결로 확인한다.
"""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from travel.engine import (EngineError, EngineSnapshot, TasteProfile, TravelEngine, TripCondition, TripPosition,
                           acceptance_by_origin, condition_metrics, fallback_rate, road, should_suggest, violations)
from travel.engine.conditions import haversine_m
from travel.engine.drive import DriveSimulator
from travel.engine.schemas import ConditionCheck, GeoPoint, PlanStopInput, SuggestState
from travel.providers import FixtureProviders


def day(h, m=0):
    return datetime.fromisoformat(f"2026-12-19T{h:02d}:{m:02d}:00+09:00")


CONDS = [
    {"key": "return_by", "value": day(18).isoformat(), "source": "utterance"},
    {"key": "weather", "value": {"avoid": "rain"}, "source": "utterance"},
    {"key": "hours", "value": "open_during_visit", "source": "profile"},
]
PICKS = ["fx-bakery", "fx-gallery", "fx-riverwalk"]


def runtime(fail=None, conds=CONDS):
    fx = FixtureProviders(fail=fail)
    # 구간표에 없는 곳을 다루는 검사용: 지역 파일에서 오일장 구간만 뺀다
    fx._legs = {k: v for k, v in fx._legs.items() if "fx-market" not in k}
    rt = SimpleNamespace(fx=fx, engine=TravelEngine(fx), now=day(10), origin=fx.points["home"], home=fx.points["home"],
                         places={p.place_id: p for p in fx.places})
    rt.snapshot = lambda: EngineSnapshot(trip_id="t", conditions_version=1, now=rt.now, weather=list(fx._weather),
                                         conditions=[TripCondition(**c) for c in conds])
    return rt


def start(rt, picks=PICKS, fixed=True):
    stops = [PlanStopInput(place=rt.places[p]) for p in picks]
    found = rt.engine.plan_best(stops, TripPosition(point=rt.origin, depart_at=rt.now), rt.home, rt.snapshot(),
                                "it", 1, fixed_order=fixed)
    return found


class PlanBestTest(unittest.TestCase):
    def test_fixed_order_keeps_requested_order(self):
        found = start(runtime())
        self.assertEqual([s.place_id for s in found.itinerary.stops], PICKS)
        self.assertEqual(found.considered, 1)

    def test_any_order_considers_all_and_has_no_violation(self):
        found = start(runtime(), fixed=False)
        self.assertEqual(found.considered, 6)
        self.assertEqual(violations(found.itinerary), [])

    def test_route_failure_is_error_not_zero_minutes(self):
        rt = runtime(fail={"route": "timeout"})
        with self.assertRaises(EngineError) as ctx:
            start(rt)
        self.assertEqual(ctx.exception.code, "ROUTE_FAIL")

    def test_all_orders_unverified_is_error(self):
        rt = runtime()
        with self.assertRaises(EngineError) as ctx:   # 오일장은 구간표가 없어 모든 순서가 미확인
            start(rt, picks=["fx-bakery", "fx-market"], fixed=False)
        self.assertEqual(ctx.exception.code, "ROUTE_FAIL")


class RecommendForTest(unittest.TestCase):
    def test_saved_first_and_at_most_five_from_real_search(self):
        rt = runtime()
        saved = [rt.places["fx-bakery"], rt.places["fx-gallery"]]
        cands, pool, warnings = rt.engine.recommend_for(rt.snapshot(), rt.origin, rt.home, saved, TasteProfile(),
                                                        destination=rt.fx.points["yangpyeong"])
        self.assertLessEqual(len(cands), 5)
        self.assertEqual({c.place_id for c in cands[:2]}, {"fx-bakery", "fx-gallery"})
        self.assertTrue({c.place_id for c in cands} <= set(rt.places))
        self.assertEqual(warnings, [])

    def test_search_failure_keeps_saved_and_warns(self):
        rt = runtime(fail={"search": "quota"})
        cands, _, warnings = rt.engine.recommend_for(rt.snapshot(), rt.origin, rt.home, [rt.places["fx-bakery"]],
                                                     TasteProfile(), destination=rt.fx.points["yangpyeong"])
        self.assertEqual([c.place_id for c in cands], ["fx-bakery"])
        self.assertEqual(warnings, ["PLACE_SEARCH_FAIL:quota"])

    def test_search_failure_without_saved_raises_instead_of_inventing(self):
        rt = runtime(fail={"search": "quota"})
        with self.assertRaises(EngineError):
            rt.engine.recommend_for(rt.snapshot(), rt.origin, rt.home, [], TasteProfile(),
                                    destination=rt.fx.points["yangpyeong"])

    def test_route_failure_leaves_drive_unknown(self):
        rt = runtime(fail={"route": "timeout"})
        cands, _, _ = rt.engine.recommend_for(rt.snapshot(), rt.origin, rt.home, [rt.places["fx-bakery"]], TasteProfile())
        self.assertIsNone(cands[0].drive_s)
        self.assertEqual({c.state for c in cands[0].checks if c.key == "return_by"}, {"unknown"})


class CorridorSimilarTest(unittest.TestCase):
    def setUp(self):
        self.rt = runtime()
        self.p = lambda k: self.rt.places[k].location

    def corridor(self, a, b, **kw):
        rt = self.rt
        return rt.engine.corridor_for(rt.snapshot(), self.p(a), self.p(b), rt.home, TasteProfile(), **kw)

    def test_only_places_within_detour_limit(self):
        cands, warnings = self.corridor("fx-riverwalk", "fx-gallery", exclude_ids=["fx-riverwalk", "fx-gallery"])
        self.assertEqual([(c.place_id, c.origin, c.detour_s) for c in cands], [("fx-cafe", "route_corridor", 200)])
        self.assertEqual(warnings, ["DETOUR_UNKNOWN:1"])         # 오일장은 우회를 몰라서 내지 않는다
        self.assertNotIn("return_by", [k.key for k in cands[0].checks])

    def test_long_detour_is_excluded(self):
        cands, _ = self.corridor("fx-bakery", "fx-gallery", exclude_ids=["fx-bakery", "fx-gallery"])
        self.assertEqual([c.place_id for c in cands], ["fx-museum"])   # 카페(+700초)는 한도 밖

    def test_search_failure_is_warning(self):
        self.rt = runtime(fail={"search": "timeout"})
        self.assertEqual(self.corridor("fx-riverwalk", "fx-gallery"), ([], ["PLACE_SEARCH_FAIL:timeout"]))

    def test_similar_from_real_search(self):
        rt = self.rt
        cands, _ = rt.engine.similar_for(rt.places["fx-gallery"], ["실내", "전시"], rt.snapshot(), rt.origin, rt.home, TasteProfile())
        self.assertEqual([(c.place_id, c.origin, c.similar_to) for c in cands], [("fx-museum", "similar_to", "fx-gallery")])
        self.assertEqual((cands[0].same_attrs, cands[0].diff_attrs), (["실내", "전시"], ["walking_light"]))

    def test_similar_without_match_is_empty(self):
        rt = self.rt
        self.assertEqual(rt.engine.similar_for(rt.places["fx-bakery"], ["베이커리"], rt.snapshot(), rt.origin, rt.home,
                                               TasteProfile())[0], [])

    def test_suggest_blocks_violation_and_late_branch(self):
        base = dict(now=day(11), event_id="e", place_id="fx-cafe")
        self.assertEqual(should_suggest(SuggestState(**base, has_violation=True)).reason, "condition_violated")
        self.assertEqual(should_suggest(SuggestState(**base, seconds_to_branch=60)).reason, "too_late_to_branch")
        self.assertTrue(should_suggest(SuggestState(**base, seconds_to_branch=120)).suggest)   # 경계는 제안
        self.assertTrue(should_suggest(SuggestState(**base)).suggest)


class MetricsTest(unittest.TestCase):
    def check(self, state, flags=(), key="hours"):
        return ConditionCheck(key=key, state=state, reason_code="x", data_source="fixture", basis_time=day(10), basis_clock="sim", flags=list(flags))

    def test_two_bases(self):
        m = condition_metrics([self.check("met"), self.check("met", ["margin_short"], "return_by"), self.check("violated"),
                               self.check("unknown"), self.check("not_applicable")])
        self.assertEqual((m.met, m.violated, m.unknown, m.not_applicable, m.margin_short), (2, 1, 1, 1, 1))
        self.assertEqual(m.rate_all, 0.5)
        self.assertEqual(m.rate_decidable, round(2 / 3, 4))
        self.assertEqual(m.unknown_rate, 0.25)
        self.assertEqual(m.by_key["return_by"].rate_all, 1.0)

    def test_empty_is_none_not_zero(self):
        m = condition_metrics([])
        self.assertIsNone(m.rate_all)
        self.assertIsNone(fallback_rate([]))

    def test_acceptance(self):
        out = acceptance_by_origin([("saved_exact", True), ("saved_exact", False), ("preference", False)])
        self.assertEqual(out["saved_exact"]["rate"], 0.5)
        self.assertEqual(out["preference"]["rate"], 0.0)


class RoadTest(unittest.TestCase):
    def setUp(self):
        self.fx = FixtureProviders()

    def test_synthetic_road_matches_recorded_leg(self):
        path, cum = self.fx.path("home>fx-bakery")
        self.assertAlmostEqual(cum[-1], 45000, delta=450)
        self.assertAlmostEqual(road.travel_seconds(path), 3000, delta=30)
        self.assertEqual(path.points[0], self.fx.points["home"])

    def test_way_back_is_a_different_line(self):
        go, _ = self.fx.path("home>fx-bakery")
        back, _ = self.fx.path("fx-bakery>home")
        self.assertGreater(haversine_m(go.points[12], back.points[12]), 1000)

    def test_project_inverts_locate(self):
        path, cum = self.fx.path("fx-gallery>fx-riverwalk")
        for d in (0.0, cum[-1] * 0.37, cum[-1]):
            point, _ = road.locate(path, d, cum)
            along, off = road.project(path, point, cum)
            self.assertAlmostEqual(along, d, delta=1)
            self.assertLess(off, 1)

    def test_route_from_gps_point_on_road(self):
        path, cum = self.fx.path("home>fx-bakery")
        mid, _ = road.locate(path, cum[-1] / 2, cum)
        bakery = self.fx.place("fx-bakery").location
        cells = self.fx.route_matrix([mid, bakery]).cells
        rest = cells[0][1].seconds
        self.assertAlmostEqual(rest, road.travel_seconds(path, cum[-1] / 2, None, cum), delta=5)
        self.assertGreater(rest, 0)

    def test_congestion_slows_route_answers(self):
        home, bakery = self.fx.points["home"], self.fx.place("fx-bakery").location
        before = self.fx.route_matrix([home, bakery]).cells[0][1].seconds
        path, cum = self.fx.path("home>fx-bakery")
        self.fx.congestions.append(road.Congestion(center=road.locate(path, cum[-1] / 2, cum)[0], radius_m=3000,
                                                   speed_kmh=10))
        after = self.fx.route_matrix([home, bakery]).cells[0][1].seconds
        self.assertGreater(after, before + 600)

    def test_route_path_from_gps_continues_on_same_road(self):
        path, cum = self.fx.path("home>fx-bakery")
        mid, _ = road.locate(path, 10_000, cum)
        new = self.fx.route_path([mid, self.fx.place("fx-gallery").location])
        self.assertEqual(new.points[0], mid)
        self.assertEqual(new.points[-1], self.fx.place("fx-gallery").location)

    def test_point_off_any_road_is_not_routed(self):
        far = GeoPoint(lat=37.7, lng=127.0)
        self.assertIsNotNone(self.fx.route_matrix([far, self.fx.points["home"]]).cells[0][1].error)


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        self.fx = FixtureProviders()
        self.path, self.cum = self.fx.path("home>fx-bakery")

    def drive(self, **kw):
        sim = DriveSimulator(self.path.points[0], day(10), **kw)
        sim.drive("fx-bakery", self.path)
        events = sim.step(day(13))
        return sim, events

    def test_arrives_when_the_road_says(self):
        sim, events = self.drive()
        self.assertEqual(events[0].kind, "arrived")
        self.assertAlmostEqual((events[0].t - day(10)).total_seconds(), 3000, delta=30)
        self.assertAlmostEqual(sim.odometer_m, self.cum[-1], delta=1)

    def test_traffic_cap_makes_it_late(self):
        _, normal = self.drive()
        _, slow = self.drive(traffic=lambda p: 20)
        self.assertGreater(slow[0].t, normal[0].t + timedelta(minutes=30))

    def test_moves_continuously(self):
        sim = DriveSimulator(self.path.points[0], day(10))
        sim.drive("fx-bakery", self.path)
        last = sim.fix()
        for minute in range(1, 40):
            sim.step(day(10) + timedelta(minutes=minute))
            fix = sim.fix()
            jump = haversine_m(GeoPoint(lat=last.lat, lng=last.lng), GeoPoint(lat=fix.lat, lng=fix.lng))
            self.assertLess(jump, 2000)          # 1분에 2km 이상 튀지 않는다
            self.assertTrue(fix.moving)
            last = fix

    def test_same_seed_same_track(self):
        a, _ = self.drive(variation=0.1, seed=3)
        b, _ = self.drive(variation=0.1, seed=3)
        c, _ = self.drive(variation=0.1, seed=4)
        self.assertEqual(a.t, b.t)
        self.assertNotEqual(a.t, c.t)
