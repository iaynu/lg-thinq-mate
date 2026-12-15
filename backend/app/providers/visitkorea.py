"""한국관광공사 국문 관광정보(TourAPI, KorService2). 이 프로젝트에서 관광공사를 부르는 곳은 이 파일 하나입니다.

요청 주소, 기능 이름, 응답 필드는 공공데이터포털 명세(데이터 15101578, 2026-12-14 확인) 기준입니다.
화면이 뜰 때마다 부르지 않고, scripts/load_tour.py로 한 지역을 받아 파일에 적재해 두고 씁니다.
관광공사 값은 이용허락범위 제한이 없어 저장할 수 있습니다. 카카오 검색 결과(place_id만 저장)와 규칙이 다릅니다.
"""
import logging
from datetime import datetime
from urllib.parse import unquote

import httpx

from ..config import Settings
from .budget import budget
from .types import TOUR_IMAGE_LICENSES, ProviderError, ProviderUnavailable, TourPlace

logger = logging.getLogger(__name__)
BASE = "https://apis.data.go.kr/B551011/KorService2"
PAGE_SIZE = 100
# 관광타입 → 우리 종류. 축제(15)는 날짜가 지나면 쓸 수 없고, 여행코스(25)는 한 지점이 아니며, 숙박(32)은 경유지가 아니라 뺍니다.
KINDS = {"12": "attraction", "14": "culture", "28": "leports", "38": "shopping", "39": "food"}


def configured(settings: Settings) -> bool:
    return bool(settings.visitkorea_api_key.get_secret_value().strip())


async def get(client: httpx.AsyncClient, settings: Settings, operation: str, params: dict) -> tuple[list[dict], int]:
    """(item 목록, 전체 건수). 주소에 인증키가 들어가므로 오류에 주소를 남기지 않습니다(from None)."""
    # 포털은 같은 키를 '인코딩'과 '디코딩' 두 모양으로 줍니다. 어느 쪽을 넣어도 되도록 풀어 쓰고, 인코딩은 httpx가 합니다.
    key = unquote(settings.visitkorea_api_key.get_secret_value().strip())
    if not key:
        raise ProviderUnavailable("VISITKOREA_API_KEY가 없습니다.")
    budget("visitkorea", settings.providers_visitkorea_daily_limit, settings.providers_visitkorea_minute_limit).spend()
    common = {"serviceKey": key, "MobileOS": "ETC", "MobileApp": "AppTest", "_type": "json"}
    try:
        response = await client.get(f"{BASE}/{operation}", params=common | params, timeout=15)
        payload = response.json()
        if denied := payload.get("OpenAPI_ServiceResponse"):
            raise ProviderError(f"관광공사 API가 거절했습니다: {denied['cmmMsgHeader']['errMsg']}")
        response.raise_for_status()
        header, body = payload["response"]["header"], payload["response"]["body"]
        if header["resultCode"] != "0000":
            raise ProviderError(f"관광공사 API 오류: {header['resultCode']} {header['resultMsg']}")
        rows = (body.get("items") or {}).get("item") or []  # 결과가 없으면 items가 빈 문자열입니다.
        return [rows] if isinstance(rows, dict) else rows, int(body["totalCount"])
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.info("VisitKorea %s failed: %s", operation, type(exc).__name__)
        raise ProviderError("관광공사 API에서 값을 받지 못했습니다.") from None


async def code_of(client: httpx.AsyncClient, settings: Settings, name: str, parent: dict) -> str:
    rows, _ = await get(client, settings, "ldongCode2", {"numOfRows": PAGE_SIZE, "pageNo": 1} | parent)
    for row in rows:
        if row.get("name") == name:
            return str(row["code"])
    raise ProviderError(f"'{name}'의 법정동 코드를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(str(row.get('name')) for row in rows)}")


def to_place(row: dict) -> TourPlace | None:
    """좌표나 이름이 없거나 우리가 쓰지 않는 종류면 None입니다. 저작권 유형을 모르는 사진은 쓰지 않습니다."""
    try:
        licence, image = str(row.get("cpyrhtDivCd") or ""), str(row.get("firstimage") or "")
        # 일부 사진만 http 주소로 옵니다. 같은 서버가 https로도 주므로 바꿔 둡니다(HTTPS 화면에서 막히지 않게).
        image = image.replace("http://tong.visitkorea.or.kr/", "https://tong.visitkorea.or.kr/")
        usable = bool(image) and licence in TOUR_IMAGE_LICENSES
        lat, lng = float(row["mapy"]), float(row["mapx"])
        if not (33 <= lat <= 39 and 124 <= lng <= 132):  # 좌표가 비어 0으로 오는 줄 등
            return None
        return TourPlace(content_id=str(row["contentid"]), name=str(row["title"]), kind=KINDS[str(row["contenttypeid"])],
                         address=" ".join(str(row.get(key) or "").strip() for key in ("addr1", "addr2")).strip(), lat=lat, lng=lng,
                         image_url=image if usable else "", image_license=licence if usable else "",
                         modified_at=datetime.strptime(str(row["modifiedtime"])[:8], "%Y%m%d").date())
    except (KeyError, TypeError, ValueError):
        return None


async def region_places(client: httpx.AsyncClient, settings: Settings, sido: str, sigungu: str) -> tuple[list[TourPlace], int]:
    """시·군·구 하나의 장소와 관광공사가 알려 준 전체 건수. 일부만 받았으면 적재하지 않도록 ProviderError를 올립니다."""
    region = await code_of(client, settings, sido, {})
    area = {"lDongRegnCd": region, "lDongSignguCd": await code_of(client, settings, sigungu, {"lDongRegnCd": region})}
    rows, page = {}, 1
    while True:
        found, total = await get(client, settings, "areaBasedList2",
                                 {"numOfRows": PAGE_SIZE, "pageNo": page, "arrange": "A"} | area)
        rows |= {str(row.get("contentid")): row for row in found}
        if not found or page * PAGE_SIZE >= total:
            break
        page += 1
    if len(rows) != total:
        raise ProviderError(f"{sido} {sigungu}: 전체 {total}건 중 {len(rows)}건만 받았습니다.")
    return [place for place in map(to_place, rows.values()) if place], total
