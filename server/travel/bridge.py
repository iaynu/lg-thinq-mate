"""계약(schemas.py) ↔ 엔진(travel/engine) 변환. 계약 1.4 기준.

엔진에 없는 값은 지어내지 않는다: 조회 실패는 None(계약의 null)이고 0으로 바꾸지 않는다.
공급자 실패와 엔진 오류는 ApiError로 바꾼다.
"""

import logging
import re
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from math import ceil
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import schemas as s
from app.errors import ApiError
from app.times import due_at
from travel import engine as e
from travel import region_first, taste
from travel.context import KST, TripContext, contexts
from travel.engine.schemas import GeoPoint, ItineraryStop, WeatherSlot
from travel.providers import ProviderError

log = logging.getLogger(__name__)

HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
ORIGINS = {"destination_search": "destination_area", "route_corridor": "destination_area"}
AREAS = {"destination_search": "near_destination", "route_corridor": "on_route"}
FORECAST_STEP, FORECAST_SPAN = timedelta(hours=3), timedelta(hours=12)


class _Watched:
    """공급자 호출의 실패 종류를 모은다. 엔진은 실패를 EngineError나 빈 칸으로 바꿔 종류가 사라지기 때문이다.
    검색 결과에는 주입한 영업 종료를 덮어쓴다(장소표와 같은 값으로 판정하게)."""

    def __init__(self, ctx: TripContext) -> None:
        self._ctx, self._providers, self.failures = ctx, ctx.providers, set()
        self.found: Dict[str, e.PlaceInfo] = {}  # 검색에서 받은 그대로의 장소

    def __getattr__(self, name: str) -> Any:
        fn = getattr(self._providers, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                result = fn(*args, **kwargs)
            except ProviderError as exc:
                self.failures.add(exc.kind)
                raise
            if name == "route_matrix":
                self.failures.update(c.error for row in result.cells for c in row if c.error)
            elif name == "search_places":
                self.found.update({h.place.place_id: h.place for h in result})
                result = [h.model_copy(update={"place": self._ctx.as_injected(h.place)}) for h in result]
            return result

        return call


class Call:
    """엔진 호출 한 번의 입력. 여행 문맥과 시각을 처음에 한 번만 읽어 끝까지 같은 값으로 계산한다."""

    def __init__(self, ledger: s.ConditionLedger) -> None:
        self.ctx: TripContext = contexts.get(ledger.trip_id)
        self.places = {i: self.ctx.as_injected(p) for i, p in self.ctx.places.items()}
        self.providers = _Watched(self.ctx)
        self.engine = e.TravelEngine(self.providers)
        now, basis = self.ctx.now()
        self.destination, destination_id, self.area = _destination(ledger, self.ctx)
        # 분위기는 판정 조건이 아니라 취향이다(travel/taste.py). "상관없음"이면 없는 것과 같다
        self.mood = next((c.value for c in ledger.conditions if c.key == "mood" and not c.stated_unlimited), None)
        self.prefs = taste.with_mood(self.ctx.prefs, self.mood)
        self.snapshot = e.EngineSnapshot(
            trip_id=ledger.trip_id, conditions_version=ledger.version, now=now, basis_clock=basis,
            destination_place_id=destination_id,
            # destination은 판정 조건이 아니라 검색 중심이고, mood는 취향이다
            conditions=[_condition(c, now) for c in ledger.conditions if c.key not in ("destination", "mood")],
        )
        # 영업시간은 말하지 않아도 늘 확인한다. 원장에는 넣지 않고 판정 입력에만 더한다(원장·버전은 그대로)
        if not any(c.key == "hours" for c in ledger.conditions):
            self.snapshot.conditions.append(e.TripCondition(
                key="hours", value="open_during_visit", scope="trip", source="profile", updated_at=now,
                version=ledger.version))
        if any(c.key == "weather" and c.value is not None for c in ledger.conditions):
            self.snapshot.weather = self._forecast(now)

    def _forecast(self, now: datetime) -> List[WeatherSlot]:
        """앞으로 12시간 예보. 실패하면 비워 두고, 판정은 unknown(forecast_missing)이 된다."""
        center = self.destination or next(
            (self.places[i].location for i in self.ctx.saved_ids if i in self.places), None) or self.ctx.home
        slots, t = list(self.ctx.injected_weather), now
        try:
            while t <= now + FORECAST_SPAN:
                slots.append(self.providers.weather(center, t))
                t += FORECAST_STEP
        except ProviderError as exc:
            log.warning("예보 조회 실패(%s): 날씨 조건은 확인 불가로 판정합니다", exc.kind)
        return slots

    @property
    def position(self) -> e.TripPosition:
        return e.TripPosition(point=self.ctx.position, depart_at=self.snapshot.now, head_delay_s=self.ctx.head_delay_s)

    def find(self, place_ids: Sequence[str]) -> List[e.PlaceInfo]:
        missing = [p for p in place_ids if p not in self.places]
        if missing:
            raise ApiError(s.ErrorCode.NOT_FOUND, "장소 정보를 찾을 수 없습니다: " + ", ".join(missing))
        return [self.places[p] for p in place_ids]

    @contextmanager
    def errors(self) -> Iterator[None]:
        """엔진·공급자 오류를 계약 오류로 바꾼다. 그 밖의 예외는 코드 잘못이라 그대로 올린다."""
        try:
            yield
        except ProviderError as exc:
            raise self.provider_error(str(exc)) from exc
        except e.EngineError as exc:
            if exc.code in ("ROUTE_FAIL", "SEGMENT_TIME_MISSING", "PLACE_SEARCH_FAIL"):
                raise self.provider_error(str(exc)) from exc
            if exc.code in ("NO_STOPS", "DWELL_MISSING", "DWELL_INVALID", "PLACE_LOCATION_MISSING"):
                raise ApiError(s.ErrorCode.VALIDATION_ERROR, "코스를 계산할 수 없는 방문지입니다: " + str(exc)) from exc
            raise ApiError(s.ErrorCode.INTERNAL, "엔진 계산에 실패했습니다: " + str(exc)) from exc

    def provider_error(self, detail: str) -> ApiError:
        log.warning("장소·경로 조회 실패: %s %s", detail, sorted(self.providers.failures))
        if "quota" in self.providers.failures:
            return ApiError(s.ErrorCode.PROVIDER_RATE_LIMITED, "장소·경로 조회 한도를 넘었습니다")
        return ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "장소·경로 정보를 가져오지 못했습니다")


