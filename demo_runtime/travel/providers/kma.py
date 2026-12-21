"""기상청 단기예보(공공데이터포털 VilageFcstInfoService_2.0/getVilageFcst) 날씨 공급자(M7 날씨 부분).

- 키는 환경변수 KMA_SERVICE_KEY 또는 저장소 루트 .env에서만 읽고 출력·예외·repr에 넣지 않는다.
  포털은 "Encoding"(%가 들어 있음)과 "Decoding" 두 형태의 키를 준다. 둘 다 받는다.
- 위경도는 기상청 격자(nx, ny)로 바꿔 조회한다(기상청 람베르트 정각원추 격자, 5km).
- 강수확률(POP)을 1시간 단위 WeatherSlot으로 돌려준다. 예보 범위(발표 뒤 약 3일) 밖이거나 값이 없으면
  precip_prob=None(확인 불가)이다. 0%로 두지 않는다.
- 발표 시각: 02·05·08·11·14·17·20·23시, 각 10분 뒤부터 받을 수 있다. 같은 격자·발표분은 다시 부르지 않는다.
- 판단 기준 시각은 호출한 쪽이 정한다(R-10). 가상 날짜가 예보 범위 밖이면 확인 불가가 된다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from math import cos, log, pi, pow, sin, tan
from pathlib import Path
from urllib.parse import quote, urlencode

from ..engine.schemas import GeoPoint, WeatherSlot
from .interface import ProviderError
from .kakao import Transport, _urllib_transport

KEY_ENV = "KMA_SERVICE_KEY"
URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
KST = timezone(timedelta(hours=9))
BASE_HOURS = (2, 5, 8, 11, 14, 17, 20, 23)
ERRORS = {"30": "auth", "31": "auth", "32": "auth", "20": "auth", "22": "quota", "03": "not_supported",
          "10": "invalid_response", "11": "invalid_response", "12": "not_supported", "04": "http", "05": "timeout"}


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


def to_grid(lat: float, lng: float) -> tuple[int, int]:
    """위경도 → 기상청 동네예보 격자. 기상청 공개 변환식(격자 5km, 표준위도 30·60, 기준점 126E 38N → (43, 136))."""
    re, grid, slat1, slat2, olon, olat, xo, yo = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    d = pi / 180.0
    r = re / grid
    s1, s2, lo, la = slat1 * d, slat2 * d, olon * d, olat * d
    sn = log(cos(s1) / cos(s2)) / log(tan(pi * 0.25 + s2 * 0.5) / tan(pi * 0.25 + s1 * 0.5))
    sf = pow(tan(pi * 0.25 + s1 * 0.5), sn) * cos(s1) / sn
    ro = r * sf / pow(tan(pi * 0.25 + la * 0.5), sn)
    ra = r * sf / pow(tan(pi * 0.25 + lat * d * 0.5), sn)
    theta = lng * d - lo
    theta = theta - 2 * pi if theta > pi else theta + 2 * pi if theta < -pi else theta
    theta *= sn
    return int(ra * sin(theta) + xo + 0.5), int(ro - ra * cos(theta) + yo + 0.5)


def base_time(now: datetime) -> datetime:
    """now(실제 시각)에 받을 수 있는 가장 최근 발표 시각."""
    now = now.astimezone(KST) - timedelta(minutes=10)
    for h in reversed(BASE_HOURS):
        if now.hour >= h:
            return now.replace(hour=h, minute=0, second=0, microsecond=0)
    return (now - timedelta(days=1)).replace(hour=23, minute=0, second=0, microsecond=0)


class KmaForecast:
    def __init__(self, service_key: str, transport: Transport = _urllib_transport, timeout: float = 10.0,
                 now=lambda: datetime.now(KST)):
        if not service_key:
            raise ValueError(f"{KEY_ENV}가 필요합니다")
        self._key = service_key if "%" in service_key else quote(service_key, safe="")
        self._transport, self._timeout, self._now = transport, timeout, now
        self._cache: dict[tuple, tuple[datetime, dict[datetime, int]]] = {}
        self.calls = 0

    @classmethod
    def from_env(cls, **kwargs) -> "KmaForecast | None":
        key = load_key()
        return cls(key, **kwargs) if key else None

    def __repr__(self) -> str:
        return f"KmaForecast(calls={self.calls})"

    def forecast(self, point: GeoPoint, base: datetime | None = None) -> tuple[datetime, datetime, dict[datetime, int]]:
        """(발표 시각, 조회 시각, {예보 시각: 강수확률}). 같은 격자·발표분은 캐시. base가 없으면 최신 발표분."""
        fetched = self._now()
        base = base or base_time(fetched)
        nx, ny = to_grid(point.lat, point.lng)
        hit = self._cache.get((nx, ny, base))
        if hit:
            return base, hit[0], hit[1]
        params = {"pageNo": 1, "numOfRows": 1000, "dataType": "JSON", "base_date": base.strftime("%Y%m%d"),
                  "base_time": base.strftime("%H%M"), "nx": nx, "ny": ny}
        self.calls += 1
        try:   # 키는 이미 인코딩한 값이라 urlencode에 넣지 않는다
            status, raw = self._transport(f"{URL}?serviceKey={self._key}&{urlencode(params)}", {}, self._timeout)
        except ConnectionError as exc:
            raise ProviderError("timeout" if str(exc) == "timeout" else "network") from None
        if status in (401, 403):
            raise ProviderError("auth", f"HTTP {status}")
        if status == 429:
            raise ProviderError("quota", "HTTP 429")
        if status != 200:
            raise ProviderError("http", f"HTTP {status}")
        pops = _parse(raw)
        self._cache[(nx, ny, base)] = (fetched, pops)
        return base, fetched, pops

    def slots(self, point: GeoPoint, day_start: datetime, day_end: datetime) -> list[WeatherSlot]:
        """[day_start, day_end) 1시간 칸. 예보가 없는 칸은 precip_prob=None."""
        base, fetched, pops = self.forecast(point)
        first = day_start.astimezone(KST).replace(minute=0, second=0, microsecond=0)
        if pops and first < min(pops):   # 최신 발표분은 발표 다음 시각부터라 지금 시각 칸이 빈다 → 직전 발표분으로 채움
            try:
                _, _, older = self.forecast(point, base - timedelta(hours=3))
                pops = {**{t: v for t, v in older.items() if t < min(pops)}, **pops}
            except ProviderError:
                pass
        out, t = [], day_start.replace(minute=0, second=0, microsecond=0)
        while t < day_end:
            out.append(WeatherSlot(area=point, start=t, end=t + timedelta(hours=1), precip_prob=pops.get(t.astimezone(KST)),
                                   source="api", fetched_at=fetched))
            t += timedelta(hours=1)
        return out

    def weather(self, area: GeoPoint, t: datetime) -> WeatherSlot:   # Providers 인터페이스
        start = t.astimezone(KST).replace(minute=0, second=0, microsecond=0)
        return self.slots(area, start, start + timedelta(hours=1))[0]


def _parse(raw: bytes) -> dict[datetime, int]:
    text = raw.decode("utf-8", errors="replace").strip()
    if text.startswith("<"):   # 키 오류 등은 JSON을 요청해도 XML로 온다
        code = _between(text, "<returnReasonCode>", "</returnReasonCode>") or _between(text, "<resultCode>", "</resultCode>")
        raise ProviderError(ERRORS.get(code or "", "invalid_response"), f"code={code}")
    try:
        body = json.loads(text)
    except ValueError:
        raise ProviderError("invalid_response", "JSON 아님") from None
    header = (body.get("response") or {}).get("header") or {}
    code = header.get("resultCode")
    if code != "00":
        raise ProviderError(ERRORS.get(code, "invalid_response"), f"code={code}")
    items = (((body["response"].get("body") or {}).get("items") or {}).get("item")) or []
    pops = {}
    for it in items:
        if it.get("category") != "POP":
            continue
        try:
            t = datetime.strptime(f"{it['fcstDate']}{it['fcstTime']}", "%Y%m%d%H%M").replace(tzinfo=KST)
            pops[t] = int(it["fcstValue"])
        except (KeyError, ValueError):
            continue
    if not pops:
        raise ProviderError("not_supported", "강수확률 없음")
    return pops


def _between(text: str, a: str, b: str) -> str | None:
    i = text.find(a)
    j = text.find(b, i + len(a)) if i >= 0 else -1
    return text[i + len(a):j].strip() if i >= 0 and j >= 0 else None
