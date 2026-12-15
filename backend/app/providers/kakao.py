"""카카오 로컬(키워드·주소·카테고리 검색)과 카카오모빌리티 자동차 길찾기. 이 프로젝트에서 카카오를 부르는 곳은 이 파일 하나입니다.

요청 주소와 응답 필드는 카카오 로컬 API 개발 가이드 기준입니다. 공급자 문서로 다시 확인한 뒤 확정합니다(개정안 12-5).
"""
import logging
from datetime import datetime, timezone

import httpx

from ..config import Settings
from .budget import budget
from .types import Area, Location, NearbyKind, PlaceHit, Point, ProviderError, ProviderUnavailable, Route

logger = logging.getLogger(__name__)
BASE = "https://dapi.kakao.com/v2/local/search"
DIRECTIONS = "https://apis-navi.kakaomobility.com/v1/directions"
# 목적지 주변 여행지 종류 → 카카오 카테고리 그룹 코드
CATEGORY = {"attraction": "AT4", "culture": "CT1", "cafe": "CE7", "food": "FD6"}


def configured(settings: Settings) -> bool:
    return bool(settings.kakao_rest_api_key.get_secret_value().strip())


async def get(client: httpx.AsyncClient, settings: Settings, path: str, params: dict) -> list[dict]:
    """카카오 응답의 documents를 그대로 돌려줍니다. 키가 없으면 ProviderUnavailable, 한도를 넘으면 ProviderQuotaExceeded입니다."""
    key = settings.kakao_rest_api_key.get_secret_value().strip()
    if not key:
        raise ProviderUnavailable("KAKAO_REST_API_KEY가 없습니다.")
    budget("kakao", settings.providers_kakao_daily_limit, settings.providers_kakao_minute_limit).spend()
    try:
        response = await client.get(f"{BASE}/{path}", params=params, headers={"Authorization": f"KakaoAK {key}"}, timeout=8)
        response.raise_for_status()
        rows = response.json().get("documents", [])
        return [row for row in rows if isinstance(row, dict)]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        logger.info("Kakao Local %s failed: %s", path, type(exc).__name__)
        raise ProviderError("카카오 장소 검색에 연결하지 못했습니다.") from exc


def around(area: Area | None) -> dict:
    return {"x": area.lng, "y": area.lat, "radius": area.radius_m} if area else {}


async def keyword_search(client: httpx.AsyncClient, settings: Settings, query: str, area: Area | None = None,
                         size: int = 5) -> list[dict]:
    return await get(client, settings, "keyword.json", {"query": query, "size": size} | around(area))


def to_hit(row: dict) -> PlaceHit | None:
    try:
        return PlaceHit(place_id=str(row["id"]), name=str(row["place_name"]),
                        category=str(row.get("category_group_name") or row.get("category_name") or ""),
                        address=str(row.get("road_address_name") or row.get("address_name") or ""),
                        lat=float(row["y"]), lng=float(row["x"]), provider="kakao", fetched_at=datetime.now(timezone.utc))
    except (KeyError, TypeError, ValueError):
        return None


async def search_places(client: httpx.AsyncClient, settings: Settings, query: str, area: Area | None) -> list[PlaceHit]:
    rows = await keyword_search(client, settings, query, area)
    return [hit for hit in map(to_hit, rows) if hit]


def to_location(row: dict) -> Location | None:
    """주소 검색 결과 한 줄. address_type이 REGION이면 시·군·구 같은 지역, 나머지는 도로명·지번 주소입니다."""
    try:
        name = str(row["address_name"])
        return Location(kind="region" if row.get("address_type") == "REGION" else "address", name=name, address=name,
                        lat=float(row["y"]), lng=float(row["x"]), provider="kakao", fetched_at=datetime.now(timezone.utc))
    except (KeyError, TypeError, ValueError):
        return None


