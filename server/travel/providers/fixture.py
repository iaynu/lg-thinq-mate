"""고정 데이터(fixture) 공급자. 이 저장소의 travel/fixtures/yangpyeong.json은 팀이 만든 가상 데이터다.
환경변수 TRAVEL_FIXTURE로 같은 폴더의 다른 지역 파일을 고른다(파일에 필요한 칸은 REQUIRED_KEYS).
 키 없이 M4·M5를 단독 테스트할 때 쓴다(실제 응답 녹화로 교체 예정).

구간 추정 대체(places216 실사용 1단계): 지역 파일에 없는 구간(예: 지역 사이)은 녹화되지 않은 구간으로 보고 거절한다.
TRAVEL_LEGS_FALLBACK=estimate 또는 지역 파일 최상위 "legs_fallback": "estimate"이면 없는 구간만 지역 파일을 만든 추정식
(직선거리 × 1.3, 도로 거리 앞 30km는 40km/h·그 뒤는 80km/h, scripts/build_places64.py estimate_leg)과 같은 식으로 채운다.
파일에 있는 구간은 그대로 쓴다. 속도 나눔은 주인 결정(2026-12-21): 모든 거리에 40km/h를 쓰면 울산 → 양양이 9시간으로 나와
청중에게 이상하다. 30km 이하 구간은 예전 식과 글자 그대로 같다(demo16 계열은 이 식이 아니라 기록값이라 바뀌지 않는다).
TRAVEL_LEGS_FALLBACK=off는 파일 표시가 있어도 끈다. 시연 프로필 spec은 이 스위치를 끈다(app/scenario.py).

검색 전용 보조 카탈로그(216곳 전체 시연 ①): 지역 파일 최상위 "search_catalog": "places216.json"이면 그 파일의 장소를
장소 검색과 검색으로 고른 곳 담기(include_place_ids)에서만 쓴다. 추천 후보 풀(search_places)·찜·목적지는 본 파일 그대로다.
- 본 파일과 이름이 같은 곳은 본 파일의 것만 쓴다(대본 장소와 기록된 구간을 쓰게). 이름은 달라도 같은 곳은 본 파일의
  "search_catalog_same"(보조 id → 본 파일 id)에 적어 같은 규칙으로 뺀다(예: P409 경주 대릉원 일원 = spec 대릉원).
- 목적지·점 목록은 본 파일 그대로다(보조 카탈로그의 지역 이름을 더하지 않는다: 음성 목적지 답의 부분 일치가 넓어진다,
  Fable 검토 #157). 그래서 spec에서 검색 카드 [담기]가 지역을 목적지로 정하지 못하면 고른 곳만 담는다.
- 보조 장소가 낀 구간만 추정식으로 채운다(본 파일끼리의 구간은 legs_fallback 스위치를 그대로 따른다).

장애 주입: fail={"search": "timeout", "route": "quota", "weather": "network"} 처럼 종류를 지정하면
해당 호출이 ProviderError를 올린다.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from math import ceil
from datetime import date, datetime
from pathlib import Path

from math import asin, cos, pi, radians, sin, sqrt

from ..engine import road
from ..engine.conditions import haversine_m
from ..engine.road import Congestion, RoadPath
from ..engine.schemas import GeoPoint, PlaceInfo, WeatherSlot
from .interface import Area, PlaceHit, PreloadedPlace, ProviderError, RouteCell, RouteMatrix
from travel import demo_env  # 통합 시연의 요청별 덧씌우기(travel/demo_env.py)

ON_ROAD_M = 15   # GPS 점을 도로 좌표선에 맞출 때 허용하는 거리

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURE_ENV = "TRAVEL_FIXTURE"
DEFAULT_FIXTURE = "yangpyeong.json"
# day: 영업시간·예보가 적힌 날, home: points의 키, destinations: 이름 → points의 키, saved: 찜한 place_id
REQUIRED_KEYS = ("recorded_at", "day", "home", "destinations", "saved", "points", "places", "legs", "weather",
                 "preloaded")


LEGS_FALLBACK_ENV = "TRAVEL_LEGS_FALLBACK"
LEGS_ESTIMATE = "estimate"
ROAD_FACTOR = 1.3        # 직선거리 → 도로 거리(지역 파일을 만든 추정식과 같다)
AVG_SPEED_KMH = 40.0     # 평균 주행 속도: 도로 거리 앞 NEAR_M까지(같은 식)
NEAR_M = 30_000          # 이 도로 거리까지는 AVG_SPEED_KMH, 넘는 부분은 FAR_SPEED_KMH(고속도로·국도 장거리)
FAR_SPEED_KMH = 80.0


class FixtureError(ValueError):
    """지역 파일을 쓸 수 없다. 메시지에 파일 이름과 잘못된 곳이 있다."""


def fixture_name() -> str:
    return demo_env.get(FIXTURE_ENV).strip() or DEFAULT_FIXTURE


def load_fixture(name: str) -> dict:
    """FIXTURE_DIR 안의 파일 하나를 읽고 필요한 칸과 서로 가리키는 키를 확인한다. 경로는 받지 않는다."""
    if any(x in name for x in "/\\:") or name.startswith(".") or not name.endswith(".json"):
        raise FixtureError("{}에는 travel/fixtures 안의 .json 파일 이름만 쓸 수 있습니다: {}".format(FIXTURE_ENV, name))
    path = FIXTURE_DIR / name
    if not path.is_file():
        found = ", ".join(sorted(p.name for p in FIXTURE_DIR.glob("*.json")))
        raise FixtureError("지역 파일이 없습니다: {} (있는 파일: {})".format(name, found or "없음"))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise FixtureError("지역 파일 {}을 읽을 수 없습니다(UTF-8 JSON이어야 합니다): {}".format(name, exc)) from exc
    missing = [k for k in REQUIRED_KEYS if not isinstance(data, dict) or k not in data]
    if missing:
        raise FixtureError("지역 파일 {}에 빠진 칸: {}".format(name, ", ".join(missing)))
    try:
        date.fromisoformat(data["day"])
        points, places = data["points"], {p["place_id"] for p in data["places"]}
        unknown = ["points." + str(k) for k in [data["home"], *data["destinations"].values()] if k not in points]
        unknown += ["places의 " + str(i) for i in data["saved"] if i not in places]
        unknown += ["legs.{}의 s·m".format(k) for k, v in data["legs"].items() if not {"s", "m"} <= set(v)]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise FixtureError("지역 파일 {}의 값이 잘못됐습니다: {!r}".format(name, exc)) from exc
    if unknown:
        raise FixtureError("지역 파일 {}에 빠진 칸: {}".format(name, ", ".join(unknown)))
    return data


def legs_fallback(data: dict, name: str = "") -> bool:
    """없는 구간을 추정으로 채우는가. 환경 변수(estimate|off)가 있으면 그것을, 없으면 지역 파일의 legs_fallback 표시를 본다."""
    value = demo_env.get(LEGS_FALLBACK_ENV).strip().lower()
    if value:
        if value not in (LEGS_ESTIMATE, "off"):
            raise FixtureError("{}에는 estimate 또는 off만 쓸 수 있습니다: {}".format(LEGS_FALLBACK_ENV, value))
        return value == LEGS_ESTIMATE
    flag = data.get("legs_fallback")
    if flag not in (None, LEGS_ESTIMATE):
        raise FixtureError("지역 파일 {}의 legs_fallback에는 estimate만 쓸 수 있습니다: {!r}".format(name, flag))
    return flag == LEGS_ESTIMATE


def search_catalog(data: dict, name: str = "") -> str | None:
    """검색 전용 보조 카탈로그 파일 이름(지역 파일의 search_catalog). 없으면 None."""
    catalog = data.get("search_catalog")
    if catalog is None:
        return None
    if not isinstance(catalog, str) or catalog == name:
        raise FixtureError("지역 파일 {}의 search_catalog에는 다른 지역 파일 이름을 씁니다: {!r}".format(name, catalog))
    return catalog


def catalog_extra(name: str, main_places: list[PlaceInfo]) -> tuple[dict[str, PlaceInfo], date | None]:
    """보조 카탈로그에서 본 파일에 없는 장소(place_id·이름 모두 겹치지 않는 것)와 그 파일의 날(영업시간이 적힌 날)."""
    return _catalog(name, main_places)


def catalog_same(data: dict, name: str = "") -> frozenset:
    """보조 카탈로그에서 본 파일의 곳과 같은 곳이라 뺄 보조 id(지역 파일의 search_catalog_same: 보조 id → 본 파일 id)."""
    same = data.get("search_catalog_same") or {}
    places = {p["place_id"] for p in data["places"]}
    if not isinstance(same, dict) or any(not isinstance(k, str) or v not in places for k, v in same.items()):
        raise FixtureError("지역 파일 {}의 search_catalog_same은 보조 id → 이 파일 place_id 표여야 합니다: {!r}".format(name, same))
    return frozenset(same)


def skips_catalog_place(place: PlaceInfo, ids: set, names: set, same: frozenset) -> bool:
    """보조 장소를 뺄까: 본 파일과 place_id나 이름이 같거나, 같은 곳으로 적어 둔 것(검색·담기가 같은 규칙을 쓴다)."""
    return place.place_id in ids or place.name in names or place.place_id in same


def _catalog(name: str, main_places: list[PlaceInfo], same: frozenset = frozenset()
             ) -> tuple[dict[str, PlaceInfo], date | None]:
    data = load_fixture(name)
    if data.get("search_catalog"):
        raise FixtureError("보조 카탈로그 {}에는 search_catalog를 둘 수 없습니다".format(name))
    ids = {p.place_id for p in main_places}
    names = {p.name for p in main_places if p.name}
    try:
        extra = {p.place_id: p for p in (PlaceInfo(**raw) for raw in data["places"])
                 if not skips_catalog_place(p, ids, names, same)}
    except (TypeError, ValueError) as exc:
        raise FixtureError("보조 카탈로그 {}의 값이 잘못됐습니다: {}".format(name, exc)) from exc
    return extra, date.fromisoformat(data["day"])


def estimate_leg(a: GeoPoint, b: GeoPoint) -> dict:
    """지역 파일을 만든 추정식과 같다(scripts/build_places64.py estimate_leg): 직선거리 × 1.3, 도로 거리 앞 30km는
    40km/h, 넘는 부분은 80km/h. 방향과 상관없이 같은 값이다(a→b == b→a)."""
    lat1, lng1, lat2, lng2 = map(radians, (a.lat, a.lng, b.lat, b.lng))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    m = round(2 * 6_371_000 * asin(sqrt(h)) * ROAD_FACTOR)
    return {"s": leg_seconds(m), "m": m}


def leg_seconds(meters: float) -> int:
    """도로 거리(m) → 추정 주행 초. 앞 NEAR_M은 AVG_SPEED_KMH, 넘는 부분은 FAR_SPEED_KMH."""
    near = min(meters, NEAR_M)
    return round(near / (AVG_SPEED_KMH / 3.6) + (meters - near) / (FAR_SPEED_KMH / 3.6))


class Legs(Mapping):
    """구간표. 파일에 있는 구간은 그대로, 없는 구간은 estimate가 켜져 있을 때만 처음 찾을 때 추정해 담아 둔다.
    구간을 읽는 곳은 모두 이 표 하나를 본다(경로표·도로 좌표선·GPS 위치 찾기)."""

    def __init__(self, recorded: dict, locate=None, only=None):
        self._recorded = recorded
        self._locate = locate            # 키 → GeoPoint | None. None이면 추정하지 않는다
        self._only = only                # (a, b) → bool. 있으면 참인 구간만 추정한다(보조 장소가 낀 구간)
        self._estimated: dict[str, dict] = {}

    def _estimate(self, key: str) -> dict | None:
        if self._locate is None or not isinstance(key, str) or key.count(">") != 1:
            return None
        a, b = key.split(">")
        if self._only is not None and not self._only(a, b):
            return None
        pa, pb = (self._locate(a), self._locate(b)) if a != b else (None, None)
        if pa is None or pb is None:
            return None
        return self._estimated.setdefault(key, estimate_leg(pa, pb))

    def __getitem__(self, key: str) -> dict:
        leg = self._recorded.get(key) or self._estimated.get(key) or self._estimate(key)
        if leg is None:
            raise KeyError(key)
        return leg

    def __iter__(self):
        # 여러 스레드가 함께 읽는다: 도는 동안 추정 구간이 늘어도 되게 복사본을 돈다
        return iter([*self._recorded, *list(self._estimated)])

    def __len__(self) -> int:
        return len(self._recorded) + len(self._estimated)

    def estimated(self, key: str) -> bool:
        """파일에 없어 추정으로 채운 구간인가."""
        return key not in self._recorded and key in self._estimated


def check_fixture() -> None:
    """서버 시작 때 고른 지역 파일을 끝까지 읽어 본다. 못 쓰면 FixtureError."""
    FixtureProviders(fixture_name())


class FixtureProviders:
    def __init__(self, name: str = DEFAULT_FIXTURE, fail: dict[str, str] | None = None):
        data = load_fixture(name)
        try:  # pydantic ValidationError는 ValueError다. 어느 칸이 빠졌는지 메시지에 있다
            self.recorded_at = datetime.fromisoformat(data["recorded_at"])
            self.points = {k: GeoPoint(**v) for k, v in data["points"].items()}
            self.places = [PlaceInfo(**p) for p in data["places"]]
            self._weather = [WeatherSlot(**w) for w in data["weather"]]
            self._preloaded = [PreloadedPlace(**p) for p in data["preloaded"]]
        except (TypeError, ValueError) as exc:
            raise FixtureError("지역 파일 {}의 값이 잘못됐습니다: {}".format(name, exc)) from exc
        self.day = date.fromisoformat(data["day"])
        self.home: str = data["home"]
        self.saved: list[str] = data["saved"]
        self.legs_fallback = legs_fallback(data, name)
        catalog = search_catalog(data, name)
        self.catalog = catalog
        # 검색 전용 보조 장소(place_id → PlaceInfo)와 그 파일의 날. 추천 후보 풀에는 넣지 않는다
        self.extra, self.extra_day = (_catalog(catalog, self.places, catalog_same(data, name)) if catalog
                                      else ({}, None))
        self.destinations: dict[str, str] = data["destinations"]
        if self.legs_fallback:
            self._legs = Legs(data["legs"], self._loc)
        elif self.extra:
            self._legs = Legs(data["legs"], self._loc, only=lambda a, b: a in self.extra or b in self.extra)
        else:
            self._legs = Legs(data["legs"], None)
        self._fail = fail or {}
        self._enroute: dict[tuple[float, float], tuple[str, str, float]] = {}
        # 도로 좌표선: 녹화본에 roads가 있으면 실제 도로(record_roads로 녹화), 없으면 구간 거리·시간에 맞춘 합성 좌표선
        self._roads = data.get("roads", {})
        self.road_source = "recorded" if self._roads else "synthetic"
        self._paths: dict[str, tuple[RoadPath, list[float]]] = {}
        self._boxes: dict[str, tuple[float, float, float, float]] = {}
        self._active: set[str] = set()      # 마지막으로 안내한 구간. 갈림길에서 GPS가 어느 구간인지 고를 때 쓴다
        self.congestions: list[Congestion] = []   # 시뮬레이션 상황 주입(정체). 경로 조회 결과와 주행 속도에 반영

    # ---- 도로 좌표선·정체 (시뮬레이션용) -----------------------------------------
    def _loc(self, key: str) -> GeoPoint | None:
        if key in self.points:
            return self.points[key]
        place = next((p for p in self.places if p.place_id == key), None) or self.extra.get(key)
        return place.location if place else None

    def path(self, key: str) -> tuple[RoadPath, list[float]] | None:
        """구간 'a>b'의 도로 좌표선과 누적 거리."""
        if key not in self._paths:
            leg = self._legs.get(key)
            a, b = (self._loc(k) for k in key.split(">"))
            if leg is None or a is None or b is None:
                return None
            if key in self._roads:
                rec = self._roads[key]
                built = RoadPath(points=[GeoPoint(lat=p[0], lng=p[1]) for p in rec["points"]],
                                 speeds_kmh=rec["speeds_kmh"], source="recorded")
            else:
                built = synthetic_road(a, b, leg["m"], leg["s"])
            lats, lngs = [p.lat for p in built.points], [p.lng for p in built.points]
            self._boxes[key] = (min(lats), max(lats), min(lngs), max(lngs))
            # 마지막에 넣는다: 여러 스레드가 함께 부를 때 _paths에 보이는 구간은 _boxes에도 있어야 한다.
            self._paths[key] = (built, road.cumulative(built))
        return self._paths[key]

    def speed_cap(self, point: GeoPoint) -> float | None:
        caps = [c.speed_kmh for c in self.congestions if haversine_m(c.center, point) <= c.radius_m]
        return min(caps) if caps else None

    def _leg_seconds(self, key: str, from_m: float = 0.0) -> int | None:
        """정체를 반영한 구간 시간. 정체가 없으면 녹화값 그대로(남은 거리만큼)."""
        leg, built = self._legs.get(key), self.path(key)
        if leg is None or built is None:
            return None
        path, cum = built
        full = road.travel_seconds(path, 0.0, None, cum)
        part = road.travel_seconds(path, from_m, self.speed_cap if self.congestions else None, cum)
        return ceil(leg["s"] * part / full) if full else leg["s"]

    def _on_road(self, point: GeoPoint):
        """GPS 점이 어느 구간 좌표선 위에 있는지. ('@', 출발, 도착, 좌표선 위 거리) 또는 None."""
        best = None
        for key in self._legs:
            built = self.path(key)
            if built is None:
                continue
            s, n, w, e = self._boxes[key]
            pad = 0.0005   # 약 50m
            if not (s - pad <= point.lat <= n + pad and w - pad <= point.lng <= e + pad):
                continue
            along, off = road.project(built[0], point, built[1])
            if off > ON_ROAD_M:
                continue
            rank = (round(off), key not in self._active, key)
            if best is None or rank < best[0]:
                best = (rank, key, along)
        if best is None:
            return None
        frm, to = best[1].split(">")
        return ("@", frm, to, best[2])

    def route_path(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RoadPath:
        self._maybe_fail("route")
        if len(points) < 2:
            raise ProviderError("invalid_response", "점이 2개 이상 필요합니다")
        out, used = None, []
        for p, q in zip(points, points[1:]):
            a, b = self._key(p), self._key(q)
            if not isinstance(b, str) or a is None or a == b:
                raise ProviderError("not_supported", "녹화되지 않은 구간")
            pieces = []
            if isinstance(a, tuple):
                if a[0] != "@":
                    raise ProviderError("not_supported", "녹화되지 않은 구간")
                _, frm, to, along = a
                path, cum = self.path(f"{frm}>{to}")
                pieces.append(road.tail(path, along, cum))
                used.append(f"{frm}>{to}")
                a = to          # 남은 길 끝까지 간 뒤 이어 간다(녹화본으로 낼 수 있는 상한)
            if a != b:
                built = self.path(f"{a}>{b}")
                if built is None:
                    raise ProviderError("not_supported", "녹화되지 않은 구간")
                pieces.append(built[0])
                used.append(f"{a}>{b}")
            if not pieces:
                raise ProviderError("not_supported", "같은 지점")
            for piece in pieces:
                out = piece if out is None else road.join(out, piece)
        self._active = set(used)
        return out

    def set_enroute(self, point: GeoPoint, from_key: str, to_key: str, fraction: float) -> None:
        """시뮬레이션 전용: 녹화된 구간 위를 달리는 차량 좌표를 등록한다.

        그 좌표에서 구간 끝까지는 남은 비율만큼, 다른 곳까지는 구간 끝을 거쳐 가는 값(실제보다 짧지 않은 상한)을 준다.
        실제 공급자는 좌표로 바로 조회하므로 이 기능이 없다.
        """
        self._enroute = {(point.lat, point.lng): (from_key, to_key, min(max(fraction, 0.0), 1.0))}

    def clear_enroute(self) -> None:
        self._enroute = {}

    def _cell(self, a, b) -> RouteCell:
        if a is None or b is None or isinstance(b, tuple):
            return RouteCell(error="not_supported")
        if isinstance(a, tuple) and a[0] == "@":   # 도로 위 GPS 점: 남은 좌표선 + (필요하면) 다음 구간
            _, frm, to, along = a
            rest = self._leg_seconds(f"{frm}>{to}", along)
            path, cum = self.path(f"{frm}>{to}")
            meters = ceil(self._legs[f"{frm}>{to}"]["m"] * (1 - along / cum[-1])) if cum[-1] else 0
            if b == to:
                return RouteCell(seconds=rest, meters=meters)
            onward = self._leg_seconds(f"{to}>{b}")
            if onward is None:
                return RouteCell(error="not_supported")
            return RouteCell(seconds=rest + onward, meters=meters + self._legs[f"{to}>{b}"]["m"])
        if isinstance(a, tuple):
            frm, to, f = a
            leg = self._legs.get(f"{frm}>{to}")
            if leg is None:
                return RouteCell(error="not_supported")
            rest = RouteCell(seconds=ceil(leg["s"] * (1 - f)), meters=ceil(leg["m"] * (1 - f)))
            if b == to:
                return rest
            onward = self._legs.get(f"{to}>{b}")
            if onward is None:
                return RouteCell(error="not_supported")
            return RouteCell(seconds=rest.seconds + onward["s"], meters=rest.meters + onward["m"])
        leg = self._legs.get(f"{a}>{b}")
        if leg is None:
            return RouteCell(error="not_supported")
        seconds = self._leg_seconds(f"{a}>{b}") if self.congestions else leg["s"]
        return RouteCell(seconds=seconds, meters=leg["m"])

    def _maybe_fail(self, call: str) -> None:
        if call in self._fail:
            raise ProviderError(self._fail[call])

    def place(self, place_id: str) -> PlaceInfo:
        return next(p for p in [*self.places, *self.extra.values()] if p.place_id == place_id)

    # ---- 인터페이스 -----------------------------------------------------------
    def search_places(self, query: str, area: Area) -> list[PlaceHit]:
        self._maybe_fail("search")
        hits = []
        for place in self.places:
            if place.location is None:
                continue
            text = " ".join(filter(None, [place.name, place.category, *place.tags]))
            if query and query not in text:
                continue
            distance = _distance_to_area(place.location, area)
            if distance is None:
                continue
            hits.append(PlaceHit(place=place, distance_m=round(distance, 1), source="api", fetched_at=self.recorded_at))
        return sorted(hits, key=lambda h: (h.distance_m, h.place.place_id))

    def route_matrix(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RouteMatrix:
        self._maybe_fail("route")
        keys = [self._key(p) for p in points]
        cells = []
        for a in keys:
            row = []
            for b in keys:
                if a is not None and a == b:
                    row.append(RouteCell(seconds=0, meters=0))
                    continue
                row.append(self._cell(a, b))
            cells.append(row)
        return RouteMatrix(points=points, cells=cells, depart_at=None, source="api", fetched_at=self.recorded_at)

    def weather(self, area: GeoPoint, t: datetime) -> WeatherSlot:
        self._maybe_fail("weather")
        for slot in self._weather:
            if slot.start <= t < slot.end and haversine_m(slot.area, area) <= 20_000:
                return slot
        return WeatherSlot(area=area, start=t, end=t, precip_prob=None, source="api", fetched_at=self.recorded_at)

    def preloaded(self, video_id: str) -> list[PreloadedPlace]:
        self._maybe_fail("preloaded")
        return [p for p in self._preloaded if p.video_id == video_id]

    def _key(self, point: GeoPoint):
        if (point.lat, point.lng) in self._enroute:
            return self._enroute[(point.lat, point.lng)]
        for name, p in self.points.items():
            if p == point:
                return name
        place = (next((p for p in self.places if p.location == point), None)
                 or next((p for p in self.extra.values() if p.location == point), None))
        return place.place_id if place else self._on_road(point)


def synthetic_road(a: GeoPoint, b: GeoPoint, meters: float, seconds: float, n: int = 24) -> RoadPath:
    """녹화 좌표선이 없을 때 쓰는 합성 도로. 진행 방향 오른쪽으로 휘어 길이가 녹화 거리와 같아지게 하고,
    양 끝(시내)은 느리고 가운데(국도)는 빠르게 해서 전체 시간이 녹화 시간과 같아지게 한다.
    가는 길과 오는 길은 휘는 쪽이 반대라 좌표선이 겹치지 않는다."""
    kx = 111_320 * cos(radians(a.lat))
    dx, dy = (b.lng - a.lng) * kx, (b.lat - a.lat) * 110_540
    d = (dx * dx + dy * dy) ** 0.5
    nx, ny = (dy / d, -dx / d) if d else (0.0, 0.0)   # 진행 방향의 오른쪽

    def build(h: float) -> list[GeoPoint]:
        pts = []
        for i in range(n + 1):
            t = i / n
            off = h * sin(pi * t)
            pts.append(GeoPoint(lat=a.lat + (dy * t + ny * off) / 110_540, lng=a.lng + (dx * t + nx * off) / kx))
        return pts

    def total(pts):
        return sum(haversine_m(p, q) for p, q in zip(pts, pts[1:]))

    lo, hi = 0.0, max(meters, 1.0)
    if total(build(0.0)) < meters:
        for _ in range(50):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if total(build(mid)) < meters else (lo, mid)
    pts = build(lo)
    lens = [haversine_m(p, q) for p, q in zip(pts, pts[1:])]
    weights = [0.7 + 0.6 * sin(pi * (i + 0.5) / n) for i in range(n)]
    k = sum(L / w for L, w in zip(lens, weights)) / max(seconds, 1)   # 속도 = k·w (m/s)
    return RoadPath(points=pts, speeds_kmh=[k * w * 3.6 for w in weights], source="synthetic")


def _distance_to_area(point: GeoPoint, area: Area) -> float | None:
    if area.center is not None and area.radius_m is not None:
        d = haversine_m(area.center, point)
        return d if d <= area.radius_m else None
    if area.path and area.buffer_m is not None:
        d = min(haversine_m(p, point) for p in area.path)
        for a, b in zip(area.path, area.path[1:]):          # 선분까지의 거리(가까운 거리라 평면 근사)
            dx, dy = b.lng - a.lng, b.lat - a.lat
            if dx or dy:
                f = min(max(((point.lng - a.lng) * dx + (point.lat - a.lat) * dy) / (dx * dx + dy * dy), 0.0), 1.0)
                d = min(d, haversine_m(GeoPoint(lat=a.lat + dy * f, lng=a.lng + dx * f), point))
        return d if d <= area.buffer_m else None
    raise ProviderError("invalid_response", "area에 center+radius_m 또는 path+buffer_m가 필요합니다")