# ---- 계약 → 엔진 ---------------------------------------------------------------


def at_trip_day(value: str, ctx: TripContext) -> datetime:
    """"HH:MM"에 여행 날짜와 Asia/Seoul을 붙인다. 이미 지난 시각이어도 다음 날로 넘기지 않는다.
    상황 주입 params에만 쓴다(자정을 넘는 값은 planner._inject가 다룬다). 원장의 시각 조건은 due_at을 읽는다."""
    return datetime.combine(ctx.trip_date, time.fromisoformat(value), KST)


def _condition(c: s.TripCondition, now: datetime) -> e.TripCondition:
    """"HH:MM"은 원장의 due_at(서버가 값을 정할 때 날짜까지 정한 시각)으로 바꾼다. 그 시각이 지났으면 판정은 violated다.
    due_at이 없는 옛 원장 값은 서버와 같은 규칙(app.times.due_at: now 이후 처음 오는 그 시각)으로 읽는다.
    모양이 다른 값("여섯 시")은 그대로 넘기고, 엔진이 unknown(invalid_condition_value)으로 판정한다."""
    value = c.value
    if c.key in s.TIME_CONDITION_KEYS and isinstance(value, str) and HHMM.fullmatch(value):
        value = (c.due_at or due_at(value, now)).astimezone(KST)
    return e.TripCondition(key=c.key, value=value, scope=c.scope, source=c.source,
                           stated_unlimited=bool(c.stated_unlimited), margin_min=c.margin_min,
                           updated_at=c.updated_at, version=c.version)


