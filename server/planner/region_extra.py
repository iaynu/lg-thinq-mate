"""지역 파일의 시연 선택 칸(명세 서버 1차, 개발 A). 없으면 지금 동작 그대로다.

지역 파일(TRAVEL_FIXTURE) 최상위에 demo_themes처럼 둔다. 공급자(travel/providers, 개발 B)는 모르는 칸을 읽지 않으므로
이 파일이 따로 읽는다(load_fixture를 그대로 쓴다).
- demo_dwell_min: {place_id: 분} 장소별 머무는 분. 코스를 계산할 때 PlanStopInput.dwell로 넘긴다(없는 곳은 업종 기본값).
- demo_wait_min: {place_id: 분} 그 장소의 대기 분. 머무는 분에 더한다(머묾 20 + 대기 5 → 25). demo_dwell_min이 있는 곳만.
- demo_rain: [{start: "HH:MM", end: "HH:MM", prob: 0~100}] 시연 비 시간대. 승인 전 날씨 안내(2차)가 읽는다. 원장에 넣지 않고
  지금은 읽어서 검사만 한다.
숫자는 입력일 뿐이고 도착·출발·귀가 예정은 엔진(M5)이 계산한다.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Optional, Tuple

from travel.engine.schemas import Dwell, PlaceInfo, PlanStopInput
from travel.providers import fixture_name
from travel.providers.fixture import FixtureError, load_fixture

KEYS = ("demo_dwell_min", "demo_wait_min", "demo_rain")
MAX_MIN = 12 * 60
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass(frozen=True)
class RainWindow:
    start: str
    end: str
    prob: int


@dataclass(frozen=True)
class Extras:
    dwell_min: Dict[str, int] = field(default_factory=dict)
    wait_min: Dict[str, int] = field(default_factory=dict)
    rain: Tuple[RainWindow, ...] = ()

    def stay_min(self, place_id: str) -> Optional[int]:
        """머무는 분(대기 포함). 칸이 없는 곳은 None(엔진 업종 기본값)."""
        if place_id not in self.dwell_min:
            return None
        return self.dwell_min[place_id] + self.wait_min.get(place_id, 0)


def _minutes(name: str, key: str, value: object, places: set) -> Dict[str, int]:
    if not isinstance(value, dict):
        raise FixtureError("지역 파일 {}의 {}는 {{place_id: 분}} 모양이어야 합니다".format(name, key))
    out = {}
    for place_id, minutes in value.items():
        if place_id not in places:
            raise FixtureError("지역 파일 {}의 {}에 places에 없는 곳: {}".format(name, key, place_id))
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= MAX_MIN:
            raise FixtureError("지역 파일 {}의 {}.{}는 0~{} 사이의 정수 분이어야 합니다: {!r}".format(
                name, key, place_id, MAX_MIN, minutes))
        out[place_id] = minutes
    return out


def parse(name: str, data: dict) -> Extras:
    """선택 칸을 읽어 검사한다. 잘못되면 FixtureError(서버 시작이 실패한다)."""
    places = {p["place_id"] for p in data.get("places", [])}
    dwell = _minutes(name, "demo_dwell_min", data.get("demo_dwell_min", {}), places)
    wait = _minutes(name, "demo_wait_min", data.get("demo_wait_min", {}), places)
    lonely = sorted(set(wait) - set(dwell))
    if lonely:
        raise FixtureError("지역 파일 {}의 demo_wait_min은 demo_dwell_min이 있는 곳만 쓸 수 있습니다: {}".format(
            name, ", ".join(lonely)))
    raw = data.get("demo_rain", [])
    if not isinstance(raw, list):
        raise FixtureError("지역 파일 {}의 demo_rain은 목록이어야 합니다".format(name))
    rain = []
    for i, slot in enumerate(raw):
        ok = (isinstance(slot, dict) and set(slot) == {"start", "end", "prob"}
              and all(isinstance(slot[k], str) and _HHMM.match(slot[k]) for k in ("start", "end"))
              and slot["start"] < slot["end"] and isinstance(slot["prob"], int) and not isinstance(slot["prob"], bool)
              and 0 <= slot["prob"] <= 100)
        if not ok:
            raise FixtureError("지역 파일 {}의 demo_rain[{}]는 {{start, end(\"HH:MM\", start < end), prob(0~100)}}"
                               "이어야 합니다: {!r}".format(name, i, slot))
        rain.append(RainWindow(slot["start"], slot["end"], slot["prob"]))
    return Extras(dwell, wait, tuple(rain))


@lru_cache(maxsize=None)
def _load(name: str) -> Extras:
    return parse(name, load_fixture(name))


def extras() -> Extras:
    """지금 지역 파일(TRAVEL_FIXTURE)의 선택 칸. 부를 때마다 이름을 읽는다(테스트가 바꿀 수 있게)."""
    return _load(fixture_name())


def check() -> None:
    """서버 시작 때 지금 지역 파일의 선택 칸을 읽어 본다. 못 쓰면 FixtureError."""
    extras()


def stop_input(place: PlaceInfo) -> PlanStopInput:
    """코스 계산 입력. 지역 파일에 이 곳의 머무는 분이 없으면 PlanStopInput(place=place)와 같다(업종 기본값)."""
    stay = extras().stay_min(place.place_id)
    if stay is None:
        return PlanStopInput(place=place)
    return PlanStopInput(place=place, dwell=Dwell(min=stay, max=stay, source="estimate"))
