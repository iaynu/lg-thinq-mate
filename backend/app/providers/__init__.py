"""M7 장소 데이터 계층: 바깥 서비스(장소 검색·경로·날씨)와 사전 적재 장소를 부르는 하나뿐인 창구입니다(K-02).

    providers = Providers(settings, client)
    await providers.search_places("카페", Area(lat=37.49, lng=127.49, label="양평군"))
    await providers.route_matrix([Point(...), Point(...)])
    await providers.route(origin, destination, via)  # 자동차 길찾기 한 건(길목의 우회 시간)
    await providers.weather(area, t)
    await providers.locate("양평")                    # 목적지 말 → 좌표 후보(C-12)
    await providers.nearby("attraction", area)       # 목적지 주변 여행지(C-12)
    providers.preloaded("yangpyeong_01")
    providers.team_fact(place_id)                    # 데모 지역 실사 팀 확인값
    providers.tour(area)                             # 적재해 둔 관광공사 장소

지키는 규칙
- 함수 이름과 반환 모양은 개발 B 초안이고, 소비자인 개발 C가 확정합니다(13-6 보완 4).
- 키와 호출 한도는 여기서만 다룹니다. M3·M4·M5는 이 클래스만 씁니다.
- 검색 결과는 저장하지 않습니다. 저장해도 되는 값은 storable()이 돌려주는 place_id·provider·조회 시각뿐입니다.
- 값을 받지 못하면 지어내지 않고 ProviderError를 올립니다. 순위·조건 판정·시각 계산은 하지 않습니다.

방식(PROVIDERS_MODE)
- live: 실제 호출 / replay: 녹화 응답만 / record: 실제 호출 뒤 녹화 / auto: 카카오 키가 있으면 live, 없으면 replay
"""
import json
from datetime import datetime, timezone

import httpx
from pydantic import TypeAdapter, ValidationError

from ..config import Settings
from . import budget as budgets
from . import kakao, visitkorea
from .replay import Fixtures
from .types import (Area, Location, NearbyKind, PlaceHit, Point, PreloadedPlace, ProviderError, ProviderQuotaExceeded,
                    ProviderUnavailable, Route, RouteMatrix, StoredPlaceRef, TeamFact, TourKind, TourPlace, TourRegion, WeatherReport,
                    distance_m)

__all__ = ["Area", "Location", "NearbyKind", "PlaceHit", "Point", "PreloadedPlace", "ProviderError", "ProviderQuotaExceeded",
           "ProviderUnavailable", "Providers", "Route", "RouteMatrix", "StoredPlaceRef", "TeamFact", "TourKind",
           "TourPlace", "TourRegion", "WeatherReport", "distance_m", "storable"]

HITS = TypeAdapter(list[PlaceHit])
LOCATIONS = TypeAdapter(list[Location])
ROUTE = TypeAdapter(Route)
PRELOADED = TypeAdapter(list[PreloadedPlace])
FACTS = TypeAdapter(list[TeamFact])
TOUR = TypeAdapter(list[TourRegion])


def storable(hit: PlaceHit) -> StoredPlaceRef:
    """검색 결과에서 저장해도 되는 값만 남깁니다(이름·주소·좌표는 필요할 때 다시 조회합니다)."""
    return StoredPlaceRef(place_id=hit.place_id, provider=hit.provider, fetched_at=hit.fetched_at)


def area_key(area: Area | None) -> dict | None:
    return None if area is None else {"lat": round(area.lat, 3), "lng": round(area.lng, 3), "radius_m": area.radius_m}