def _destination(ledger: s.ConditionLedger, ctx: TripContext) -> Tuple[Optional[GeoPoint], Optional[str], str]:
    """(목적지 좌표, 목적지 place_id, 추천 범위). 목적지가 없으면 앞의 둘이, 위치를 모르면 좌표만 None이다."""
    value = next((c.value for c in ledger.conditions if c.key == "destination"), None)
    if value is None:
        return None, None, "both"
    try:
        dest = s.Destination.model_validate(value)
    except ValueError as exc:
        raise ApiError(s.ErrorCode.VALIDATION_ERROR, "목적지 조건의 모양이 계약(Destination)과 다릅니다") from exc
    if dest.lat is not None and dest.lng is not None:
        point = GeoPoint(lat=dest.lat, lng=dest.lng)
    elif dest.place_id in ctx.places:
        point = ctx.places[dest.place_id].location
    else:
        point = ctx.destinations.get(dest.name)
    return point, dest.place_id, dest.area


def saved_places(call: Call, saved: Sequence[s.ExtractedPlace]) -> List[e.PlaceInfo]:
    """찜. 인자가 비면 문맥의 찜을 쓴다(서버가 아직 늘 빈 목록을 넘긴다)."""
    if not saved:
        return [call.places[i] for i in call.ctx.saved_ids if i in call.places]
    found = []
    for item in saved:
        if item.status not in ("confirmed", "user_confirmed"):
            continue
        info = call.places.get(item.place_id or "")
        if info is None:
            log.warning("찜 %s의 장소 정보가 없어 추천에서 뺍니다", item.id)
            continue
        found.append(info.model_copy(update={"source_kind": item.source}))
    return found


def to_engine_itinerary(itinerary: s.Itinerary, visited_ids: Sequence[str] = ()) -> e.Itinerary:
    return e.Itinerary(
        id=itinerary.id, version=itinerary.version, status=itinerary.status, return_eta=itinerary.return_eta,
        stops=[ItineraryStop(place_id=x.place_id, arrive=x.arrive, depart=x.depart, dwell=e.Dwell(**x.dwell.model_dump()),
                             visited=bool(x.visited) or x.place_id in visited_ids) for x in itinerary.stops])


# ---- 엔진 → 계약 ---------------------------------------------------------------


def minutes(seconds: Optional[int]) -> Optional[int]:
    """분으로 올림. 모르는 값은 None 그대로다."""
    return None if seconds is None else ceil(seconds / 60)


def to_check(c: e.ConditionCheck, places: Optional[Dict[str, e.PlaceInfo]] = None,
             slack_min: Optional[int] = None, eta: Optional[datetime] = None) -> s.ConditionCheck:
    """places를 주면(코스 판정) 어느 방문지의 판정인지 evidence 앞에 적는다. 계약에 place_id 칸이 없다.
    slack_min은 코스의 귀가 판정에만 to_itinerary가 넘긴다(1.6.2). 엔진의 slack_min은 그대로 옮기지 않는다(_return_slack).
    귀가 판정의 예상 귀가가 다음 날이면 "다음 날"을 붙인다(지역 우선 추천을 켠 지역 파일만, travel/region_first.py).
    eta는 코스의 예상 귀가(to_itinerary), 후보 판정은 엔진의 slack_min으로 날짜를 안다."""
    evidence = c.evidence
    if c.key == "return_by":
        evidence = region_first.dated(evidence, c.basis_time, eta, c.slack_min)
    place = places.get(c.place_id) if places and c.place_id else None
    if place is not None and place.name:
        evidence = place.name + (": " + evidence if evidence else "")
    return s.ConditionCheck(
        key=c.key, state=c.state, reason_code=c.reason_code, evidence=evidence, data_source=c.data_source,
        # 계약은 fetched_at이 필수인데 엔진이 계산한 판정에는 조회 시각이 없다. 임시로 기준 시각을 넣는다(계약 요청).
        fetched_at=c.fetched_at or c.basis_time, basis_time=c.basis_time, basis_clock=c.basis_clock, flags=list(c.flags),
        slack_min=slack_min)


