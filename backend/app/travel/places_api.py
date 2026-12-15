"""GET /v1/places/nearby: 카카오와 관광공사 장소를 중복 없이 합친 추천 후보(개발 B → 개발 C).

가까운 순으로 모두 돌려줄 뿐 순위·조건 판정은 하지 않습니다(M4의 몫). 카카오 값은 그때그때 조회한 것이라 응답을 저장하지 않습니다(R-11).
"""
import asyncio
import logging
from datetime import date, datetime
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel

from ..config import Settings
from ..providers import Area, NearbyKind, PlaceHit, ProviderError, Providers, distance_m
from ..wake import LOOPBACK
from .tour import Spot, merge

logger = logging.getLogger(__name__)
Kind = Literal["attraction", "culture", "cafe", "food", "leports", "shopping"]
KAKAO_KINDS = get_args(NearbyKind)
CREDIT = "출처: 한국관광공사"


class Photo(BaseModel):
    url: str
    license: str
    editable: bool  # False면 자르기·합성 금지(공공누리 3유형)
    credit: str = CREDIT


class NearbyPlace(BaseModel):
    id: str  # "kakao:…" 또는 "tour:…". place_id가 없는 곳도 구분할 수 있는 키
    name: str
    kind: Kind  # 두 서비스의 분류를 하나로 맞춘 값
    category: str  # 카카오가 준 분류. 관광공사에만 있으면 빈 문자열
    address: str
    lat: float
    lng: float
    distance_m: int  # 요청한 좌표에서의 직선거리
    sources: list[Literal["kakao", "visitkorea"]]
    place_id: str | None  # 카카오 장소 ID
    tour_content_id: str | None
    # on_map 카카오에 있음 / unsure 같은 곳인지 사람이 확인해야 함 / not_found 카카오에서 못 찾음(폐업·개명 가능)
    map_check: Literal["on_map", "unsure", "not_found"]
    maybe_same: list[str]  # 같은 곳일 수 있는 카카오 place_id. 함께 추천하지 않는 것이 안전합니다.
    photo: Photo | None
    tour_modified_on: date | None


class LoadedRegion(BaseModel):
    region: str
    loaded_at: datetime


class NearbyPlaces(BaseModel):
    places: list[NearbyPlace]
    kakao: Literal["live", "fixture"]  # fixture면 카카오 키가 없어 지어낸 예시 값을 쓴 것입니다.
    failed_kinds: list[Kind]  # 카카오에서 받지 못한 종류. 비어 있지 않으면 결과가 일부입니다.
    tour_regions: list[LoadedRegion]  # 관광공사 자료가 있는 지역. 이 밖의 좌표에서는 카카오 결과만 나옵니다.


def to_place(spot: Spot, kind: Kind, area: Area) -> NearbyPlace:
    tour = spot.tour
    return NearbyPlace(
        id=f"kakao:{spot.place_id}" if spot.place_id else f"tour:{tour.content_id}", name=spot.name, kind=kind,
        category=spot.category if "kakao" in spot.sources else "", address=spot.address, lat=spot.lat, lng=spot.lng,
        distance_m=round(distance_m(area, spot)), sources=spot.sources, place_id=spot.place_id,
        tour_content_id=tour.content_id if tour else None,
        map_check="on_map" if spot.place_id else "unsure" if spot.maybe_same else "not_found", maybe_same=spot.maybe_same,
        photo=Photo(url=tour.image_url, license=tour.image_license, editable=tour.image_license in ("Type1", "Type6"))
        if tour and tour.image_url else None,
        tour_modified_on=tour.modified_at if tour else None)


async def find_nearby(providers: Providers, area: Area, kinds: list[Kind]) -> NearbyPlaces:
    async def ask(kind: Kind) -> list[PlaceHit] | None:
        try:
            return await providers.nearby(kind, area)
        except ProviderError as exc:
            logger.info("Nearby %s failed: %s", kind, type(exc).__name__)
            return None

    asked = [kind for kind in kinds if kind in KAKAO_KINDS]
    answers = dict(zip(asked, await asyncio.gather(*map(ask, asked))))
    kind_of = {hit.place_id: kind for kind, hits in answers.items() for hit in hits or []}
    hits = [hit for found in answers.values() for hit in found or []]
    # 관광공사는 카페를 음식점으로 분류하는 등 종류가 달라, 카카오 결과와 이어진 곳은 종류와 관계없이 정보를 붙입니다.
    tour = [place for place in providers.tour(area) if place.kind in kinds or place.place_id in kind_of]
    places = [to_place(spot, kind_of.get(spot.place_id) or spot.tour.kind, area) for spot in merge(hits, tour)]
    return NearbyPlaces(
        places=sorted(places, key=lambda place: place.distance_m), kakao="fixture" if providers.mode == "replay" else "live",
        failed_kinds=[kind for kind, found in answers.items() if found is None],
        tour_regions=[LoadedRegion(region=region.region, loaded_at=region.loaded_at) for region in providers.tour_regions()])


def build_places_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1/places", tags=["Travel places"])

    @router.get("/nearby", response_model=NearbyPlaces)
    async def nearby(
        request: Request, response: Response,
        lat: Annotated[float, Query(ge=-90, le=90)], lng: Annotated[float, Query(ge=-180, le=180)],
        radius_m: Annotated[int, Query(ge=1, le=20_000)] = 5000,
        kind: Annotated[list[Kind], Query(description="여러 종류는 kind=attraction&kind=food처럼 되풀이합니다.")] = ["attraction"],
    ) -> NearbyPlaces:
        # 부를 때마다 카카오 호출 한도를 쓰므로 길목 API처럼 이 PC에서만 받습니다.
        if request.client is None or request.client.host not in LOOPBACK:
            raise HTTPException(403, "장소 조회는 로컬에서 불러 주세요.")
        response.headers["Cache-Control"] = "no-store"
        try:
            return await find_nearby(Providers(settings, request.app.state.http), Area(lat=lat, lng=lng, radius_m=radius_m),
                                     list(dict.fromkeys(kind)))
        except ProviderError as exc:
            raise HTTPException(500, str(exc)) from exc

    return router