class Providers:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.settings, self.client = settings, client
        self.fixtures = Fixtures(settings.project_path(settings.providers_fixture_dir))
        self._preloaded: list[PreloadedPlace] | None = None
        self._facts: dict[str, TeamFact] | None = None
        self._tour: list[TourRegion] | None = None

    @property
    def mode(self) -> str:
        mode = self.settings.providers_mode
        if mode == "auto":
            return "live" if kakao.configured(self.settings) and self.client else "replay"
        return mode

    async def search_places(self, query: str, area: Area | None = None) -> list[PlaceHit]:
        """장소 검색. area.label이 있으면 검색어 앞에 붙이고, 좌표와 반경으로 범위를 좁힙니다. 순서는 바깥 서비스가 준 그대로입니다."""
        text = " ".join(part for part in ((area.label if area else ""), query.strip()) if part)
        if not text:
            return []
        request = {"query": text, "area": area_key(area)}
        return await self.fetch("search_places", request, HITS, lambda: kakao.search_places(self.client, self.settings, text, area))

    async def locate(self, text: str) -> list[Location]:
        """목적지 말("양평", "두물머리")을 좌표 후보로 바꿉니다(C-12). 지역·주소가 먼저, 없으면 장소 이름으로 찾습니다.
        여럿이면 고르지 않고 모두 돌려줍니다(되묻기는 M2). 못 찾으면 빈 목록이고 좌표를 짐작하지 않습니다."""
        text = " ".join(text.split())[:40]
        if not text:
            return []
        return await self.fetch("locate", {"text": text}, LOCATIONS, lambda: kakao.locate(self.client, self.settings, text))

    async def nearby(self, kind: NearbyKind, area: Area) -> list[PlaceHit]:
        """범위 안의 여행지 한 종류(관광명소·문화시설·카페·음식점)(C-12). 범위는 개발 C(M5)가 정해 넘기고, 순위도 C가 매깁니다."""
        request = {"kind": kind, "area": area_key(area)}
        return await self.fetch("nearby", request, HITS, lambda: kakao.nearby(self.client, self.settings, kind, area))

    async def fetch(self, name: str, request: dict, adapter: TypeAdapter, live):
        """replay면 녹화 응답, live면 실제 호출, record면 실제 호출 뒤 녹화합니다."""
        if self.mode == "replay":
            return adapter.validate_python(self.fixtures.find(name, request))
        if not self.client:
            raise ProviderUnavailable("HTTP 클라이언트가 없습니다.")
        result = await live()
        if self.mode == "record":
            self.fixtures.record(name, request, json.loads(adapter.dump_json(result)))
        return result

    async def route_matrix(self, points: list[Point]) -> RouteMatrix:
        """지점 사이 이동 시간·거리. 실제 경로 API는 개발 C의 S4 실험 결과를 받은 뒤 붙입니다. 지금은 녹화 응답만 돌려줍니다."""
        request = {"points": [{"lat": round(point.lat, 4), "lng": round(point.lng, 4)} for point in points]}
        if self.mode != "replay":
            raise ProviderUnavailable("route_matrix: 실제 경로 API가 아직 연결되지 않았습니다(S4 결과 대기).")
        return RouteMatrix.model_validate(self.fixtures.find("route_matrix", request))

    async def route(self, origin: Point, destination: Point, via: Point | None = None) -> Route:
        """자동차 길찾기 한 건(지금 교통 기준). 여러 지점을 한꺼번에 묻는 route_matrix와 따로, 경유지 하나의 우회 시간을 구할 때 씁니다."""
        request = {name: {"lat": round(point.lat, 4), "lng": round(point.lng, 4)} if point else None
                   for name, point in (("origin", origin), ("destination", destination), ("via", via))}
        return await self.fetch("route", request, ROUTE, lambda: kakao.route(self.client, self.settings, origin, destination, via))

    async def weather(self, area: Area, t: datetime) -> WeatherReport:
        """그 지역 그 시각의 날씨. 실제 날씨 API는 개발 C의 S5 실험 결과를 받은 뒤 붙입니다. 지금은 녹화 응답만 돌려줍니다."""
        hour = t.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        request = {"area": area_key(area), "t": hour.isoformat()}
        if self.mode != "replay":
            raise ProviderUnavailable("weather: 실제 날씨 API가 아직 연결되지 않았습니다(S5 결과 대기).")
        return WeatherReport.model_validate(self.fixtures.find("weather", request))

    def preloaded(self, video_id: str) -> list[PreloadedPlace]:
        """그 영상에 대해 팀이 미리 등록한 장소(C-11). 없으면 빈 목록입니다."""
        if self._preloaded is None:
            path = self.settings.project_path(self.settings.preloaded_places_path)
            try:
                self._preloaded = PRELOADED.validate_json(path.read_text(encoding="utf-8")) if path.exists() else []
            except (ValidationError, ValueError) as exc:
                raise ProviderError(f"사전 적재 장소 파일을 읽지 못했습니다: {path.name}") from exc
        return [place for place in self._preloaded if place.video_id == video_id]

    def team_fact(self, place_id: str) -> TeamFact | None:
        """팀이 실사로 확인한 영업시간·주차(source=team_survey). 확인하지 않은 곳은 None이고, M4는 '확인 불가'로 판정합니다."""
        if self._facts is None:
            path = self.settings.project_path(self.settings.team_survey_path)
            try:
                rows = FACTS.validate_json(path.read_text(encoding="utf-8")) if path.exists() else []
            except (ValidationError, ValueError) as exc:
                raise ProviderError(f"실사 확인값 파일을 읽지 못했습니다: {path.name}") from exc
            self._facts = {row.place_id: row for row in rows}
        return self._facts.get(place_id)

    def tour_regions(self) -> list[TourRegion]:
        """적재한 관광공사 지역과 적재 기준 시각. 아직 적재하지 않았으면 빈 목록입니다."""
        if self._tour is None:
            path = self.settings.project_path(self.settings.tour_places_path)
            try:
                self._tour = TOUR.validate_json(path.read_text(encoding="utf-8")) if path.exists() else []
            except (ValidationError, ValueError) as exc:
                raise ProviderError(f"관광공사 장소 파일을 읽지 못했습니다: {path.name}") from exc
        return self._tour

    def tour(self, area: Area, kind: TourKind | None = None) -> list[TourPlace]:
        """범위 안의 관광공사 장소(가까운 순). 적재한 파일만 읽어 바깥 호출이 없습니다. 카카오와의 중복은 travel.tour.merge로 없앱니다."""
        found = [place for region in self.tour_regions() for place in region.places
                 if (kind is None or place.kind == kind) and distance_m(area, place) <= area.radius_m]
        return sorted(found, key=lambda place: distance_m(area, place))

    async def fetch_tour_region(self, sido: str, sigungu: str) -> TourRegion:
        """관광공사에서 시·군·구 하나를 새로 받습니다(적재용, scripts/load_tour.py). 파일은 바꾸지 않습니다."""
        if not self.client:
            raise ProviderUnavailable("HTTP 클라이언트가 없습니다.")
        places, total = await visitkorea.region_places(self.client, self.settings, sido, sigungu)
        return TourRegion(region=f"{sido} {sigungu}", loaded_at=datetime.now(timezone.utc), total=total, places=places)

    def save_tour_region(self, region: TourRegion):
        """지역 하나를 파일에 남깁니다. 같은 지역은 바꾸고 다른 지역은 그대로 둡니다."""
        regions = [kept for kept in self.tour_regions() if kept.region != region.region] + [region]
        path = self.settings.project_path(self.settings.tour_places_path)
        part = path.with_suffix(".part")
        part.write_bytes(TOUR.dump_json(regions, indent=1))
        part.replace(path)
        self._tour = regions

    def usage(self) -> list[dict]:
        """서비스별 호출 수와 한도(3주차 호출 한도 점검용)."""
        return budgets.usage()