def broad(row: dict) -> bool:
    """시·도·시군구 단위 지역인지(동·읍·면·리가 아닌지)."""
    address = row.get("address") or {}
    # 법정동은 region_3depth_name, 행정동(예: 양평1동)은 region_3depth_h_name에 동 이름이 들어옵니다.
    return row.get("address_type") == "REGION" and not any(
        str(address.get(key) or "").strip() for key in ("region_3depth_name", "region_3depth_h_name"))


async def locate(client: httpx.AsyncClient, settings: Settings, text: str, size: int = 3) -> list[Location]:
    """목적지 말을 좌표 후보로. 지역·주소 검색이 먼저이고, 없으면 장소 이름으로 찾습니다(예: '두물머리').

    여행 목적지는 보통 시·군 단위라서, 시·군·구 단위 결과가 있으면 그것만 돌려줍니다.
    '양평'은 주소 검색에서 서울 영등포구 양평동만 나오므로 '양평시'·'양평군'으로 한 번 더 찾아 경기 양평군을 찾습니다.
    '양평동'처럼 동까지 말하면 시·군 재검색에서 나오는 것이 없어 동이 그대로 남습니다.
    """
    rows = await get(client, settings, "address.json", {"query": text, "size": 10})
    if not any(map(broad, rows)):
        for suffix in ("시", "군"):
            rows += await get(client, settings, "address.json", {"query": text + suffix, "size": 10})
    if any(map(broad, rows)):
        rows = [row for row in rows if broad(row)]
    found, seen = [], set()
    for location in map(to_location, rows):
        if location and location.name not in seen:
            seen.add(location.name)
            found.append(location)
    if found:
        return found[:size]
    hits = [hit for hit in map(to_hit, await keyword_search(client, settings, text, size=size)) if hit]
    return [Location(kind="place", name=hit.name, address=hit.address, lat=hit.lat, lng=hit.lng, place_id=hit.place_id,
                     provider="kakao", fetched_at=hit.fetched_at) for hit in hits]


async def nearby(client: httpx.AsyncClient, settings: Settings, kind: NearbyKind, area: Area, size: int = 15) -> list[PlaceHit]:
    """그 범위 안의 한 종류 장소(카테고리 검색). 순서는 카카오가 준 그대로이고 순위는 매기지 않습니다."""
    rows = await get(client, settings, "category.json", {"category_group_code": CATEGORY[kind], "size": size} | around(area))
    return [hit for hit in map(to_hit, rows) if hit]


async def route(client: httpx.AsyncClient, settings: Settings, origin: Point, destination: Point, via: Point | None = None) -> Route:
    """지금 교통 기준 자동차 이동 시간과 거리. 경유지는 하나까지 받습니다. 길을 찾지 못하면 ProviderError입니다."""
    key = settings.kakao_rest_api_key.get_secret_value().strip()
    if not key:
        raise ProviderUnavailable("KAKAO_REST_API_KEY가 없습니다.")
    budget("kakao_navi", settings.providers_kakao_navi_daily_limit, settings.providers_kakao_navi_minute_limit).spend()
    params = {"origin": f"{origin.lng},{origin.lat}", "destination": f"{destination.lng},{destination.lat}", "summary": "true"}
    if via:
        params["waypoints"] = f"{via.lng},{via.lat}"
    try:
        response = await client.get(DIRECTIONS, params=params, headers={"Authorization": f"KakaoAK {key}"}, timeout=6)
        response.raise_for_status()
        found = response.json()["routes"][0]
        if found["result_code"] != 0:
            raise ProviderError(f"길을 찾지 못했습니다(result_code {found['result_code']}).")
        legs = [int(section["duration"]) for section in found["sections"]]
        if len(legs) != (2 if via else 1):
            raise ValueError("sections")
        return Route(duration_sec=found["summary"]["duration"], distance_m=found["summary"]["distance"], legs_sec=legs,
                     provider="kakao", fetched_at=datetime.now(timezone.utc))
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
        logger.info("Kakao directions failed: %s", type(exc).__name__)
        raise ProviderError("카카오모빌리티 길찾기에 연결하지 못했습니다.") from exc
