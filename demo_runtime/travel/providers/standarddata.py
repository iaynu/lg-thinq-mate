"""공공데이터포털 전국 표준데이터(박물관·미술관, 도서관, 주차장) 공급자(M7 장소 부분). S4 확보율 측정용.

- 서비스 키는 공공데이터포털 계정 키를 쓴다(TOURAPI_SERVICE_KEY, 인증 실패면 KMA_SERVICE_KEY). 새 키 이름은 만들지 않는다.
  키는 출력·예외·repr에 넣지 않는다. 데이터셋마다 활용 신청이 없으면 인증 오류(auth)다.
- 전국 목록을 페이지로 모두 받는다. 한 페이지라도 실패하면 데이터셋 전체가 실패다(일부만 쓰지 않는다).
- 시간·휴관은 원문 그대로 돌려준다. 비어 있으면 None이다.
- 2026-12-10: 주소(오퍼레이션)는 실제 호출로 확인(없는 주소와 다른 오류). 활용 신청 전이라 정상 응답은 받지 못했고,
  필드 이름은 데이터셋 페이지의 요청 변수 기준이다. 응답의 대소문자·밑줄 차이는 무시하고 읽는다.
"""
from __future__ import annotations

import json
from urllib.parse import quote, urlencode

from . import kma, tourapi
from .interface import ProviderError
from .kakao import Transport, _urllib_transport

BASE = "https://api.data.go.kr/openapi"
# 이름 → (데이터셋 이름, 데이터셋 번호, 오퍼레이션, 시설 이름 필드)
DATASETS = {
    "museum": ("전국박물관미술관정보표준데이터", "15017323", "tn_pubr_public_museum_artgr_info_api", "fcltynm"),
    "library": ("전국도서관표준데이터", "15013109", "tn_pubr_public_lbrry_api", "lbrrynm"),
    "parking": ("전국주차장정보표준데이터", "15012896", "tn_pubr_prkplce_info_api", "prkplcenm"),
}
PAGE_SIZE, MAX_PAGES = 1000, 100
ERRORS = {"20": "auth", "30": "auth", "31": "auth", "32": "auth", "22": "quota", "12": "not_supported"}


class StandardData:
    def __init__(self, service_keys: list[str], transport: Transport = _urllib_transport, timeout: float = 60.0,
                 known_errors: dict[str, str] | None = None):
        keys = [k for k in service_keys if k]
        if not keys:
            raise ValueError("공공데이터포털 서비스 키가 필요합니다")
        self._keys = [k if "%" in k else quote(k, safe="") for k in dict.fromkeys(keys)]
        self._transport, self._timeout = transport, timeout
        self._rows: dict[str, list[dict]] = {}
        self._errors: dict[str, str] = dict(known_errors or {})   # 재생할 때: 그때 실패한 데이터셋은 실패로 둔다
        self.calls = 0

    @classmethod
    def from_env(cls, **kwargs) -> "StandardData | None":
        keys = [k for k in (tourapi.load_key(), kma.load_key()) if k]
        return cls(keys, **kwargs) if keys else None

    def __repr__(self) -> str:
        return f"StandardData(calls={self.calls})"

    def rows(self, dataset: str) -> list[dict]:
        """{name, lat, lng, address, phone, hours, rest, public} 목록. lat·lng는 없으면 None."""
        if dataset in self._errors:
            raise ProviderError(self._errors[dataset])
        if dataset not in self._rows:
            try:
                self._rows[dataset] = self._load(dataset)
            except ProviderError as exc:
                self._errors[dataset] = exc.kind
                raise
        return self._rows[dataset]

    def _load(self, dataset: str) -> list[dict]:
        _, _, operation, name_field = DATASETS[dataset]
        for i, key in enumerate(self._keys):
            try:
                items, total = self._page(operation, key, 1)
                break
            except ProviderError as exc:
                if exc.kind != "auth" or i == len(self._keys) - 1:
                    raise
        page = 1
        while len(items) < total:
            page += 1
            more, _ = self._page(operation, key, page)
            if not more or page > MAX_PAGES:
                raise ProviderError("invalid_response", "전체 건수보다 적게 받음")
            items += more
        return [_row(item, name_field) for item in items]

    def _page(self, operation: str, key: str, page: int) -> tuple[list[dict], int]:
        query = urlencode({"pageNo": page, "numOfRows": PAGE_SIZE, "type": "json"})
        self.calls += 1
        try:   # 키는 이미 인코딩한 값이라 urlencode에 넣지 않는다
            status, raw = self._transport(f"{BASE}/{operation}?serviceKey={key}&{query}", {}, self._timeout)
        except ConnectionError as exc:
            raise ProviderError("timeout" if str(exc) == "timeout" else "network") from None
        if status in (401, 403):
            raise ProviderError("auth", f"HTTP {status}")
        if status == 429:
            raise ProviderError("quota", "HTTP 429")
        if status != 200:
            raise ProviderError("http", f"HTTP {status}")
        return _parse(raw)


def _parse(raw: bytes) -> tuple[list[dict], int]:
    text = raw.decode("utf-8", errors="replace").strip()
    if text.startswith("<"):
        code = text.partition("<returnReasonCode>")[2].partition("<")[0].strip()
        raise ProviderError(ERRORS.get(code, "invalid_response"), "XML 오류 응답")
    try:
        body = json.loads(text)
        if "OpenAPI_ServiceResponse" in body:
            code = body["OpenAPI_ServiceResponse"]["cmmMsgHeader"]["returnReasonCode"]
            raise ProviderError(ERRORS.get(code, "invalid_response"), "오류 응답")
        code = body["response"]["header"]["resultCode"]
        if code == "03":                      # 데이터 없음 = 0건
            return [], 0
        if code != "00":
            raise ProviderError(ERRORS.get(code, "invalid_response"), "resultCode 오류")
        content = body["response"]["body"]
        items = content["items"]
        items = items.get("item", []) if isinstance(items, dict) else items or []
        return [items] if isinstance(items, dict) else list(items), int(content["totalCount"])
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ProviderError("invalid_response", "응답 형식이 다름") from None


def _row(item: dict, name_field: str) -> dict:
    f = {k.replace("_", "").lower(): str(v if v is not None else "").strip() for k, v in item.items()}

    def number(key: str) -> float | None:
        try:
            return float(f.get(key, "")) or None
        except ValueError:
            return None

    return {"name": f.get(name_field) or None, "lat": number("latitude"), "lng": number("longitude"),
            "address": f.get("rdnmadr") or f.get("lnmadr") or None,
            "phone": f.get("operphonenumber") or f.get("phonenumber") or None,
            "hours": _hours(f.get("weekdayoperopenhhmm"), f.get("weekdayopercolsehhmm")),
            "rest": f.get("rstdeinfo") or f.get("closeday") or None,
            "public": "공영" in f.get("prkplcese", "")}


def _hours(start: str | None, end: str | None) -> str | None:
    if start == end == "00:00":
        return "시각 미기재(0시로 채워짐)"        # 확보로 세지 않는다
    if start and end:
        return f"{start}~{end}"
    return start or end or None
