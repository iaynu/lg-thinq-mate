"""여행별 메모리 문맥. 계약의 recommend·plan 인자에 없는 값을 ConditionLedger.trip_id로 찾는다.

지금은 지역 파일(TRAVEL_FIXTURE, 기본 yangpyeong.json)의 값으로 시작한다(집에서 출발, 파일의 찜). 저장소(M6)가 이 값들을 인자로 넘기게 되면 없앤다.
장소표와 경로 결과는 메모리에만 둔다. 파일로 남기지 않고, 여행이 끝나면 문맥째 버린다.
엔진 스레드 8개에서 동시에 불린다: 문맥은 바꾸지 않는 값(frozen)이고, 사전을 읽고 바꿀 때만 잠근다.
계산은 잠금 밖에서 하므로 버려진 느린 계산이 다른 여행을 막지 않는다.
"""

import os
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from app import clock
from app.errors import ApiError
from schemas import ErrorCode
from travel.engine import PlaceInfo, SimClock, TasteProfile
from travel.engine.schemas import GeoPoint, OpenInterval, WeatherSlot
from travel.providers import FixtureProviders, Providers, fixture_name
from travel.providers.fixture import load_fixture
from travel import demo_env  # 통합 시연의 요청별 덧씌우기(travel/demo_env.py)

KST = timezone(timedelta(hours=9))  # Asia/Seoul. 서머타임이 없어 고정 오프셋과 같다


SIM_START_ENV = "TRAVEL_SIM_START"
SIM_FREEZE_ENV = "TRAVEL_SIM_FREEZE"  # 시연 전용, 기본 꺼짐. "1"이면 시연 시계를 TRAVEL_SIM_START 시각에 멈춘다


def sim_frozen() -> bool:
    """TRAVEL_SIM_FREEZE가 "1"(앞뒤 공백 무시)인가. 그 밖의 값·비움은 꺼짐(시연 시계가 1배속으로 흐른다)."""
    return demo_env.get(SIM_FREEZE_ENV).strip() == "1"


def sim_from_env() -> Optional[SimClock]:
    """TRAVEL_SIM_START(예: 2026-12-19T10:00+09:00)가 있으면 그 시각에서 시작하는 시연 시계(1배속), 없으면 None.
    값이 잘못되면 실제 시각으로 넘어가지 않고 오류를 낸다.
    TRAVEL_SIM_FREEZE=1이면 만든 직후 멈춰(pause) 시연 시각이 TRAVEL_SIM_START 그대로다. 시연에서 코스를 만든 뒤 몇 초
    만에 귀가 예정(분 단위)이 바뀌는 것을 막는다. 시작 시각을 따로 정하지 않으므로 TRAVEL_SIM_START가 없으면 효과가 없다."""
    value = demo_env.get(SIM_START_ENV).strip()
    if not value:
        return None
    try:
        start = datetime.fromisoformat(value)
        sim = SimClock(start, speed=1.0)  # 시간대가 없으면 SimClock이 ValueError를 낸다
    except ValueError as exc:
        raise ApiError(ErrorCode.INTERNAL, "환경변수 {}의 값이 잘못됐습니다(시간대가 있는 ISO 시각이어야 합니다. "
                                           "예: 2026-12-19T10:00+09:00): {}".format(SIM_START_ENV, value)) from exc
    if sim_frozen():
        sim.pause()
        sim.jump(start)  # pause는 만든 뒤 흐른 아주 짧은 시간을 담는다: 정확히 시작 시각에 둔다(멈춘 채로)
    return sim


def make_providers(day: date) -> FixtureProviders:
    """장소 데이터 공급자. 카카오·기상청 공급자가 들어오면 여기서 고른다.

    fixture의 영업시간·예보는 하루치라 여행 날짜로 옮긴다(조회 시각 fetched_at은 그대로 둔다)."""
    fixture = FixtureProviders(fixture_name())
    shift = day - fixture.day
    for place in fixture.places:
        if place.hours.value:
            place.hours.value = [OpenInterval(open=i.open + shift, close=i.close + shift) for i in place.hours.value]
    if fixture.extra_day is not None:  # 검색 전용 보조 장소도 그 파일의 날에서 여행 날짜로 옮긴다
        extra_shift = day - fixture.extra_day
        for place in fixture.extra.values():
            if place.hours.value:
                place.hours.value = [OpenInterval(open=i.open + extra_shift, close=i.close + extra_shift)
                                     for i in place.hours.value]
    fixture._weather = [w.model_copy(update={"start": w.start + shift, "end": w.end + shift}) for w in fixture._weather]
    return fixture


