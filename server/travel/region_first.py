"""지역 우선 추천(places216 실사용 3단계, 개발 A). 지역 파일 최상위에 "region_first": true가 있을 때만 쓴다.

없으면(demo16·demo16-spec·places64 등) 아무것도 하지 않는다: 추천·코스·문장이 예전과 같다.
- 고른 지역: 목적지로 준 지역(목적지 좌표가 지역 점이면 그 지역), 없으면 여행을 시작할 때 고른 출발 지역(계약 1.6.5 start).
  둘 다 지역 점이 아니면 고른 지역이 없다.
- 고른 지역이 있으면 찜은 그 지역 것만 추천에 넣고(다른 지역 찜이 목록을 차지하지 않게), 목적지 목록은 그 지역 장소를 앞으로 옮긴다.
- 먼 곳 안내(계약 1.6.6 Candidate.notice): 고른 지역 밖 장소이거나 귀가 판정이 늦음(violated)인 후보에 쉬운 말 한 줄.
- 다음 날 귀가: 귀가 판정 문장의 예상 귀가가 기준 날짜보다 뒤면 "다음 날"(이틀 뒤부터 "N일 뒤")을 붙인다.
지역은 지역 파일의 courses(course_id = 지역 점 키)와 장소의 provenance.course_id로 안다. 엔진(travel/engine)은 고치지 않는다.
"""

import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

from travel.providers import fixture_name
from travel.providers.fixture import FixtureError, load_fixture

KST = timezone(timedelta(hours=9))
FLAG = "region_first"
FAR_NOTICE = "이동이 길어 귀가가 늦어질 수 있어요."
_RETURN = re.compile(r"예상 귀가 (\d\d):(\d\d), 귀가 조건 (\d\d):(\d\d)")


class Regions:
    def __init__(self, points: Dict[str, Tuple[float, float]], place_region: Dict[str, str],
                 names: Optional[Dict[str, str]] = None) -> None:
        self.points = points                  # 지역 점 키(course_id) → (lat, lng)
        self.place_region = place_region      # place_id → course_id
        self.names = names or {}              # 지역 이름(목적지 이름) → course_id, 지역 파일 destinations 순서

    def of_point(self, lat: float, lng: float) -> Optional[str]:
        return next((k for k, p in self.points.items() if p == (lat, lng)), None)


def parse(name: str, data: dict) -> Optional[Regions]:
    flag = data.get(FLAG)
    if flag is None or flag is False:
        return None
    if flag is not True:
        raise FixtureError("지역 파일 {}의 {}에는 true만 쓸 수 있습니다: {!r}".format(name, FLAG, flag))
    try:
        keys = [c["course_id"] for c in data["courses"]]
        points = {k: (data["points"][k]["lat"], data["points"][k]["lng"]) for k in keys}
        place_region = {p["place_id"]: p["provenance"]["course_id"] for p in data["places"]
                        if p["provenance"]["course_id"] in points}
        names = {name: key for name, key in data["destinations"].items() if key in points}
    except (KeyError, TypeError) as exc:
        raise FixtureError("지역 파일 {}에 {}을 쓰려면 courses·points·provenance.course_id가 필요합니다: {!r}".format(
            name, FLAG, exc)) from exc
    return Regions(points, place_region, names)


@lru_cache(maxsize=None)
def _load(name: str) -> Optional[Regions]:
    return parse(name, load_fixture(name))


def regions() -> Optional[Regions]:
    """지금 지역 파일의 지역표. 표시가 없으면 None(부를 때마다 이름을 읽는다: 테스트가 바꿀 수 있게)."""
    return _load(fixture_name())


def enabled() -> bool:
    return regions() is not None


def region_names() -> List[str]:
    """고를 수 있는 지역 이름(지역 파일 destinations 중 지역 점을 가리키는 것, 파일 순서). 끄면 빈 목록.
    준비 질문 "어느 지역으로 가세요?"의 보기(app/prep.py)에 쓴다."""
    table = regions()
    return list(table.names) if table is not None else []