def _return_slack(c: e.ConditionCheck, eta: Optional[datetime]) -> Optional[int]:
    """코스 판정 c가 귀가 판정(return_by)이면 화면 시각 기준 귀가 여유(분), 아니면 None. 계산은 planner.order.return_slack."""
    if c.key != "return_by":
        return None
    from planner.order import return_slack  # planner.order가 이 파일을 import하므로 여기서 읽는다(순환 피하기)
    return return_slack(c.slack_min, eta)


def _summary(place: e.PlaceInfo) -> s.PlaceSummary:
    dates = [f.fetched_at.astimezone(KST).date() for f in (place.indoor, place.hours, place.parking, place.crowd)
             if f.fetched_at]
    source = "video" if place.source_kind == "video_analysis" else s.place_id_provider(place.place_id) or "team"
    # 기준일은 가장 오래된 정보의 날짜. 실제보다 새것으로 보이지 않게 한다.
    return s.PlaceSummary(name=place.name, data_source=source, category=place.category, as_of=min(dates, default=None),
                          address=place.address or None, region=place.region or _region_from_address(place.address))


_CITY = re.compile(r"^(.{1,6})(시|군)$")
_METRO = ("특별시", "광역시", "특별자치시")


def _region_from_address(address: Optional[str]) -> Optional[str]:
    """주소에서 시·군 이름 하나를 뽑는다(\"경상북도 경주시 …\" → \"경주\"). 뽑기 어려우면 None."""
    for word in (address or "").split():
        m = None if word.endswith(_METRO) else _CITY.match(word)  # 서울특별시·부산광역시 같은 광역 이름은 시·군 이름이 아니다
        if m:
            return m.group(1)
    return None


def to_candidate(c: e.Candidate, place: e.PlaceInfo, detour_known: bool, mood: Any = None,
                 region: Optional[str] = None) -> s.Candidate:
    """region: 고른 지역(지역 우선 추천, travel/region_first.py). 먼 곳 안내(notice, 1.6.6)와 묶음 제목 지역화에 쓴다."""
    return s.Candidate(
        id="candidate-" + c.place_id, list_version=c.list_version, place_id=c.place_id, rank=c.rank,
        origin=ORIGINS.get(c.origin, c.origin), area=AREAS.get(c.origin), similar_to=c.similar_to,
        checks=[to_check(x) for x in c.checks],
        taste=s.Taste(score=c.taste.score, reasons=taste.describe(c.taste.reasons, mood)),
        place=_summary(place), travel_min=minutes(c.drive_s), detour_min=minutes(c.detour_s) if detour_known else None,
        theme=region_first.theme_title(c.theme, region), notice=region_first.notice(c.place_id, c.checks, region))


def _stop_place(place: Optional[e.PlaceInfo]) -> Optional[s.PlaceSummary]:
    """장소 정보나 이름을 모르면 지어내지 않고 비운다."""
    return _summary(place) if place is not None and place.name else None


def to_itinerary(itinerary: e.Itinerary, ledger: s.ConditionLedger, places: Dict[str, e.PlaceInfo]) -> s.Itinerary:
    return s.Itinerary(
        id=itinerary.id, version=itinerary.version, status="draft", condition_version=ledger.version,
        stops=[s.Stop(place_id=x.place_id, arrive=x.arrive, depart=x.depart, visited=x.visited,
                      dwell=s.Dwell(**x.dwell.model_dump()), place=_stop_place(places.get(x.place_id)))
               for x in itinerary.stops],
        return_eta=itinerary.return_eta,
        checks=[to_check(c, places, _return_slack(c, itinerary.return_eta), itinerary.return_eta)
                for c in itinerary.checks],
        route_ref=itinerary.route_ref)
