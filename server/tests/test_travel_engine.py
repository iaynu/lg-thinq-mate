"""개발 C 엔진 계약 테스트(개발 C 저장소 01b46c8의 travel/tests/test_engine.py). 키 없이 fixture 공급자로 돈다."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from travel.engine import (CandidateInput, CheckTarget, Dwell, EngineError, EngineSnapshot, PlanRequest, SimClock,
                           SuggestState, TasteProfile, Track, TrackStop, TripCondition, check, plan, recommend,
                           should_suggest, similar, vehicle_state)
from travel.engine.schemas import GeoPoint, PlanLegInput, PlanStopInput
from travel.providers import Area, FixtureProviders, ProviderError
from travel.providers.interface import Providers

KST = timezone(timedelta(hours=9))
FX = FixtureProviders()
CASES = json.loads((Path(__file__).with_name("condition_cases.json")).read_text(encoding="utf-8"))


def without_market_legs(fx):
    """구간표에 없는 곳을 다루는 검사용: 지역 파일에서 오일장 구간만 뺀다."""
    fx._legs = {k: v for k, v in fx._legs.items() if "fx-market" not in k}
    return fx


def at(hhmm: str, second: int = 0) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, 19, h, m, second, tzinfo=KST)


def snapshot(conditions, now="10:00", **extra) -> EngineSnapshot:
    return EngineSnapshot(trip_id="trip-1", conditions_version=1, now=at(now), basis_clock="sim",
                          conditions=[TripCondition(**c) for c in conditions],
                          weather=extra.pop("weather", list(FX._weather)), **extra)


class ConditionCaseTests(unittest.TestCase):
    """D-1 조건 판정 고정 입력(개발용)."""

    def test_fixture_cases(self):
        self.assertGreaterEqual(len(CASES["cases"]), 30)
        for case in CASES["cases"]:
            with self.subTest(case=case["id"]):
                target = dict(case["target"])
                if "place" in target:
                    target["place"] = FX.place(target["place"])
                snap = EngineSnapshot(trip_id="t", conditions_version=1, now=datetime.fromisoformat(CASES["now"]),
                                      conditions=[TripCondition(**c) for c in case["conditions"]], weather=FX._weather)
                (result,) = check(CheckTarget(**target), snap)
                state, reason, flags = case["expect"]
                self.assertEqual((result.state, result.reason_code, result.flags), (state, reason, flags))
                if "slack_min" in case:
                    self.assertEqual(result.slack_min, case["slack_min"])

    def test_basis_time_is_sim_and_fetch_time_is_kept_apart(self):
        snap = snapshot([{"key": "hours", "value": "open_during_visit"}])
        (result,) = check(CheckTarget(place=FX.place("fx-gallery"), arrive_max=at("11:00"), depart_max=at("12:00")), snap)
        self.assertEqual((result.basis_time, result.basis_clock), (at("10:00"), "sim"))
        self.assertEqual(result.fetched_at, datetime.fromisoformat("2026-12-09T20:00:00+09:00"))
        self.assertEqual((result.data_source, result.place_id), ("api", "fx-gallery"))

    def test_results_follow_key_order_regardless_of_ledger_order(self):
        conds = [{"key": "weather", "value": {"avoid": "rain"}}, {"key": "crowd", "value": "avoid"},
                 {"key": "hours", "value": "open_during_visit"}]
        target = CheckTarget(place=FX.place("fx-cafe"), arrive_max=at("12:00"), depart_max=at("13:00"))
        one, two = check(target, snapshot(conds)), check(target, snapshot(conds[::-1]))
        self.assertEqual([c.key for c in one], ["crowd", "hours", "weather"])
        self.assertEqual([c.model_dump() for c in one], [c.model_dump() for c in two])

    def test_unknown_key_is_unknown_not_met(self):
        (result,) = check(CheckTarget(place=FX.place("fx-cafe")), snapshot([{"key": "view", "value": "sea"}]))
        self.assertEqual((result.state, result.reason_code), ("unknown", "unsupported_condition"))


class PlanTests(unittest.TestCase):
    CONDS = [{"key": "return_by", "value": "2026-12-19T18:00:00+09:00"}, {"key": "weather", "value": {"avoid": "rain"}},
             {"key": "max_distance", "value": {"km": 150, "basis": "total"}}, {"key": "hours", "value": "open_during_visit"}]

    def request(self, ids=("fx-bakery", "fx-gallery", "fx-riverwalk"), dwells=((10, 20), (60, 90), (40, 70))):
        points = [FX.points["home"]] + [FX.place(i).location for i in ids] + [FX.points["home"]]
        matrix = FX.route_matrix(points)
        legs = [matrix.cells[i][i + 1] for i in range(len(points) - 1)]
        return PlanRequest(
            itinerary_id="it-1", version=1, depart_at=at("10:00"),
            stops=[PlanStopInput(place=FX.place(i), dwell=Dwell(min=a, max=b, source="estimate") if a is not None else None)
                   for i, (a, b) in zip(ids, dwells)],
            legs=[PlanLegInput(seconds=c.seconds, meters=c.meters, error=c.error) for c in legs])

    def test_course_times_and_checks(self):
        it = plan(self.request(), snapshot(self.CONDS))
        self.assertEqual([(s.arrive.strftime("%H:%M"), s.depart.strftime("%H:%M")) for s in it.stops],
                         [("10:50", "11:10"), ("11:25", "12:55"), ("13:05", "14:15")])
        self.assertEqual(it.return_eta, at("15:15"))
        by = {(c.key, c.place_id): c for c in it.checks}
        self.assertEqual(by["weather", "fx-riverwalk"].reason_code, "no_rain_expected")
        self.assertEqual(by["weather", "fx-gallery"].reason_code, "indoor")
        self.assertEqual((by["return_by", None].state, by["return_by", None].slack_min), ("met", 165))
        self.assertEqual(by["max_distance", None].evidence, "total 111.0km / 제한 150.0km")
        self.assertNotIn(("return_by", "fx-bakery"), by)   # 코스 조건은 방문지마다 반복하지 않는다

    def test_missing_leg_is_route_fail_not_zero(self):
        fx = without_market_legs(FixtureProviders())
        points = [fx.points["home"], fx.place("fx-market").location, fx.place("fx-gallery").location, fx.points["home"]]
        matrix = fx.route_matrix(points)
        request = self.request(ids=("fx-market", "fx-gallery"), dwells=((40, 70), (60, 90))).model_copy(update={
            "legs": [PlanLegInput(seconds=c.seconds, meters=c.meters, error=c.error)
                     for c in (matrix.cells[i][i + 1] for i in range(3))]})
        with self.assertRaises(EngineError) as err:
            plan(request, snapshot(self.CONDS))
        self.assertEqual(err.exception.code, "ROUTE_FAIL")

    def test_dwell_default_and_missing(self):
        it = plan(self.request(ids=("fx-cafe",), dwells=((None, None),)), snapshot([]))
        self.assertEqual((it.stops[0].dwell.min, it.stops[0].dwell.max, it.stops[0].dwell.source), (30, 60, "estimate"))
        req = self.request(ids=("fx-cafe",), dwells=((None, None),))
        req.stops[0].place = req.stops[0].place.model_copy(update={"category": "미분류"})
        with self.assertRaises(EngineError) as err:
            plan(req, snapshot([]))
        self.assertEqual(err.exception.code, "DWELL_MISSING")


class RecommendTests(unittest.TestCase):
    def pool(self):
        def item(pid, origin, drive):
            return CandidateInput(place=FX.place(pid), origin=origin, drive_s=drive)
        return [item("fx-cafe", "destination_search", 3200), item("fx-gallery", "saved_exact", 3300),
                item("fx-museum", "saved_exact", 3000), item("fx-riverwalk", "destination_search", 3400),
                item("fx-bakery", "preloaded", 3000), item("fx-market", "destination_search", None),
                item("fx-gallery", "destination_search", 3300)]

    def test_saved_without_violation_first_then_taste_and_at_most_five(self):
        prefs = TasteProfile(category_weights={"카페": 0.8, "산책": 0.4}, avoid_tags=["walking_heavy"])
        conds = [{"key": "place_type", "value": ["전시", "카페", "산책", "빵집", "시장"]}, {"key": "crowd", "value": "avoid"}]
        result = recommend(snapshot(conds), self.pool(), prefs, list_version=3)
        # 찜(사전 적재 포함) 세 곳은 취향 점수가 같아 이동시간·ID 순, 그다음 찜 아닌 곳은 취향 → 이동시간(모름은 뒤) 순
        self.assertEqual([c.place_id for c in result], ["fx-bakery", "fx-museum", "fx-gallery", "fx-riverwalk", "fx-market"])
        self.assertEqual([c.rank for c in result], [1, 2, 3, 4, 5])
        self.assertEqual((result[2].id, result[2].origin), ("3:fx-gallery", "saved_exact"))   # 중복은 찜 쪽
        self.assertNotIn("fx-cafe", [c.place_id for c in result])   # 혼잡 위반이라 6위로 밀림

    def test_fewer_inputs_give_fewer_candidates(self):
        result = recommend(snapshot([]), self.pool()[:2], TasteProfile())
        self.assertEqual(len(result), 2)

    def test_similar_keeps_attributes_and_excludes_original(self):
        out = similar(FX.place("fx-gallery"), ["실내", "전시"], self.pool())
        self.assertEqual([(c.place.place_id, c.origin, c.similar_to) for c in out], [("fx-museum", "similar_to", "fx-gallery")])
        self.assertEqual(similar(FX.place("fx-gallery"), [], self.pool()), [])


class SuggestTests(unittest.TestCase):
    def state(self, **kw):
        return SuggestState(now=at("12:00"), event_id="ev-1", place_id="fx-cafe", **kw)

    def test_suppression_rules(self):
        cases = [({}, True, "ok"), ({"recommendations_stopped": True}, False, "stopped_by_user"),
                 ({"pending_approval": True}, False, "approval_pending"), ({"seen_event_ids": ["ev-1"]}, False, "event_already_suggested"),
                 ({"declined_place_ids": ["fx-cafe"]}, False, "place_declined"),
                 ({"last_suggested_at": at("11:51")}, False, "min_interval"), ({"last_suggested_at": at("11:50")}, True, "ok")]
        for kw, suggest, reason in cases:
            with self.subTest(kw=kw):
                decision = should_suggest(self.state(**kw))
                self.assertEqual((decision.suggest, decision.reason), (suggest, reason))


class ClockTests(unittest.TestCase):
    def test_speed_pause_jump_and_real_time_kept(self):
        real = [datetime(2026, 12, 9, 11, 0, tzinfo=timezone.utc)]
        clock = SimClock(at("10:00"), speed=30, real_now=lambda: real[0])
        real[0] += timedelta(minutes=2)
        now = clock.now()
        self.assertEqual((now.sim, now.real, now.basis_clock), (at("11:00"), real[0], "sim"))
        clock.pause()
        real[0] += timedelta(minutes=5)
        self.assertEqual(clock.now().sim, at("11:00"))
        clock.resume()
        clock.set_speed(60)
        real[0] += timedelta(minutes=1)
        self.assertEqual(clock.now().sim, at("12:00"))
        clock.jump(at("16:00"))
        clock.advance(15)
        self.assertEqual(clock.now().sim, at("16:15"))
        with self.assertRaises(ValueError):
            SimClock(datetime(2026, 12, 19, 10, 0))


class VehicleTests(unittest.TestCase):
    def setUp(self):
        self.track = Track([GeoPoint(lat=37.5, lng=127.0), GeoPoint(lat=37.5, lng=127.1), GeoPoint(lat=37.6, lng=127.1)])
        self.stop = TrackStop(progress_m=self.track.cumulative[1], dwell_s=600)

    def state(self, minutes):
        return vehicle_state(self.track, at("10:00"), 60, at("10:00") + timedelta(minutes=minutes), [self.stop])

    def test_drive_stop_and_arrive(self):
        first_leg_min = self.track.cumulative[1] / 1000   # 60km/h = 1km/분
        before, driving = self.state(-1), self.state(first_leg_min / 2)
        self.assertEqual((before.moving, before.progress_m, before.speed_kmh), (False, 0.0, 0.0))
        self.assertTrue(driving.moving)
        self.assertAlmostEqual(driving.heading, 90, delta=1)
        stopped = self.state(first_leg_min + 5)
        self.assertEqual((stopped.moving, stopped.progress_m), (False, round(self.stop.progress_m, 1)))
        resumed = self.state(first_leg_min + 11)
        self.assertTrue(resumed.moving)
        self.assertAlmostEqual(resumed.heading, 0, delta=1)
        done = self.state(1000)
        self.assertEqual((done.moving, done.progress), (False, 1.0))
        self.assertAlmostEqual(done.lat, 37.6, places=6)

    def test_same_inputs_same_position(self):
        self.assertEqual(self.state(7).model_dump(), self.state(7).model_dump())


class ProviderContractTests(unittest.TestCase):
    def test_fixture_implements_interface(self):
        provider: Providers = FX
        for name in ("search_places", "route_matrix", "weather", "preloaded"):
            self.assertTrue(callable(getattr(provider, name)))

    def test_empty_result_differs_from_failure(self):
        area = Area(center=FX.points["yangpyeong"], radius_m=10_000)
        self.assertEqual(FX.search_places("없는업종", area), [])
        with self.assertRaises(ProviderError) as err:
            FixtureProviders(fail={"search": "timeout"}).search_places("카페", area)
        self.assertEqual(err.exception.kind, "timeout")

    def test_search_radius_and_corridor(self):
        near = FX.search_places("전시", Area(center=FX.points["yangpyeong"], radius_m=10_000))
        self.assertEqual([h.place.place_id for h in near], ["fx-gallery", "fx-museum"])
        self.assertTrue(all(h.fetched_at == FX.recorded_at for h in near))
        corridor = FX.search_places("빵집", Area(path=[FX.points["home"], GeoPoint(lat=37.52, lng=127.35)], buffer_m=1000))
        self.assertEqual([h.place.place_id for h in corridor], ["fx-bakery"])

    def test_route_matrix_marks_missing_cells(self):
        fx = without_market_legs(FixtureProviders())
        pts = [fx.points["home"], fx.place("fx-riverwalk").location, fx.place("fx-market").location]
        m = fx.route_matrix(pts)
        self.assertEqual((m.cells[0][1].seconds, m.cells[0][0].seconds), (3400, 0))
        self.assertEqual((m.cells[1][2].seconds, m.cells[1][2].error), (None, "not_supported"))

    def test_weather_and_preloaded(self):
        slot = FX.weather(FX.points["yangpyeong"], at("16:30"))
        self.assertEqual(slot.precip_prob, 70)
        self.assertIsNone(FX.weather(FX.points["home"], at("13:30")).precip_prob)   # 범위 밖은 확인 불가
        (pre,) = FX.preloaded("vid-001")
        self.assertEqual((pre.place.place_id, pre.place.source_kind), ("fx-gallery", "preloaded"))


if __name__ == "__main__":
    unittest.main()