@dataclass(frozen=True)
class TripContext:
    trip_id: str
    trip_date: date                          # "HH:MM" 조건에 붙이는 날짜
    providers: Providers
    home: GeoPoint
    position: GeoPoint                       # 현재 위치
    places: Dict[str, PlaceInfo]             # place_id → 장소 정보
    destinations: Dict[str, GeoPoint]        # 이름만 아는 목적지의 좌표
    saved_ids: Tuple[str, ...] = ()          # 찜한 장소
    visited_ids: Tuple[str, ...] = ()        # 이미 들른 장소
    prefs: TasteProfile = field(default_factory=TasteProfile)
    injected_weather: Tuple[WeatherSlot, ...] = ()  # 주입한 예보(비)
    injected_close: Dict[str, datetime] = field(default_factory=dict)  # 주입한 영업 종료(place_id → 시각)
    head_delay_s: int = 0                    # 주입한 지연. 지금 위치에서 떠나는 첫 구간에 더한다
    course_drafted: bool = False             # 코스 초안을 만든 적이 있다: 다음 지점이 목적지라고 단정할 수 없다
    sim: Optional[SimClock] = None           # 시연 시계. 없으면 서버 시각으로 판단한다

    def now(self) -> Tuple[datetime, str]:
        """판단 기준 시각과 시계 종류(basis_clock)."""
        if self.sim is not None:
            return self.sim.now().sim.astimezone(KST), "sim"
        return clock.now().astimezone(KST), "real"


    def as_injected(self, place: PlaceInfo) -> PlaceInfo:
        """주입한 영업 종료를 덮어쓴 장소 정보. 영업시간을 모르는 곳은 모르는 채로 둔다."""
        close = self.injected_close.get(place.place_id)
        if close is None or not place.hours.value:
            return place
        kept = [OpenInterval(open=i.open, close=min(i.close, close)) for i in place.hours.value if i.open < close]
        hours = place.hours.model_copy(update={"value": kept, "source": "injected"})
        return place.model_copy(update={"hours": hours})


def start_key(name: str) -> Optional[str]:
    """출발 지역 이름(계약 1.6.5 TripCreate.start) → 지금 지역 파일의 점 키. 목적지 이름이 먼저이고, 아니면 장소 이름의
    place_id(1.6.9, 주행 시연의 출발지 목록). 모르면 None. 장소 이름이 여럿이면 파일 순서로 처음 것."""
    data = load_fixture(fixture_name())
    return data["destinations"].get(name.strip()) or next(
        (p["place_id"] for p in data["places"] if p["name"] == name.strip()), None)


