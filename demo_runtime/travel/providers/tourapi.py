"""한국관광공사 TourAPI(국문 관광정보 KorService2) 공급자(M7 장소 부분). S4 데이터 확보율 측정용.

- 키는 환경변수 TOURAPI_SERVICE_KEY 또는 저장소 루트 .env에서만 읽는다(from_env).
  포털의 "Encoding"(%가 들어 있음)·"Decoding" 키를 둘 다 받는다. 출력·예외·repr에 넣지 않는다.
- 이용시간·주차·쉬는날은 사람이 쓴 글 그대로 돌려준다(해석은 하지 않는다). 비어 있으면 None(확인 불가)이다.
- 실패는 ProviderError다. 0건은 빈 목록이고 실패가 아니다.
- 실내 여부 항목은 소개정보에 없다.
- 2026-12-10 실제 호출로 확인: locationBasedList2, detailIntro2와 INTRO_FIELDS의 필드 이름(타입 12·14·28·38·39).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote, urlencode

from ..engine.schemas import GeoPoint
from .interface import ProviderError
from .kakao import Transport, _urllib_transport

KEY_ENV = "TOURAPI_SERVICE_KEY"
BASE = "https://apis.data.go.kr/B551011/KorService2"
# 관광 타입 ID → detailIntro2의 (이용·영업시간 필드, 주차 필드, 쉬는날 필드)
INTRO_FIELDS: dict[str, tuple[str, str, str]] = {
    "12": ("usetime", "parking", "restdate"),                                # 관광지
    "14": ("usetimeculture", "parkingculture", "restdateculture"),           # 문화시설
    "28": ("usetimeleports", "parkingleports", "restdateleports"),           # 레포츠
    "38": ("opentime", "parkingshopping", "restdateshopping"),               # 쇼핑
    "39": ("opentimefood", "parkingfood", "restdatefood"),                   # 음식점
}
ERRORS = {"20": "auth", "30": "auth", "31": "auth", "32": "auth", "22": "quota"}


def load_key() -> str | None:
    key = os.getenv(KEY_ENV)
    if not key:
        env_file = Path(__file__).resolve().parents[3] / ".env"   # 저장소 루트 .env(키는 한 곳에)
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == KEY_ENV:
                    key = value.strip().strip("\"'")
    return key or None


class TourApi:
    def __init__(self, service_key: str, transport: Transport = _urllib_transport, timeout: float = 10.0):
        if not service_key:
            raise ValueError("TourAPI 서비스 키가 필요합니다")
        self._key = service_key if "%" in service_key else quote(service_key, safe="")
        self._transport, self._timeout = transport, timeout
        self.calls = 0

    @classmethod
    def from_env(cls, **kwargs) -> "TourApi | None":
        key = load_key()
        return cls(key, **kwargs) if key else None

    def __repr__(self) -> str:
        return f"TourApi(calls={self.calls})"

    def nearby(self, center: GeoPoint, radius_m: int = 200, size: int = 20) -> list[dict]:
        """좌표 주변 관광정보 목록(contentid, contenttypeid, title, mapx, mapy …)."""
        return self._items("locationBasedList2", {"mapX": center.lng, "mapY": center.lat, "radius": radius_m,
                                                  "numOfRows": size, "pageNo": 1, "arrange": "E"})

    def intro(self, content_id: str, content_type_id: str) -> dict[str, str | None]:
        """{"hours", "parking", "rest"}: 각각 원문 또는 None."""
        fields = INTRO_FIELDS.get(str(content_type_id))
        if fields is None:
            raise ProviderError("not_supported", f"contentTypeId={content_type_id}")
        items = self._items("detailIntro2", {"contentId": content_id, "contentTypeId": content_type_id})
        item = items[0] if items else {}
        return {key: str(item.get(field) or "").strip() or None for key, field in zip(("hours", "parking", "rest"), fields)}

    def _items(self, operation: str, params: dict) -> list[dict]:
        query = urlencode({"MobileOS": "ETC", "MobileApp": "travel", "_type": "json", **params})
        self.calls += 1
        try:   # 키는 이미 인코딩한 값이라 urlencode에 넣지 않는다
            status, raw = self._transport(f"{BASE}/{operation}?serviceKey={self._key}&{query}", {}, self._timeout)
        except ConnectionError as exc:
            raise ProviderError("timeout" if str(exc) == "timeout" else "network") from None
        if status in (401, 403):
            raise ProviderError("auth", f"HTTP {status}")
        if status == 429:
            raise ProviderError("quota", "HTTP 429")
        if status != 200:
            raise ProviderError("http", f"HTTP {status}")
        return _parse(raw)


def _parse(raw: bytes) -> list[dict]:
    text = raw.decode("utf-8", errors="replace").strip()
    if text.startswith("<"):   # 키 오류 등은 JSON을 요청해도 XML로 온다
        code = text.partition("<returnReasonCode>")[2].partition("<")[0].strip()
        raise ProviderError(ERRORS.get(code, "invalid_response"), "XML 오류 응답")
    try:
        response = json.loads(text)["response"]
        code = response["header"]["resultCode"]
        if code != "0000":
            raise ProviderError(ERRORS.get(code, "invalid_response"), "resultCode 오류")
        items = response["body"]["items"]
        found = items["item"] if items else []   # 0건이면 items가 빈 문자열
        return [found] if isinstance(found, dict) else list(found)
    except (ValueError, KeyError, TypeError):
        raise ProviderError("invalid_response", "응답 형식이 다름") from None