def region_name(key: Optional[str]) -> Optional[str]:
    """지역 점 키(course_id) → 지역 이름. 모르면 None."""
    table = regions()
    if table is None or key is None:
        return None
    return next((name for name, k in table.names.items() if k == key), None)


def chosen(destination, home) -> Optional[str]:
    """고른 지역: 목적지가 지역 점이면 그 지역, 아니면 출발·귀가 점(start)이 지역 점이면 그 지역. 끄면 None."""
    table = regions()
    if table is None:
        return None
    for point in (destination, home):
        if point is not None:
            found = table.of_point(point.lat, point.lng)
            if found is not None:
                return found
    return None


def area_for(area: str, destination) -> str:
    """목적지가 지역 점이고 범위를 따로 말하지 않았으면(기본 both) 목적지 주변만 찾는다. 먼 지역으로 가는 길(수백 km)의
    후보가 지역 장소를 목록 밖으로 밀어내지 않게 한다. "가는 길"을 말했으면(on_route) 그대로. 끄면 그대로."""
    table = regions()
    if table is None or destination is None or area != "both":
        return area
    return "near_destination" if table.of_point(destination.lat, destination.lng) is not None else area


def saved_in(saved: Sequence, region: Optional[str]) -> List:
    """찜 중 고른 지역 것만. 고른 지역이 없으면 그대로."""
    table = regions()
    if table is None or region is None:
        return list(saved)
    return [p for p in saved if table.place_region.get(p.place_id) == region]


def region_first(candidates: Sequence, region: Optional[str], pinned: Sequence[str] = ()) -> List:
    """검색으로 고른 곳(pinned, 1.6.7)을 맨 앞, 그다음 고른 지역 장소를 앞으로(같은 쪽끼리는 원래 순서). rank는 1부터 다시.
    고른 곳이 없고 지역 우선이 꺼졌거나 고른 지역이 없으면 그대로."""
    table = regions()
    if not pinned and (table is None or region is None):
        return list(candidates)
    inside = (lambda c: table.place_region.get(c.place_id) == region) if table is not None and region else (lambda c: True)
    ordered = sorted(candidates, key=lambda c: (c.place_id not in pinned, not inside(c)))
    return [c.model_copy(update={"rank": i}) for i, c in enumerate(ordered, 1)]


def notice(place_id: str, checks: Sequence, region: Optional[str]) -> Optional[str]:
    """먼 곳 안내 한 줄. 고른 지역 밖이거나 귀가 판정이 늦음이면 FAR_NOTICE, 아니면 None. 끄면 늘 None."""
    table = regions()
    if table is None:
        return None
    late = any(c.key == "return_by" and c.state == "violated" for c in checks)
    outside = region is not None and table.place_region.get(place_id) != region
    return FAR_NOTICE if late or outside else None


def dated(evidence: Optional[str], basis: datetime, eta: Optional[datetime] = None,
          slack_min: Optional[int] = None) -> Optional[str]:
    """귀가 판정 문장의 예상 귀가가 기준 날짜(basis, KST) 다음 날 이후면 시각 앞에 "다음 날"(이틀 뒤부터 "N일 뒤")을 붙인다.
    eta를 모르면(후보 판정) 같은 문장의 귀가 조건 시각 − slack_min으로 날짜를 안다. 끄거나 같은 날이면 그대로."""
    if not evidence or not enabled():
        return evidence
    match = _RETURN.search(evidence)
    if match is None:
        return evidence
    day = basis.astimezone(KST).date()
    if eta is None:
        if slack_min is None:
            return evidence
        by = datetime(day.year, day.month, day.day, int(match.group(3)), int(match.group(4)), tzinfo=KST)
        eta = by - timedelta(minutes=slack_min)
    days = (eta.astimezone(KST).date() - day).days
    if days <= 0:
        return evidence
    label = "다음 날" if days == 1 else "{}일 뒤".format(days)
    return evidence[:match.start()] + "예상 귀가 {} ".format(label) + evidence[match.start() + len("예상 귀가 "):]
