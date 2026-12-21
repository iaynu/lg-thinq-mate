"""주행 시뮬레이션 검증 콘솔. 사람이 직접 실제 장소를 경유지로 넣고, 상황을 주입하고, 변경안을 승인해 보며
경로·도착 시각이 맞게 바뀌는지, 오류가 없는지 확인한다.

  python -m travel.console                 http://localhost:8765
  python -m travel.console --offline       키 없이: 녹화 fixture의 더미 장소만으로

- 카카오 키가 있으면(.env의 KAKAO_REST_API_KEY) 장소는 카카오 로컬 검색의 실제 장소, 길은 카카오모빌리티
  길찾기다. 처음 보는 구간만 부르고 travel/.cache/에 남겨 둔다. 키는 출력·응답에 넣지 않는다.
- 이 콘솔은 개발 C의 검증 도구다. 제품의 시연 조작판(UI-2)·주행 화면(UI-1)은 이 화면이 아니라, 아래 /api가
  돌려주는 데이터(일정 버전·방문지별 예상 시각·변경안·경로선)와 조작 함수를 받아 쓰면 된다.
- 엔진은 그대로다. 콘솔은 M6 대역(DriveRuntime)과 에이전트 도구를 부르기만 한다.
- 서버는 이 PC(127.0.0.1)에서만 열린다.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import agent_tools as tools
from .drive_demo import DEFAULT_FIXTURE, day
from .drive_runtime import DriveRuntime
from .engine import road
from .engine.conditions import haversine_m
from .engine.schemas import Dwell, EngineError, GeoPoint, PlaceInfo, PlanStopInput
from .map_view import load_js_key
from .providers import FixtureProviders
from .providers.interface import ProviderError
from .providers.kakao import KakaoLocal, KakaoRoutes
from .providers.kma import KST, KmaForecast
from .providers.live import LiveProviders
from .sim_checks import audit

PAGE = Path(__file__).with_name("console.html")
CACHE_DIR = Path(__file__).resolve().parent / ".cache"
def conditions(return_by: datetime) -> list[dict]:
    return [
        {"key": "return_by", "value": return_by.isoformat(), "source": "utterance"},
        {"key": "weather", "value": {"avoid": "rain"}, "source": "utterance"},
        {"key": "hours", "value": "open_during_visit", "source": "profile"},
        {"key": "parking", "value": True, "source": "profile"},
    ]


CONDITIONS = conditions(day(18))
STARTER_GROUPS = (("AT4", "관광명소"), ("CT1", "문화시설"), ("CE7", "카페"), ("FD6", "음식점"))
DEFAULT_DWELL = 30
RATES = (1, 30, 60, 300, 900)


class Console:
    def __init__(self, live: bool = True, seed: int = 7, variation: float = 0.05, cache_dir: Path = CACHE_DIR,
                 routes: KakaoRoutes | None = None, local: KakaoLocal | None = None, kma: KmaForecast | bool | None = None,
                 day_mode: str = "sim", clock=lambda: datetime.now(KST)):
        self.lock = threading.RLock()
        self.routes = routes or (KakaoRoutes.from_env() if live else None)
        self.local = local or (KakaoLocal.from_env() if live else None)
        self.kma = (kma or None) if kma is not None else (KmaForecast.from_env() if live else None)   # False = 쓰지 않음
        self.day_mode, self._real_now = day_mode, clock
        self.cache_dir, self.seed, self.variation = cache_dir, seed, variation
        self.playing, self.rate, self.auto_pause = False, 300, True
        self.reset()

    # ---- 상태 만들기 -------------------------------------------------------------------
    @property
    def live(self) -> bool:
        return self.routes is not None

    def reset(self) -> dict:
        with self.lock:
            today = self.day_mode == "today" and self.live
            if today:   # 오늘 날짜: 지금 교통(다중 경유지로 구간표 일괄) + 기상청 실제 예보
                now = self._real_now().astimezone(KST)
                start = (now + timedelta(minutes=4)).replace(second=0, microsecond=0)
                start += timedelta(minutes=-start.minute % 5)   # 5분 단위로 올림(지금 이후)
                late = (start + timedelta(hours=5, minutes=59)).replace(minute=0)   # 오후 출발: 5시간 뒤 정시로 올림
                self.return_by = max(start.replace(hour=18, minute=0), late)
                fx = LiveProviders(DEFAULT_FIXTURE, routes=self.routes, realtime=True,
                                   cache_path=self.cache_dir / f"kakao_roads_now_{start:%Y%m%d}.json")
            elif self.live:   # 가상 토요일 10:00: 그 시각의 예상 교통(구간마다 미래 출발 길찾기)
                start, self.return_by = day(10), day(18)
                fx = LiveProviders(DEFAULT_FIXTURE, routes=self.routes, cache_path=self.cache_dir / "kakao_roads.json")
            else:
                start, self.return_by = day(10), day(18)
                fx = FixtureProviders(DEFAULT_FIXTURE)
            self.rt = DriveRuntime(start, conditions(self.return_by), fx, variation=self.variation, seed=self.seed)
            self.start = start
            self.weather_note = "녹화 fixture 예보(가상 날짜)" if not today else "예보 없음"
            self._kma_ids: set[int] = set()
            self.rt.destination = fx.points["yangpyeong"]
            self.found: dict[str, tuple[PlaceInfo, dict]] = {}
            self.dwell: dict[str, int] = {}
            self.points_made = 0
            self.playing = False
            self.pause_reason = ""
            if today:
                self.rt.weather = []          # fixture 예보는 가상 날짜 것이라 버린다
                if self.kma:
                    self._load_weather()
            if self.live:
                self.starters = self._starters()
            else:   # 키 없이: fixture 장소(팀 제작 더미)를 후보로
                self.starters = [p.place_id for p in fx.places]
                for p in fx.places:
                    self.found[p.place_id] = (p, {"address": None, "kakao_category": p.category, "url": None, "dummy": True})
            return {"ok": True}

    def _starters(self) -> list[str]:
        """목적지 주변 실제 장소 후보. 업종 코드로만 검색한다(특정 가게 이름을 넣지 않는다). 결과는 캐시에 둔다."""
        cache = self.cache_dir / "kakao_places.json"
        data = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        ids = []
        dest = self.rt.destination
        for code, _ in STARTER_GROUPS:
            key = f"{code}@{dest.lat:.4f},{dest.lng:.4f}"
            if key not in data and self.local is not None:
                try:
                    data[key] = [{"place": p.model_dump(mode="json"), "info": info}
                                 for p, info in self.local.category(code, dest, radius_m=8000, size=4)]
                except ProviderError as exc:
                    self.rt._note("route_fail", f"장소 검색 실패({exc.kind})")
                    continue
            for row in data.get(key, []):
                place = PlaceInfo(**row["place"])
                self.found[place.place_id] = (place, row["info"])
                ids.append(place.place_id)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return ids

    def _load_weather(self) -> bool:
        """기상청 단기예보를 목적지 격자로 받아 오늘 시연 시간대(1시간 칸)를 채운다. 실패는 기록만 하고 판정은 확인 불가."""
        dest = self.rt.destination
        try:
            slots = self.kma.slots(dest, self.start, self.return_by + timedelta(hours=3))
        except ProviderError as exc:
            self.weather_note = f"기상청 조회 실패({exc.kind})"
            self.rt._note("route_fail", f"기상청 예보를 받지 못함({exc.kind})")
            return False
        self.rt.weather = [w for w in self.rt.weather if id(w) not in self._kma_ids] + slots
        self._kma_ids = {id(w) for w in slots}
        known = sum(w.precip_prob is not None for w in slots)
        self.weather_note = f"기상청 단기예보 · {slots[0].fetched_at:%H:%M} 조회" if slots else "예보 없음"
        self.rt._note("inject", f"기상청 예보 반영: {known}/{len(slots)}시간 강수확률 있음")
        return True

    # ---- 시계 -----------------------------------------------------------------------
    def tick(self, real_dt: float) -> None:
        with self.lock:
            if not self.playing or self.rt._home():
                return
            held = len(self.rt.held)
            try:
                self.rt.advance(self.rate * real_dt)
            except Exception as exc:   # 결함은 멈추고 화면 검사 목록에 올린다
                self._fail("시뮬레이션", exc)
                return
            if self.auto_pause and len(self.rt.held) > held:
                self.playing, self.pause_reason = False, "변경안이 나와 일시정지"
            if self.rt._home():
                self.playing, self.pause_reason = False, "집 도착"

    def _fail(self, where: str, exc: Exception) -> dict:
        self.playing = False
        self.pause_reason = f"{where} 오류"
        last = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
        at = f" ({Path(last.filename).name}:{last.lineno})" if last else ""
        self.rt._note("error", f"{where}: {type(exc).__name__}{at}")
        return {"ok": False, "error": f"{type(exc).__name__}{at}"}

    # ---- 조작 (UI-2 조작판이 부를 수 있는 형태) -------------------------------------------
    def act(self, action: str, body: dict) -> dict:
        fn = getattr(self, f"do_{action}", None)
        if fn is None:
            return {"ok": False, "error": f"알 수 없는 조작 {action}"}
        with self.lock:
            held = len(self.rt.held)
            try:
                result = fn(**body)
                if self.auto_pause and self.playing and len(self.rt.held) > held:
                    self.playing, self.pause_reason = False, "변경안이 나와 일시정지"
                return result
            except ProviderError as exc:
                return {"ok": False, "error": f"공급자 실패({exc.kind})"}
            except (TypeError, ValueError, KeyError) as exc:
                return {"ok": False, "error": f"입력 오류: {type(exc).__name__} {exc}"}
            except Exception as exc:
                return self._fail(action, exc)

    def do_play(self, playing: bool | None = None, rate: int | None = None, auto_pause: bool | None = None) -> dict:
        if rate is not None:
            if int(rate) not in RATES:
                raise ValueError(f"배속은 {RATES} 중 하나")
            self.rate = int(rate)
        if auto_pause is not None:
            self.auto_pause = bool(auto_pause)
        if playing is not None:
            self.playing, self.pause_reason = bool(playing), ""
        return {"ok": True}

    def do_step(self, minutes: float = 5) -> dict:
        held = len(self.rt.held)
        self.rt.advance(float(minutes) * 60)
        return {"ok": True, "new_drafts": len(self.rt.held) > held}

    def do_reset(self) -> dict:
        return self.reset()

    def do_day(self, mode: str) -> dict:
        if mode not in ("sim", "today"):
            raise ValueError("sim 또는 today")
        if mode == "today" and not self.live:
            return {"ok": False, "error": "오늘 날짜 모드는 카카오 키가 있어야 합니다"}
        self.day_mode = mode
        return self.reset()

    def do_weather(self) -> dict:
        """기상청 실제 예보를 다시 받아 반영하고, 일정이 있으면 비 상황으로 판단한다."""
        if self.kma is None:
            return {"ok": False, "error": "KMA_SERVICE_KEY가 없습니다(.env 저장 확인)"}
        if self.day_mode != "today":
            return {"ok": False, "error": "가상 날짜(12/19)는 기상청 예보 범위(약 3일) 밖입니다. 오늘 날짜 모드에서 쓰세요"}
        if not self._load_weather():
            return {"ok": False, "error": self.weather_note}
        if self.rt.current is not None and not self.rt._home():
            self.rt._event("rain")
        return {"ok": True}

    def do_search(self, q: str, near: str = "auto") -> dict:
        q = (q or "").strip()
        if not q:
            raise ValueError("검색어가 비었음")
        center = self.rt.destination if near == "dest" or (near == "auto" and not self.rt.versions) \
            else GeoPoint(lat=self.rt.gps().lat, lng=self.rt.gps().lng)
        if self.local is None:   # 키 없이: fixture 장소에서 이름·업종으로 찾는다
            hits = [pid for pid, (p, _) in self.found.items() if q in (p.name or "") or q in (p.category or "")]
            return {"ok": True, "results": [self._place_view(pid) for pid in hits]}
        hits = self.local.keyword(q, center, radius_m=20_000, size=12)
        for place, info in hits:
            self.found[place.place_id] = (place, info)
        return {"ok": True, "results": [self._place_view(p.place_id) for p, _ in hits]}

    def _place(self, place_id: str) -> PlaceInfo:
        if place_id in self.rt.places:
            return self.rt.places[place_id]
        if place_id in self.found:
            return self.found[place_id][0]
        raise KeyError(place_id)

    def _dwell_for(self, place: PlaceInfo, minutes: int | None) -> Dwell:
        if minutes is None:
            default = self.rt.engine.policy.dwell_for(place.category)
            if default:
                return Dwell(min=default.min, max=default.max, source="estimate")
            minutes = DEFAULT_DWELL
        minutes = int(minutes)
        if not 5 <= minutes <= 240:
            raise ValueError("체류는 5~240분")
        return Dwell(min=minutes, max=minutes, source="user")

    def do_course(self, place_ids: list[str], dwell: dict | None = None, keep_order: bool = False) -> dict:
        """출발 전 코스 만들기. 순서는 엔진이 고른다(keep_order면 받은 순서)."""
        if not place_ids:
            raise ValueError("장소를 하나 이상 고르세요")
        dwell = dwell or {}
        stops = []
        for pid in dict.fromkeys(place_ids):
            place = self._place(pid)
            self.rt.add_place(place)
            stops.append(PlanStopInput(place=place, dwell=self._dwell_for(place, dwell.get(pid))))
        cur = self.rt.current
        base = cur.version if cur else 0
        try:
            plan = self.rt.engine.plan_best(stops, self.rt.position(), self.rt.home, self.rt.snapshot(),
                                            cur.id if cur else "it-console", base + 1, fixed_order=keep_order)
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code:
                return {"ok": False, "error": f"코스를 만들지 못함({code})"}
            raise
        draft = tools.DraftView(draft_id=self.rt.hold(plan.itinerary, base), base_version=base, kind="course",
                                reason_code="course_requested", course=tools._course(self.rt, plan.itinerary),
                                added=[self.rt.places[s.place_id].name or s.place_id for s in plan.itinerary.stops],
                                unverified_orders=plan.unverified_orders)
        self.rt.remember(tools.ToolResult(outcome="drafts", drafts=[draft]))
        self.rt._note("proposal", f"코스 변경안 ({len(stops)}곳, 순서 {plan.considered}가지 계산)")
        return {"ok": True, "draft_id": draft.draft_id}

    def _insert(self, place: PlaceInfo, minutes: int | None, placement: str = "best") -> dict:
        if self.rt.current is None:
            return {"ok": False, "error": "먼저 코스를 확정하세요"}
        if self.rt._home():
            return {"ok": False, "error": "이미 집에 도착함"}
        if any(s.place_id == place.place_id and not s.visited for s in self.rt.current.stops):
            return {"ok": False, "error": "이미 남은 일정에 있는 곳"}
        self.rt.add_place(place)
        precise = self.rt.fx.precise() if hasattr(self.rt.fx, "precise") else _null()
        with precise:
            try:
                found = self.rt.engine.propose_insert(place, self.rt.current, self.rt.places, self.rt.position(),
                                                      self.rt.home, self.rt.snapshot(), dwell=self._dwell_for(place, minutes),
                                                      placement=placement)
            except EngineError as exc:
                if exc.code != "INVALID_PLACEMENT":
                    raise
                return {"ok": False, "error": f"끼울 자리를 알 수 없음({placement})"}
        if found is None:   # 0분으로 계산하지 않는다
            self.rt._note("unverified", f"{place.name}: 구간을 조회하지 못해 변경안을 만들 수 없음")
            return {"ok": False, "error": "구간 조회 실패: 이 지점까지 길을 찾지 못했습니다"}
        result = tools.ToolResult(outcome="drafts", drafts=[tools._hold(self.rt, found)])
        self.rt.remember(result)
        self.rt._note("proposal", f"경유지 추가 변경안: {place.name}")
        return {"ok": True, "draft_id": result.drafts[0].draft_id}

    def do_add(self, place_id: str, dwell: int | None = None, placement: str = "best") -> dict:
        return self._insert(self._place(place_id), dwell, placement)

    def do_add_point(self, lat: float, lng: float, dwell: int = DEFAULT_DWELL, placement: str = "best") -> dict:
        """지도에서 찍은 좌표를 경유지로. 업종을 모르므로 실내·영업시간은 확인 불가로 둔다."""
        self.points_made += 1
        place = PlaceInfo(place_id=f"pt-{self.points_made}", name=f"지도 지점 {self.points_made}",
                          location=GeoPoint(lat=round(float(lat), 6), lng=round(float(lng), 6)), tags=["map_point"])
        self.found[place.place_id] = (place, {"address": None, "kakao_category": None, "url": None})
        if self.rt.current is None:
            return {"ok": True, "place": self._place_view(place.place_id)}
        return self._insert(place, dwell, placement)

    def do_rest(self) -> dict:
        precise = self.rt.fx.precise() if hasattr(self.rt.fx, "precise") else _null()
        with precise:
            result = self.rt.remember(tools.propose_change(self.rt, "rest"))
        self.rt._note("proposal", f"휴식 요청: 변경안 {len(result.drafts)}개" if result.drafts else f"휴식 요청: 변경안 없음({result.status})")
        return {"ok": True, "drafts": len(result.drafts)}

    def do_revert(self) -> dict:
        result = self.rt.remember(tools.revert_course(self.rt))
        self.rt._note("proposal", f"이전 코스로: 변경안 {len(result.drafts)}개" if result.drafts else f"이전 코스로: {result.status}")
        return {"ok": bool(result.drafts), "error": None if result.drafts else result.status}

    def do_approve(self, draft_id: str) -> dict:
        if self.rt.confirm(draft_id) is not None:
            return {"ok": True}
        why = self.rt.confirm_refusal
        if why == "drift":   # 만든 뒤 상황이 바뀜: 지금 기준 새 변경안으로 다시 묻는다
            return {"ok": False, "redraft": self.rt.confirm_redraft,
                    "error": "변경안을 만든 뒤 상황이 바뀌어 지금 위치 기준으로 다시 계산했습니다. 새 변경안을 확인하세요"}
        if why == "route_fail":
            return {"ok": False, "error": "지금 위치에서 다시 계산하지 못해 확정하지 않았습니다(구간 조회 실패)"}
        return {"ok": False, "error": "지난 버전 기준의 변경안이라 승인할 수 없음"}

    def do_decline(self) -> dict:
        self.rt.decline_all()
        self.rt._note("declined", "변경안 보류(확정 일정 유지)")
        return {"ok": True}

    def do_rain(self, start: str = "13:00", end: str = "16:00", prob: int = 80) -> dict:
        a, b = _at(self.rt.now, start), _at(self.rt.now, end)
        if b <= a or not 0 <= int(prob) <= 100:
            raise ValueError("시각 또는 확률이 잘못됨")
        self.rt.inject_rain(a, b, int(prob))
        return {"ok": True}

    def do_congestion(self, km_ahead: float | None = 3, radius_km: float = 3, speed: float = 12,
                      lat: float | None = None, lng: float | None = None) -> dict:
        if lat is not None and lng is not None:
            center = GeoPoint(lat=float(lat), lng=float(lng))
        else:
            center = self.rt.ahead_point(float(km_ahead))
            if center is None:
                return {"ok": False, "error": "주행 중일 때만 앞쪽에 넣을 수 있음(지도에서 위치를 찍어 넣을 수는 있음)"}
        if not (0.2 <= float(radius_km) <= 20 and 1 <= float(speed) <= 80):
            raise ValueError("반경 0.2~20km, 속도 1~80km/h")
        self.rt.inject_congestion(center, float(radius_km) * 1000, float(speed), "콘솔 주입")
        return {"ok": True}

    def do_clear(self) -> dict:
        self.rt.clear_congestion()
        return {"ok": True}

    def do_hours(self, place_id: str, close: str) -> dict:
        place = self.rt.places[place_id]
        if not place.hours.value:   # 영업시간을 모르는 실제 장소: 시험용으로 하루 영업을 먼저 넣는다
            from .engine.schemas import HoursFact, OpenInterval
            self.rt.places[place_id] = place.model_copy(update={"hours": HoursFact(
                value=[OpenInterval(open=_at(self.rt.now, "00:00"), close=_at(self.rt.now, "23:59"))],
                source="injected", fetched_at=datetime.now().astimezone())})
        self.rt.inject_hours(place_id, _at(self.rt.now, close))
        return {"ok": True}

    # ---- 화면용 상태 (앱 지도·조작판도 이 형식을 받으면 된다) ---------------------------------
    def _weather_view(self) -> list[dict]:
        """시연 시간대 1시간 칸마다 목적지 강수확률(같은 칸에 여러 값이면 나중에 들어온 것)과 출처."""
        out, t = [], self.start.replace(minute=0)
        dest = self.rt.destination
        while t < self.return_by + timedelta(hours=1):
            hit = None
            for w in self.rt.weather:
                if w.start <= t < w.end and (dest is None or haversine_m(w.area, dest) <= 20_000):
                    hit = w
            src = None if hit is None else "kma" if id(hit) in self._kma_ids else "injected" if hit.source == "injected" else "fixture"
            out.append({"h": t.strftime("%H"), "prob": hit.precip_prob if hit else None, "source": src})
            t += timedelta(hours=1)
        return out

    def _place_view(self, pid: str) -> dict:
        place, info = self.found.get(pid) or (self.rt.places[pid], {})
        default = self.rt.engine.policy.dwell_for(place.category)
        return {"place_id": pid, "name": place.name, "category": place.category,
                "kakao_category": info.get("kakao_category"), "address": info.get("address"), "url": info.get("url"),
                "dummy": bool(info.get("dummy")), "lat": place.location.lat, "lng": place.location.lng,
                "indoor": place.indoor.value, "indoor_source": place.indoor.source,
                "hours_known": place.hours.value is not None, "parking": place.parking.value,
                "dwell_default": [default.min, default.max] if default else None}

    def _leg_points(self, a: str, b: str, start: GeoPoint, end: GeoPoint) -> list[list[float]]:
        built = self.rt.fx.path(f"{a}>{b}") if f"{a}>{b}" in self.rt.fx._legs else None
        if built:
            return [[p.lat, p.lng] for p in built[0].points]
        return [[start.lat, start.lng], [end.lat, end.lng]]     # 아직 길을 받지 않은 구간: 직선(점선으로 그림)

    def _line(self, stops: list[str]) -> list[dict]:
        """지금 위치 → 남은 방문지 → 집 선. 구간마다 실제 도로선인지(road) 직선인지 표시."""
        rt, sim = self.rt, self.rt.sim
        out, prev = [], None
        here = GeoPoint(lat=sim.point.lat, lng=sim.point.lng)
        seq = [*stops, "home"]
        if sim.mode == "driving" and sim.path is not None and seq and seq[0] == sim.target:
            out.append({"road": True, "points": [[p.lat, p.lng] for p in road.tail(sim.path, sim.dist, sim._cum).points]})
            prev = seq.pop(0)
        elif sim.mode in ("dwelling", "arrived", "ready") and sim.target in rt.places:
            prev = sim.target
        for key in seq:
            end = rt._point_of(key)
            if prev is None:
                out.append({"road": False, "points": [[here.lat, here.lng], [end.lat, end.lng]]})
            else:
                pts = self._leg_points(prev, key, rt._point_of(prev), end)
                out.append({"road": len(pts) > 2, "points": pts})
            prev = key
        return out

    def state(self, track_from: int = 0, paths_n: int = -1) -> dict:
        with self.lock:
            rt, sim = self.rt, self.rt.sim
            cur = rt.current
            fix = rt.gps()
            hm = lambda t: t.strftime("%H:%M") if t else None
            remaining = [s.place_id for s in cur.stops if not s.visited] if cur else []
            course = []
            if cur:
                for i, s in enumerate(cur.stops):
                    phase = "past" if s.visited and not (sim.target == s.place_id and sim.mode == "dwelling") else (
                        "now" if sim.target == s.place_id else "next")
                    course.append({**self._place_view(s.place_id), "arrive": hm(s.arrive), "depart": hm(s.depart),
                                   "visited": s.visited, "phase": phase, "promised": hm(rt._promised.get(s.place_id)),
                                   "dwell_min": [s.dwell.min, s.dwell.max] if s.dwell else None,
                                   "checks": [{"key": c.key, "state": c.state, "reason": c.reason_code,
                                               "source": c.data_source, "evidence": c.evidence}
                                              for c in cur.checks if c.place_id == s.place_id]})
            versions = []
            for v in rt.versions:
                note = rt.version_notes.get(v.version, {})
                versions.append({"version": v.version, "status": v.status, "t": hm(note.get("t")),
                                 "kind": note.get("kind"), "reason": note.get("reason"), "added": note.get("added", []),
                                 "removed": note.get("removed", []), "return_eta": hm(v.return_eta),
                                 "before": hm(note.get("before")), "delta": note.get("return_delta_min"),
                                 "stops": [{"name": _nm(rt, s.place_id), "arrive": hm(s.arrive), "visited": s.visited}
                                           for s in v.stops]})
            drafts = []
            for did, view in rt.draft_views.items():
                if did not in rt.held:
                    continue
                stale = rt.held[did][0] != rt.current_version
                made = rt.held_at.get(did)
                drafts.append({**view.model_dump(mode="json"), "stale": stale,
                               "age_min": None if made is None else int((rt.now - made).total_seconds() // 60),
                               "line": self._line([s.place_id for s in view.course.stops if not s.visited])})
            slack = next((c.slack_min for c in cur.checks if c.key == "return_by"), None) if cur else None
            target = sim.target if sim.mode in ("driving", "dwelling", "arrived", "ready") else None
            next_stop = next((s for s in cur.stops if s.place_id == target), None) if cur and target else None
            calls = {"routes": self.routes.calls if self.routes else 0, "local": self.local.calls if self.local else 0, "kma": self.kma.calls if self.kma else 0,
                     "fetched": getattr(rt.fx, "fetched", 0)}
            out = {
                "now": rt.now.isoformat(), "clock": hm(rt.now), "date": rt.now.strftime("%m월 %d일"),
                "playing": self.playing, "rate": self.rate, "auto_pause": self.auto_pause, "pause_reason": self.pause_reason,
                "live": self.live, "road_source": rt.fx.road_source, "calls": calls,
                "mode": sim.mode, "home_done": rt._home(),
                "car": {"lat": fix.lat, "lng": fix.lng, "heading": fix.heading, "speed_kmh": round(fix.speed_kmh),
                        "moving": fix.moving},
                "odometer_km": round(sim.odometer_m / 1000, 1),
                "target": {"id": target, "name": "집" if target == "home" else _nm(rt, target) if target else None,
                           "eta": hm(next_stop.arrive) if next_stop else (hm(cur.return_eta) if cur and target == "home" else None),
                           "remaining_km": round(sim.remaining_m() / 1000, 1) if sim.remaining_m() is not None else None},
                "version": rt.current_version, "return_eta": hm(cur.return_eta) if cur else None,
                "return_by": hm(self.return_by), "start": hm(self.start), "slack_min": slack, "pending": rt.pending(),
                "day_mode": self.day_mode if self.live else "sim", "has_kma": self.kma is not None,
                "weather": self._weather_view(), "weather_note": self.weather_note,
                "course": course, "versions": versions, "drafts": drafts,
                "line": self._line(remaining) if cur and not rt._home() else [],
                "home": rt.home.model_dump(), "destination": rt.destination.model_dump() if rt.destination else None,
                "congestions": [c.model_dump() for c in rt.fx.congestions],
                "eta_log": [[hm(t), hm(e)] for t, e in rt.eta_log[-120:]],
                "log": [{"t": hm(e["t"]), "kind": e["kind"], "text": e["text"]} for e in rt.log[-120:]],
                "audit": audit(rt),
                "starters": [self._place_view(pid) for pid in self.starters if pid in self.found],
                "track_from": track_from,
                "track": [[f.lat, f.lng, round(f.speed_kmh)] for f in rt.track[track_from:]],
                "track_n": len(rt.track), "paths_n": len(rt.paths),
            }
            if paths_n != len(rt.paths):
                out["paths"] = [{"target": p["target"], "rerouted": p["rerouted"], "points": p["points"]} for p in rt.paths]
            return out


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _nm(rt, pid: str) -> str:
    place = rt.places.get(pid)
    return (place.name if place and place.name else pid) if pid != "home" else "집"


def _at(now: datetime, hhmm: str) -> datetime:
    h, m = (int(x) for x in str(hhmm).split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def build_page(js_key: str | None) -> bytes:
    return PAGE.read_text(encoding="utf-8").replace("__KAKAO_JS_KEY__", json.dumps(js_key or "")).encode("utf-8")


def make_handler(console: Console, page):
    """page: 페이지 bytes 또는 요청마다 페이지를 만드는 함수(HTML을 고치면 새로고침만 하면 된다)."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path in ("/", "/index.html"):
                return self._send(200, "text/html; charset=utf-8", page() if callable(page) else page)
            if path == "/api/state":
                args = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                body = console.state(int(args.get("track_from", 0) or 0), int(args.get("paths_n", -1) or -1))
                return self._json(body)
            self._send(404, "text/plain; charset=utf-8", b"not found")

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/"):
                return self._send(404, "text/plain; charset=utf-8", b"not found")
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            except ValueError:
                return self._json({"ok": False, "error": "JSON 아님"}, 400)
            self._json(console.act(path[5:], body if isinstance(body, dict) else {}))

        def _json(self, body: dict, status: int = 200) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False).encode("utf-8"))

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass
    return Handler


def run_clock(console: Console, stop: threading.Event, every: float = 0.1) -> None:
    last = time.monotonic()
    while not stop.wait(every):
        now = time.monotonic()
        console.tick(now - last)
        last = now


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--variation", type=float, default=0.05)
    parser.add_argument("--offline", action="store_true", help="카카오 API를 부르지 않고 녹화 fixture만 쓴다")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    console = Console(live=not args.offline, seed=args.seed, variation=args.variation)
    key = load_js_key()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(console, lambda: build_page(key)))
    stop = threading.Event()
    threading.Thread(target=run_clock, args=(console, stop), daemon=True).start()
    mode = "실제 장소·길찾기(카카오)" if console.live else "녹화 fixture(키 없음 또는 --offline)"
    print(f"검증 콘솔: http://localhost:{args.port}  · {mode} · 지도 키 {'있음' if key else '없음'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
