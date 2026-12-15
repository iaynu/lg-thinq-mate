"""영상에서 찜한 장소에 들를 때의 실제 우회 시간.

귀갓길(기준 출발지 → 집)을 바로 갈 때와 찜한 곳을 거칠 때의 자동차 이동 시간을 카카오모빌리티 길찾기로 구해 뺍니다.
- 시연 시나리오의 집에는 실제 좌표가 없어, 설정(GILMOK_TRIP_ORIGIN·GILMOK_HOME)의 장소를 지도에서 찾아 기준으로 씁니다.
- 부르는 시각의 교통 상황 기준입니다. 받지 못한 값은 짐작하지 않고 보류 사유를 남깁니다.
- 결과는 회차 메모리에만 두고 파일에 남기지 않습니다.
"""
import asyncio
import logging
from datetime import datetime, timezone
from math import asin, ceil, cos, radians, sin, sqrt

from .config import Settings
from .gilmok_engine import MAX_DETOUR_MIN
from .providers import Location, Point, ProviderError, Providers, ProviderQuotaExceeded
from .video_places import normalized

logger = logging.getLogger(__name__)
MAX_SPEED_KMH = 120  # 이 속도로 직선으로 달려도 우회 한도를 넘는 곳은 길찾기를 부르지 않습니다.
SAME_PLACE_KM = 0.1
PARALLEL = 5

CHECKING = "실제 우회 시간을 확인하고 있어요."
NO_POSITION = "지도에서 위치가 확인되지 않아 우회 시간을 구할 수 없어요."
ESTIMATED = "영상에서 추정한 후보라 우회 시간을 비교하지 않아요."
SAME_AS_ORIGIN = "귀갓길 출발지와 같은 곳이에요."
NO_BASIS = "귀갓길의 출발지나 집 위치를 지도에서 확인하지 못했어요."
NO_ROUTE = "길찾기에서 우회 시간을 받지 못했어요."
OVER_LIMIT = "길찾기 호출 한도를 넘어 우회 시간을 구하지 못했어요."


def distance_km(a: Point, b: Point) -> float:
    lat1, lat2 = radians(a.lat), radians(b.lat)
    half = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(radians(b.lng - a.lng) / 2) ** 2
    return 2 * 6371 * asin(sqrt(half))


def hold(reason: str, *, retry: bool = False) -> dict:
    return {"reason": reason, "retry": retry}


def precheck(place: dict) -> dict | None:
    """길찾기를 부르지 않고도 비교할 수 없는 찜이면 보류 사유를 돌려줍니다."""
    if place.get("verification_status") == "candidate":
        return hold(ESTIMATED)
    if place.get("latitude") is None or place.get("longitude") is None:
        return hold(NO_POSITION)
    return None


class DetourService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.places: dict[str, Location] = {}  # 기준 위치. 서버가 켜져 있는 동안만 기억합니다.

    async def place(self, providers: Providers, text: str) -> Location:
        if text not in self.places:
            found = await providers.locate(text)
            exact = [row for row in found if normalized(row.name) == normalized(text)]
            if len(exact or found) != 1:
                raise ProviderError("기준 위치를 한 곳으로 정하지 못했습니다.")
            self.places[text] = (exact or found)[0]
        return self.places[text]

    def home_label(self) -> str:
        """직접 설정한 집 주소는 화면에 내보내지 않습니다."""
        home = self.settings.gilmok_home
        return home if home == Settings.model_fields["gilmok_home"].default else "설정한 집"

    async def prepare(self, room, providers: Providers, *, fresh: bool = False) -> bool:
        """찜한 곳의 우회 시간을 room.detours에 채웁니다. 새로 채운 값이 있으면 True입니다."""
        async with room.routing:
            round_id = room.round_id
            known = {} if fresh else room.detours
            wanted = {item["id"]: item["video_place"] for item in room.items
                      if item.get("video_place") and item["status"] == "pending" and known.get(item["id"], {"retry": True}).get("retry")}
            if not wanted:
                return False
            basis, found = await self.measure(providers, wanted)
            if room.round_id != round_id:
                return False
            room.detours = {**known, **found}
            room.route_basis = basis or (None if fresh else room.route_basis)
            return True

    async def measure(self, providers: Providers, wanted: dict[str, dict]) -> tuple[dict | None, dict[str, dict]]:
        found = {key: held for key, place in wanted.items() if (held := precheck(place))}
        rest = {key: Point(lat=place["latitude"], lng=place["longitude"]) for key, place in wanted.items() if key not in found}
        if not rest:
            return None, found
        try:
            origin, home = [Point(lat=row.lat, lng=row.lng) for row in (
                await self.place(providers, self.settings.gilmok_trip_origin), await self.place(providers, self.settings.gilmok_home))]
        except ProviderError:
            return None, found | dict.fromkeys(rest, hold(NO_BASIS, retry=True))
        try:
            # 교통 상황이 같은 값끼리 빼도록 직행 시간도 매번 함께 구합니다.
            direct = await providers.route(origin, home)
        except ProviderError as error:
            return None, found | dict.fromkeys(rest, self.failed(error))
        gate = asyncio.Semaphore(PARALLEL)

        async def one(point: Point) -> dict:
            away = distance_km(origin, point)
            if away < SAME_PLACE_KM:
                return hold(SAME_AS_ORIGIN)
            fastest_min = (away + distance_km(point, home)) / MAX_SPEED_KMH * 60
            if fastest_min - direct.duration_sec / 60 > MAX_DETOUR_MIN:
                return hold(f"출발지에서 직선으로 약 {away:.0f}km 떨어져 있어 최대 우회 {MAX_DETOUR_MIN}분을 넘어요.")
            try:
                async with gate:
                    via = await providers.route(origin, home, point)
            except ProviderError as error:
                return self.failed(error)
            to_stop, onward = via.legs_sec
            return {"detour_min": max(0, ceil((via.duration_sec - direct.duration_sec) / 60)),
                    "onward_share": onward / max(1, to_stop + onward)}

        found |= zip(rest, await asyncio.gather(*map(one, rest.values())))
        return {"origin": self.settings.gilmok_trip_origin, "home": self.home_label(), "direct_min": round(direct.duration_sec / 60),
                "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}, found

    @staticmethod
    def failed(error: ProviderError) -> dict:
        logger.info("Detour route failed: %s", type(error).__name__)
        return hold(OVER_LIMIT if isinstance(error, ProviderQuotaExceeded) else NO_ROUTE, retry=True)
