"""검증 콘솔용 공급자: 녹화 fixture + 카카오 길찾기 실시간 조회.

FixtureProviders와 같게 동작하되, 녹화되지 않은 구간은 카카오모빌리티 길찾기를 불러 채운다.
- 처음 보는 구간(장소 → 장소)은 길찾기를 한 번 부르고, 좌표 기준 캐시 파일에 남겨 다음 실행에서 다시 부르지 않는다.
- 주행 중 목적지가 바뀌면 지금 GPS 좌표에서 길찾기를 바로 불러 실제로 다시 탐색한다(녹화본의 상한 대신).
  그 경로는 "gpsN>목적지" 구간으로 등록해 이후 위치 맞춤·남은 시간 계산에 그대로 쓴다.
- 주행 중 위치에서 다른 장소까지의 시간은 기본으로 "지금 구간 끝까지 + 그다음" 상한을 쓴다. 감시(2분마다)
  때마다 길찾기를 부르지 않기 위해서다. 사용자가 경유지를 넣을 때처럼 정확한 값이 필요하면 precise()로 감싼다.
- 실패는 숨기지 않는다. 길찾기 실패 칸은 0분이 아니라 오류 칸이고, 종류(auth·quota·timeout·not_supported…)를 남긴다.
- 교통 기준은 둘 중 하나다. realtime=False(기본): 모든 구간에 같은 미래 출발 시각의 예상 교통(녹화본과 같은 기준,
  구간마다 한 번씩 부른다). realtime=True: 지금 교통. 이때는 다중 경유지 길찾기 한 번에 모든 장소 쌍을 이어 넣어
  구간표를 채운다(pair_tour). 그 API는 출발 시각을 무시하므로 미래 기준에는 쓰지 않는다.
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ..engine import road
from ..engine.road import RoadPath
from ..engine.schemas import GeoPoint, PlaceInfo
from .fixture import FixtureProviders
from .interface import ProviderError, RouteCell, RouteMatrix
from .kakao import KakaoRoutes, pair_tour

RETRY_AFTER_S = 60          # 일시 오류(시간 초과·네트워크·한도)가 난 구간을 다시 부르기까지 기다리는 실제 초
PERMANENT = ("not_supported", "invalid_response")


def _ck(a: GeoPoint, b: GeoPoint) -> str:
    return f"{a.lat:.6f},{a.lng:.6f}>{b.lat:.6f},{b.lng:.6f}"


class LiveProviders(FixtureProviders):
    def __init__(self, name: str = "yangpyeong_road.json", routes: KakaoRoutes | None = None,
                 cache_path: Path | None = None, depart_at: datetime | None = None, keep_places: bool = False,
                 realtime: bool = False):
        """keep_places=False면 fixture의 더미 장소를 빼고 집·목적지 좌표만 남긴다(실제 장소는 add_place로 넣는다)."""
        super().__init__(name)
        if not keep_places:
            self.places = []
            known = set(self.points)
            self._legs = {k: v for k, v in self._legs.items() if set(k.split(">")) <= known}
            self._roads = {k: v for k, v in self._roads.items() if k in self._legs}
        self.routes = routes
        meta = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / name).read_text(encoding="utf-8")).get("road_meta") or {}
        self.realtime = realtime
        if realtime:   # 녹화본(미래 기준) 도로는 섞지 않는다
            self._legs = {k: v for k, v in self._legs.items() if k not in self._roads}
            self._roads = {}
            self.depart_at = None
        else:
            self.depart_at = depart_at or (datetime.fromisoformat(meta["depart_at"]) if meta.get("depart_at") else None)
        self.cache_path = cache_path
        self._cache: dict[str, dict] = {}
        if cache_path and cache_path.exists():
            self._cache = json.loads(cache_path.read_text(encoding="utf-8")).get("legs", {})
        self._errors: dict[str, tuple[str, float]] = {}   # 구간 → (오류 종류, 실패한 실제 시각)
        self._gps = 0
        self.precise_from_gps = False
        self.fetched = 0            # 이번 실행에서 길찾기로 새로 받은 구간 수
        self.road_source = "live" if routes else self.road_source

    # ---- 장소 ---------------------------------------------------------------------
    def add_place(self, place: PlaceInfo) -> None:
        if place.location is None:
            raise ProviderError("invalid_response", "좌표 없는 장소")
        self.places = [p for p in self.places if p.place_id != place.place_id] + [place]
        for key in [k for k in self._legs if place.place_id in k.split(">")]:   # 같은 ID로 좌표가 바뀌었으면 다시 받는다
            self._legs.pop(key), self._roads.pop(key, None), self._paths.pop(key, None)

    def leg_error(self, key: str) -> str | None:
        return self._errors.get(key, (None, 0))[0]

    # ---- 구간 채우기 -----------------------------------------------------------------
    def _store(self, key: str, path: RoadPath, seconds: int, meters: int) -> None:
        self._legs[key] = {"s": seconds, "m": meters}
        self._roads[key] = {"points": [[p.lat, p.lng] for p in path.points], "speeds_kmh": path.speeds_kmh}
        self._paths.pop(key, None)

    def _ensure(self, key: str) -> None:
        if key in self._legs:
            return
        frm, to = key.split(">")
        a, b = self._loc(frm), self._loc(to)
        if a is None or b is None or a == b:
            return
        cached = self._cache.get(_ck(a, b))
        if cached:
            self._store(key, RoadPath(points=[GeoPoint(lat=p[0], lng=p[1]) for p in cached["points"]],
                                      speeds_kmh=cached["speeds_kmh"], source="recorded"), cached["s"], cached["m"])
            return
        if self.routes is None:
            return
        kind, when = self._errors.get(key, (None, 0.0))
        if kind in PERMANENT or (kind and time.monotonic() - when < RETRY_AFTER_S):
            return
        try:
            path, seconds, meters = self._directions(a, b)
        except ProviderError as exc:
            self._errors[key] = (exc.kind, time.monotonic())
            return
        self._errors.pop(key, None)
        self._store(key, path, seconds, meters)
        self.fetched += 1
        self._cache[_ck(a, b)] = {"s": seconds, "m": meters, **self._roads[key]}
        self._save()

    def _directions(self, a: GeoPoint, b: GeoPoint) -> tuple[RoadPath, int, int]:
        from ..record_roads import thin      # 순환 import를 피한다
        path, seconds, meters = self.routes.directions(a, b, self.depart_at)
        return thin(path, seconds), seconds, meters

    def _save(self) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"depart_at": self.depart_at.isoformat() if self.depart_at else None,
                                   "legs": self._cache}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_path)

    @contextmanager
    def precise(self):
        """이 안에서는 주행 중 위치 → 다른 장소 시간을 길찾기로 바로 받는다(사용자 요청 한 번에만 쓴다)."""
        before, self.precise_from_gps = self.precise_from_gps, True
        try:
            yield
        finally:
            self.precise_from_gps = before

    def prefetch(self, keys: list[str]) -> int:
        """지금 교통 기준일 때: keys 사이 빠진 구간을 다중 경유지 길찾기로 한꺼번에 받는다. 부른 횟수를 돌려준다."""
        if not (self.realtime and self.routes):
            return 0
        keys = [k for k in dict.fromkeys(keys) if self._loc(k) is not None]
        missing = {(a, b) for a in keys for b in keys if a != b and f"{a}>{b}" not in self._legs
                   and self._cache.get(_ck(self._loc(a), self._loc(b))) is None and not self.leg_error(f"{a}>{b}")}
        if len(missing) < 2:
            return 0
        nodes = sorted({k for pair in missing for k in pair})
        order = [nodes[i] for i in pair_tour(len(nodes))]
        before = self.routes.calls
        from ..record_roads import thin
        try:
            legs = self.routes.route_via([self._loc(k) for k in order], None)
        except ProviderError as exc:   # 구간별로 다시 부르게 두고(_ensure), 일시 오류만 기록
            for a, b in missing:
                if exc.kind not in PERMANENT:
                    self._errors[f"{a}>{b}"] = (exc.kind, time.monotonic())
            return self.routes.calls - before
        for (a, b), (path, seconds, meters) in zip(zip(order, order[1:]), legs):
            key = f"{a}>{b}"
            if key in self._legs:
                continue
            self._store(key, thin(path, seconds), seconds, meters)
            self.fetched += 1
            self._cache[_ck(self._loc(a), self._loc(b))] = {"s": seconds, "m": meters, **self._roads[key]}
        self._save()
        return self.routes.calls - before

    # ---- 인터페이스 덮어쓰기 ----------------------------------------------------------
    def _cell(self, a, b) -> RouteCell:
        if isinstance(a, str) and isinstance(b, str) and a != b:
            self._ensure(f"{a}>{b}")
            if f"{a}>{b}" not in self._legs and self.leg_error(f"{a}>{b}"):
                return RouteCell(error=self.leg_error(f"{a}>{b}"))
        elif isinstance(a, tuple) and a[0] == "@" and isinstance(b, str) and b != a[2]:
            self._ensure(f"{a[2]}>{b}")
        return super()._cell(a, b)

    def route_matrix(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RouteMatrix:
        keys = [self._key(p) for p in points]
        self.prefetch([k if isinstance(k, str) else k[2] for k in keys if k is not None and (isinstance(k, str) or k[0] == "@")])
        matrix = super().route_matrix(points, depart_at)
        if not (self.precise_from_gps and self.routes):
            return matrix
        keys = [self._key(p) for p in points]
        for i, (p, a) in enumerate(zip(points, keys)):
            if not (isinstance(a, tuple) and a[0] == "@"):
                continue
            for j, (q, b) in enumerate(zip(points, keys)):
                if i == j or not isinstance(b, str) or b == a[2]:
                    continue        # 지금 가는 곳까지는 남은 좌표선이 정확하다
                try:
                    path, seconds, meters = self._directions(p, q)
                except ProviderError as exc:
                    matrix.cells[i][j] = RouteCell(error=exc.kind)
                    continue
                if self.congestions:      # 주입한 정체는 받은 좌표선 위 속도 상한으로 반영
                    free = road.travel_seconds(path)
                    capped = road.travel_seconds(path, 0.0, self.speed_cap)
                    seconds = round(seconds * capped / free) if free else seconds
                matrix.cells[i][j] = RouteCell(seconds=seconds, meters=meters)
        return matrix

    def route_path(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RoadPath:
        if self.routes is None:
            return super().route_path(points, depart_at)
        if len(points) < 2:
            raise ProviderError("invalid_response", "점이 2개 이상 필요합니다")
        out, used = None, []
        for p, q in zip(points, points[1:]):
            a, b = self._key(p), self._key(q)
            if not isinstance(b, str) or a is None or a == b:
                raise ProviderError("not_supported", "도착점이 등록된 장소가 아님")
            if isinstance(a, tuple):     # 주행 중: 지금 GPS 좌표에서 실제로 다시 탐색한다
                path, seconds, meters = self._directions(p, q)
                self._gps += 1
                gk = f"gps{self._gps}"
                self.points[gk] = p
                key = f"{gk}>{b}"
                self._store(key, path, seconds, meters)
            else:
                key = f"{a}>{b}"
                self._ensure(key)
                if key not in self._legs:
                    raise ProviderError(self.leg_error(key) or "not_supported", "구간 조회 실패")
            used.append(key)
            piece = self.path(key)[0]
            out = piece if out is None else road.join(out, piece)
        self._active = set(used)
        return out