class TripContexts:
    def __init__(self) -> None:
        self._lock = Lock()
        self._trips: Dict[str, TripContext] = {}
        self._starts: Dict[str, str] = {}   # 여행 → 출발·귀가 점 키(여행을 시작할 때 고른 지역). 없으면 지역 파일의 집

    def get(self, trip_id: str) -> TripContext:
        """여행의 문맥. 처음 보는 여행이면 fixture 값으로 만든다."""
        with self._lock:
            if trip_id not in self._trips:
                self._trips[trip_id] = _fixture_context(trip_id, sim_from_env(), self._starts.get(trip_id))
            return self._trips[trip_id]

    def now(self, trip_id: Optional[str]) -> datetime:
        """이 여행의 판단 시각을 읽기만 한다. 문맥이 없으면 만들지 않고, 지금 시작하면 될 시각을 돌려준다.
        (문맥은 첫 계산 때 생기고 시연 시계도 그때 흐르기 시작한다. 여기서 만들면 시작 시점이 당겨진다.)"""
        with self._lock:
            ctx = self._trips.get(trip_id) if trip_id else None
        if ctx is not None:
            return ctx.now()[0]
        sim = sim_from_env()
        return (sim.now().sim if sim is not None else clock.now()).astimezone(KST)

    def clock_state(self, trip_id: Optional[str]) -> Tuple[datetime, str, bool]:
        """(판단 시각, basis_clock, 멈춤) 읽기만(계약 1.6 GET /v1/demo/clock). 문맥이 없으면 만들지 않고 지금 시작하면 될
        시계를 본다(now()와 같은 규칙). 시연 시계가 없으면 (서버 시각, "real", False)."""
        with self._lock:
            ctx = self._trips.get(trip_id) if trip_id else None
        sim = ctx.sim if ctx is not None else sim_from_env()
        if sim is None:
            return clock.now().astimezone(KST), "real", False
        return sim.now().sim.astimezone(KST), "sim", sim.paused

    def start(self, trip_id: str, sim: Optional[SimClock] = None) -> TripContext:
        """문맥을 처음부터 다시 만든다. sim을 주면 그 시연 시각의 날짜가 여행 날짜가 된다(없으면 실제 시각)."""
        with self._lock:
            self._trips[trip_id] = _fixture_context(trip_id, sim, self._starts.get(trip_id))
            return self._trips[trip_id]

    def set_start(self, trip_id: str, key: str) -> bool:
        """여행의 출발·귀가 점을 정한다(문맥을 처음 만들 때 쓴다). 이미 문맥이 있는 여행이면 아무것도 하지 않고 False:
        여행 도중에 집·현재 위치가 승인 없이 바뀌지 않게 한다. 지금은 여행을 만들 때만(문맥이 아직 없을 때) 불린다."""
        with self._lock:
            if trip_id in self._trips:
                return False
            self._starts[trip_id] = key
            return True

    def update(self, trip_id: str, **changes: Any) -> Optional[TripContext]:
        """일부 값만 바꾼다. 이미 시작한 계산은 바꾸기 전 값으로 끝난다."""
        return self.edit(trip_id, lambda ctx: changes)

    def edit(self, trip_id: str, change: Callable[[TripContext], Dict[str, Any]]) -> Optional[TripContext]:
        """지금 값을 읽어 바꿀 값을 정하는 change를 잠금 안에서 부른다.
        없는(이미 버린) 여행이면 만들지 않고 None: 늦게 끝난 계산이 끝난 여행의 문맥을 되살리지 않는다."""
        with self._lock:
            ctx = self._trips.get(trip_id)
            if ctx is None:
                return None
            self._trips[trip_id] = replace(ctx, **change(ctx))
            return self._trips[trip_id]

    def add_places(self, trip_id: str, places: Iterable[PlaceInfo]) -> None:
        """추천에 쓴 장소를 장소표에 합친다. 그래야 검색으로 새로 찾은 곳도 코스에서 place_id로 찾는다."""
        found = {p.place_id: p for p in places}
        self.edit(trip_id, lambda ctx: {"places": {**ctx.places, **found}})

    def discard(self, trip_id: str) -> bool:
        """여행이 끝나면 버린다. 없던 여행이면 False."""
        with self._lock:
            self._starts.pop(trip_id, None)
            return self._trips.pop(trip_id, None) is not None


def _fixture_context(trip_id: str, sim: Optional[SimClock], start: Optional[str] = None) -> TripContext:
    now = sim.now().sim if sim is not None else clock.now()
    day = now.astimezone(KST).date()
    fixture = make_providers(day)
    home = fixture.points.get(start) if start else None   # 고른 출발 지역. 없거나 이 파일에 없는 키면 파일의 집
    home = home or next((p.location for p in fixture.places if p.place_id == start), fixture.points[fixture.home])
    return TripContext(
        trip_id=trip_id, trip_date=day, providers=fixture, sim=sim,
        home=home, position=home,
        places={p.place_id: p for p in fixture.places},
        destinations={name: fixture.points[key] for name, key in fixture.destinations.items()},
        saved_ids=tuple(fixture.saved),
    )


contexts = TripContexts()
