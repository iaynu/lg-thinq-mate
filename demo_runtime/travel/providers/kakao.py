"""카카오모빌리티 길찾기 공급자(M7 경로 부분). 실제 도로 좌표선과 도로별 교통 속도를 준다.

- 키는 환경변수 KAKAO_REST_API_KEY 또는 저장소 루트 .env에서만 읽는다. 출력·예외·repr에 넣지 않는다.
- 실패는 ProviderError다. 길을 못 찾은 칸은 0분이 아니라 오류 칸이다.
- depart_at이 있으면 미래 출발 길찾기(그 시각의 예상 교통)를 쓴다.
- 경로 행렬은 칸마다 길찾기를 한 번씩 부른다(N×(N-1)회). 실시간 사용에는 느리고 비싸서 녹화(record_roads)에 쓴다.
  행렬 API 사용 여부는 B와 정할 일(X15).
- 장소 검색·날씨·사전 적재는 KakaoRoutes가 하지 않는다(장소는 B, 날씨는 기상청 키 확보 뒤).
- KakaoLocal은 검증 콘솔용 장소 검색이다(키워드·업종). 실제 M7 장소 계층은 B 몫이고, 여기서는 이름·업종·좌표만
  받는다. 영업시간·주차·실내 여부는 카카오 로컬 응답에 없으므로 "확인 불가"로 두거나 업종으로 추정했다고 표시한다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..engine import road
from ..engine.road import RoadPath
from ..engine.schemas import Fact, GeoPoint, PlaceInfo
from .interface import ProviderError, RouteCell, RouteMatrix

KEY_ENV = "KAKAO_REST_API_KEY"
DIRECTIONS = "https://apis-navi.kakaomobility.com/v1/directions"
FUTURE_DIRECTIONS = "https://apis-navi.kakaomobility.com/v1/future/directions"
WAYPOINTS = "https://apis-navi.kakaomobility.com/v1/waypoints/directions"   # 현재 교통만(출발 시각 지정이 무시됨, 12/10 확인)
MAX_WAYPOINTS = 30          # 다중 경유지 한 번에 경유지 30개 → 점 32개, 구간 31개
KEYWORD = "https://dapi.kakao.com/v2/local/search/keyword.json"
CATEGORY_SEARCH = "https://dapi.kakao.com/v2/local/search/category.json"
NO_ROAD_CODES = {101, 102, 103, 104, 105, 106, 107}   # 출발·도착 주변 도로 없음, 너무 가까움 등: 그 칸만 실패

Transport = Callable[..., tuple[int, bytes]]   # (url, headers, timeout, data=None) → (status, body). data가 있으면 POST


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _urllib_transport(url: str, headers: dict, timeout: float, data: bytes | None = None) -> tuple[int, bytes]:
    try:
        req = Request(url, headers=headers, data=data, method="POST" if data is not None else "GET")
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, b""
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ConnectionError("timeout" if isinstance(reason, TimeoutError) else "network") from None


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


class _KakaoApi:
    """REST 키·호출·오류 변환 공통부. 키는 Authorization 헤더에만 넣는다."""

    def __init__(self, rest_key: str, transport: Transport = _urllib_transport, timeout: float = 10.0):
        if not rest_key:
            raise ValueError(f"{KEY_ENV}가 필요합니다")
        self._key, self._transport, self._timeout = rest_key, transport, timeout
        self.calls = 0

    @classmethod
    def from_env(cls, **kwargs):
        key = load_key()
        return cls(key, **kwargs) if key else None

    def __repr__(self) -> str:   # 키가 로그에 찍히지 않게 한다
        return f"{type(self).__name__}(calls={self.calls})"

    def _get(self, url: str, params: dict) -> dict:
        return self._call(f"{url}?{urlencode(params)}", None)

    def _post(self, url: str, body: dict) -> dict:
        return self._call(url, json.dumps(body).encode("utf-8"))

    def _call(self, url: str, data: bytes | None) -> dict:
        self.calls += 1
        headers = {"Authorization": f"KakaoAK {self._key}"}
        try:
            if data is None:
                status, raw = self._transport(url, headers, self._timeout)
            else:
                status, raw = self._transport(url, {**headers, "Content-Type": "application/json"}, self._timeout, data)
        except ConnectionError as exc:
            raise ProviderError("timeout" if str(exc) == "timeout" else "network") from None
        if status in (401, 403):
            raise ProviderError("auth", f"HTTP {status}")
        if status == 429:
            raise ProviderError("quota", "HTTP 429")
        if status != 200:
            raise ProviderError("http", f"HTTP {status}")
        try:
            return json.loads(raw)
        except ValueError:
            raise ProviderError("invalid_response", "JSON 아님") from None


class KakaoRoutes(_KakaoApi):

    # ---- 한 구간 ------------------------------------------------------------------
    def directions(self, a: GeoPoint, b: GeoPoint, depart_at: datetime | None = None) -> tuple[RoadPath, int, int]:
        """a → b 도로 좌표선, 소요 초, 거리 m. 도로별 교통 속도를 좌표선 구간 속도로 넣고,
        좌표선을 다 지나는 시간이 길찾기 소요 시간과 같아지도록 맞춘다(교차로 대기 등이 속도에 녹아든다)."""
        params = {"origin": f"{a.lng},{a.lat}", "destination": f"{b.lng},{b.lat}", "priority": "RECOMMEND"}
        url = DIRECTIONS
        if depart_at is not None:
            url, params["departure_time"] = FUTURE_DIRECTIONS, depart_at.strftime("%Y%m%d%H%M")
        body = self._get(url, params)
        routes = body.get("routes") or []
        if not routes:
            raise ProviderError("invalid_response", "routes 없음")
        route = routes[0]
        code = route.get("result_code")
        if code != 0:
            raise ProviderError("not_supported" if code in NO_ROAD_CODES else "invalid_response", f"result_code={code}")
        summary = route.get("summary") or {}
        seconds, meters = summary.get("duration"), summary.get("distance")
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ProviderError("invalid_response", "duration 없음")
        path = to_road_path(route, seconds)
        return path, int(seconds), int(meters or road.length_m(path))

    # ---- 여러 점을 잇는 경로 ----------------------------------------------------------
    waypoints_ok: bool | None = None     # 다중 경유지 API를 쓸 수 있는지(첫 호출 뒤 정해짐)

    def route_via(self, points: list[GeoPoint], depart_at: datetime | None = None) -> list[tuple[RoadPath, int, int]]:
        """점을 차례로 잇는 구간마다 (좌표선, 초, m).

        출발 시각이 없으면(현재 교통) 다중 경유지 길찾기로 점 32개씩 한 번에 받는다. 출발 시각이 있으면 그 API가
        시각을 무시하므로 구간마다 미래 출발 길찾기를 불러 이어 붙인다(직접 구현). 다중 경유지 API가 권한·응답
        문제로 안 되면 기억해 두고 같은 방식으로 이어 붙인다. 어느 구간이든 길이 없으면 ProviderError다."""
        if len(points) < 2:
            raise ProviderError("invalid_response", "점이 2개 이상 필요합니다")
        if depart_at is None and len(points) > 2 and self.waypoints_ok is not False:
            try:
                return self._waypoints(points)
            except ProviderError as exc:
                if exc.kind in ("quota", "timeout", "network"):
                    raise
                if exc.kind in ("auth", "http"):
                    self.waypoints_ok = False   # 권한 없음 등: 이후로는 부르지 않는다
        return [self.directions(a, b, depart_at) for a, b in zip(points, points[1:])]

    def _waypoints(self, points: list[GeoPoint]) -> list[tuple[RoadPath, int, int]]:
        out = []
        step = MAX_WAYPOINTS + 1
        for i in range(0, len(points) - 1, step):
            chunk = points[i:i + step + 1]
            body = {"origin": {"x": chunk[0].lng, "y": chunk[0].lat}, "destination": {"x": chunk[-1].lng, "y": chunk[-1].lat},
                    "waypoints": [{"x": p.lng, "y": p.lat} for p in chunk[1:-1]], "priority": "RECOMMEND"}
            routes = self._post(WAYPOINTS, body).get("routes") or []
            if not routes:
                raise ProviderError("invalid_response", "routes 없음")
            route = routes[0]
            code = route.get("result_code")
            if code != 0:   # 어느 구간이 문제인지 알 수 없다 → 호출한 쪽이 구간별로 다시 부른다
                raise ProviderError("not_supported" if code in NO_ROAD_CODES else "invalid_response", f"result_code={code}")
            sections = route.get("sections") or []
            if len(sections) != len(chunk) - 1:
                raise ProviderError("invalid_response", "구간 수가 점 수와 다름")
            for sec in sections:
                seconds = sec.get("duration")
                if not isinstance(seconds, (int, float)) or seconds <= 0:
                    raise ProviderError("invalid_response", "구간 duration 없음")
                path = to_road_path({"sections": [sec]}, seconds)
                out.append((path, int(seconds), int(sec.get("distance") or road.length_m(path))))
        self.waypoints_ok = True
        return out

    # ---- 인터페이스 -----------------------------------------------------------------
    def route_path(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RoadPath:
        if len(points) < 2:
            raise ProviderError("invalid_response", "점이 2개 이상 필요합니다")
        out = None
        for p, q in zip(points, points[1:]):
            piece, _, _ = self.directions(p, q, depart_at)
            out = piece if out is None else road.join(out, piece)
        return out

    def route_matrix(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RouteMatrix:
        cells = []
        for i, a in enumerate(points):
            row = []
            for j, b in enumerate(points):
                if i == j or a == b:
                    row.append(RouteCell(seconds=0, meters=0))
                    continue
                try:
                    _, s, m = self.directions(a, b, depart_at)
                    row.append(RouteCell(seconds=s, meters=m))
                except ProviderError as exc:
                    if exc.kind in ("auth", "quota"):
                        raise                      # 키·한도 문제는 칸 하나가 아니라 전체 실패
                    row.append(RouteCell(error=exc.kind))
            cells.append(row)
        return RouteMatrix(points=points, cells=cells, depart_at=depart_at, source="api", fetched_at=datetime.now().astimezone())


def to_road_path(route: dict, seconds: float) -> RoadPath:
    """길찾기 응답 한 개를 RoadPath로. 도로마다 vertexes [x1, y1, x2, y2, …]와 traffic_speed(km/h)가 있다."""
    points: list[GeoPoint] = []
    speeds: list[float] = []
    for section in route.get("sections") or []:
        for rd in section.get("roads") or []:
            v = rd.get("vertexes") or []
            pts = [GeoPoint(lat=round(v[k + 1], 6), lng=round(v[k], 6)) for k in range(0, len(v) - 1, 2)]
            if not pts:
                continue
            speed = rd.get("traffic_speed") or 0
            if speed <= 0 and rd.get("duration"):
                speed = rd.get("distance", 0) / rd["duration"] * 3.6
            speed = speed if speed > 0 else 30.0
            if points and pts[0] == points[-1]:
                pts = pts[1:]                     # 앞 도로의 끝점과 같은 점은 한 번만
            # 점이 하나 늘 때마다 구간이 하나 는다(맨 처음 도로만 점 수 - 1). 도로 사이 이음 구간은 뒤 도로 속도
            speeds += [speed] * (len(pts) if points else len(pts) - 1)
            points += pts
    if len(points) < 2:
        raise ProviderError("invalid_response", "도로 좌표 없음")
    path = RoadPath(points=points, speeds_kmh=speeds, source="provider")
    raw = road.travel_seconds(path)
    if raw > 0:   # 도로별 속도의 비율은 살리고, 전체 시간은 길찾기 소요 시간에 맞춘다
        k = raw / seconds
        path = path.model_copy(update={"speeds_kmh": [round(s * k, 2) for s in speeds]})
    return path


# ---- 장소 검색 (검증 콘솔용) ------------------------------------------------------------
# 카카오 업종 → 엔진 업종(체류 기본값·실내 추정). 가게 이름이 아니라 카카오 업종 경로의 단어로만 정한다.
# 실내 여부는 업종으로 추정한 값이라 출처를 injected로 두고 태그 indoor_guess를 붙인다.
CATEGORY_RULES: tuple[tuple[tuple[str, ...], str, bool | None], ...] = (
    (("제과", "베이커리"), "빵집", True),
    (("카페",), "카페", True),
    (("박물관", "미술관", "전시", "기념관", "과학관", "갤러리"), "전시", True),
    (("수목원", "식물원", "정원", "공원"), "공원", False),
    (("산책", "둘레길", "계곡", "호수", "강변", "관광,명소", "유원지", "테마거리"), "산책", False),
    (("음식점",), "식당", True),
    (("대형마트", "편의점", "슈퍼마켓"), "마트", True),
)
GROUP_RULES = {"CE7": ("카페", True), "FD6": ("식당", True), "MT1": ("마트", True), "CS2": ("마트", True),
               "CT1": ("전시", True), "AT4": ("산책", False)}


def category_of(category_name: str | None, group_code: str | None = None) -> tuple[str | None, bool | None]:
    """카카오 업종 경로(예: "음식점 > 카페 > 커피전문점")에서 엔진 업종과 실내 추정값을 고른다. 못 고르면 (None, None)."""
    text = category_name or ""
    for words, category, indoor in CATEGORY_RULES:
        if any(w in text for w in words):
            return category, indoor
    return GROUP_RULES.get(group_code or "", (None, None))


def to_place(doc: dict, fetched_at: datetime) -> PlaceInfo:
    """카카오 로컬 문서 하나 → PlaceInfo. 이름·업종·좌표만 실제 값이고 영업시간·주차는 확인 불가로 둔다."""
    category, indoor = category_of(doc.get("category_name"), doc.get("category_group_code"))
    tags = ["kakao_local"] + (["indoor_guess"] if indoor is not None else [])
    return PlaceInfo(
        place_id=f"kk-{doc['id']}", name=doc.get("place_name"), category=category,
        location=GeoPoint(lat=round(float(doc["y"]), 6), lng=round(float(doc["x"]), 6)),
        indoor=Fact(value=indoor, source="injected", fetched_at=fetched_at) if indoor is not None else Fact(),
        tags=tags, source_kind="search")


class KakaoLocal(_KakaoApi):
    """카카오 로컬 키워드·업종 검색. 결과는 (PlaceInfo, 원문 요약) 목록이다."""

    def keyword(self, query: str, center: GeoPoint | None = None, radius_m: int = 20_000, size: int = 10) -> list[tuple[PlaceInfo, dict]]:
        params = {"query": query, "size": min(max(size, 1), 15)}
        if center is not None:
            params.update(x=center.lng, y=center.lat, radius=min(radius_m, 20_000), sort="accuracy")
        return self._docs(self._get(KEYWORD, params))

    def category(self, group_code: str, center: GeoPoint, radius_m: int = 10_000, size: int = 5,
                 page: int = 1) -> list[tuple[PlaceInfo, dict]]:
        params = {"category_group_code": group_code, "x": center.lng, "y": center.lat,
                  "radius": min(radius_m, 20_000), "sort": "accuracy", "size": min(max(size, 1), 15)}
        if page > 1:
            params["page"] = min(page, 45)
        return self._docs(self._get(CATEGORY_SEARCH, params))

    @staticmethod
    def _docs(body: dict) -> list[tuple[PlaceInfo, dict]]:
        now = datetime.now().astimezone()
        out = []
        for doc in body.get("documents") or []:
            try:
                place = to_place(doc, now)
            except (KeyError, TypeError, ValueError):
                continue
            out.append((place, {"address": doc.get("road_address_name") or doc.get("address_name"),
                                "kakao_category": doc.get("category_name"), "url": doc.get("place_url"),
                                "phone": doc.get("phone") or None}))
        return out


def pair_tour(n: int) -> list[int]:
    """0..n-1의 모든 순서쌍 (i, j), i≠j를 정확히 한 번씩 지나는 닫힌 순서(오일러 회로). 길이 n(n-1)+1.

    다중 경유지 길찾기 한 번에 이 순서를 넣으면 구간표 n×n을 호출 ceil(n(n-1)/31)번으로 채울 수 있다."""
    if n < 2:
        return list(range(n))
    nxt = {i: [j for j in range(n) if j != i] for i in range(n)}
    stack, tour = [0], []
    while stack:
        v = stack[-1]
        if nxt[v]:
            stack.append(nxt[v].pop())
        else:
            tour.append(stack.pop())
    return tour[::-1]
