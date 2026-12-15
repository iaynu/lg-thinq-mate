"""관광공사 장소와 카카오 장소가 같은 곳인지 잇고, 추천 후보의 중복을 없앱니다.

이름이 정확히 같고 500m 안인 카카오 장소가 딱 하나일 때만 잇습니다. 카카오는 '두물머리'를 찾으면 '두물머리연핫도그'와
주차장도 함께 주기 때문에, 이름이 비슷한 정도로는 잇지 않고 unsure로 남깁니다.
한쪽에만 붙은 지역 이름과 본점 표시("양평 두물머리", "몽실식당 본점")는 같은 이름으로 봅니다. 순위는 매기지 않습니다(개발 C의 몫).
"""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..providers import Area, PlaceHit, Providers, TourPlace, distance_m
from ..video_places import normalized
from ..video_scene import names_match

SAME_SPOT_M = 500
SAME_DOOR_M = 100  # 이름이 달라도 검색에 나왔고 이만큼 가까우면 같은 곳일 수 있습니다(노문야영장·노문캠핑장).
SEARCH_M = 2000  # 넓은 관광지는 두 서비스의 좌표가 떨어져 있을 수 있어, 멀리 있는 같은 이름도 보고 unsure로 남깁니다.
FACILITY = ("주차장", "매표소", "충전소", "화장실", "정류장")


class Spot(BaseModel):
    """중복을 없앤 후보 한 곳. 카카오에도 있으면 place_id, 관광공사에도 있으면 tour가 있습니다."""
    model_config = ConfigDict(extra="forbid")
    name: str
    category: str
    address: str = ""
    lat: float
    lng: float
    place_id: str | None = None
    tour: TourPlace | None = None
    maybe_same: list[str] = Field(default_factory=list)  # 같은 곳일 수도 있는 카카오 place_id. 함께 추천하지 않는 것이 안전합니다.
    sources: list[Literal["kakao", "visitkorea"]]


def title(name: str) -> str:
    """'용문사(양평)' → '용문사'"""
    return " ".join(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", name).split())


def local_name(place: TourPlace) -> str:
    """'경기도 양평군 용문면 …' → '양평'. 주소가 없으면 빈 문자열입니다."""
    parts = place.address.split()
    return parts[1][:-1] if len(parts) > 1 and len(parts[1]) >= 3 and parts[1][-1] in "시군구" else ""


def bare(name: str, local: str) -> str:
    """괄호, 앞에 붙은 지역 이름, 뒤에 붙은 본점 표시를 뗀 이름. 떼고 나서 너무 짧으면('양평시장' → '시장') 그대로 둡니다."""
    text = title(name)
    if local:
        text = re.sub(rf"\s+({re.escape(local)})?(본점|점)$", "", text)
        rest = text.removeprefix(local)
        if len(normalized(rest)) >= 3:
            text = rest
    return normalized(text)


def is_facility(hit: PlaceHit) -> bool:
    return any(word in hit.name or word in hit.category for word in FACILITY)


def link(place: TourPlace, hits: list[PlaceHit]) -> TourPlace:
    """검색 결과와 대조해 이음 상태를 적은 새 값을 돌려줍니다."""
    hits = [hit for hit in hits if not is_facility(hit) and distance_m(place, hit) <= SEARCH_M]
    local = local_name(place)
    exact = ([hit for hit in hits if normalized(title(hit.name)) == normalized(title(place.name))]
             or [hit for hit in hits if bare(hit.name, local) == bare(place.name, local)])
    if len(exact) == 1 and distance_m(place, exact[0]) <= SAME_SPOT_M:
        return place.model_copy(update={"link": "linked", "place_id": exact[0].place_id, "maybe_place_ids": []})
    maybe = exact or [hit for hit in hits if names_match(title(place.name), title(hit.name)) or distance_m(place, hit) <= SAME_DOOR_M]
    return place.model_copy(update={"link": "unsure" if maybe else "none", "place_id": None,
                                    "maybe_place_ids": [hit.place_id for hit in maybe]})


async def find_link(place: TourPlace, providers: Providers) -> TourPlace:
    """카카오에서 한 번 검색해 잇습니다(장소 하나에 호출 1회). place_id만 남기고 검색 결과는 저장하지 않습니다."""
    return link(place, await providers.search_places(title(place.name), Area(lat=place.lat, lng=place.lng, radius_m=SEARCH_M)))


def merge(hits: list[PlaceHit], tour: list[TourPlace]) -> list[Spot]:
    """nearby() 결과와 tour() 결과를 합칩니다. 받은 순서 그대로, 카카오 장소가 먼저이고 관광공사에만 있는 곳이 뒤입니다."""
    spots: dict[str, Spot] = {}
    for hit in hits:
        spots.setdefault(hit.place_id, Spot(name=hit.name, category=hit.category, address=hit.address, lat=hit.lat, lng=hit.lng,
                                            place_id=hit.place_id, sources=["kakao"]))
    for place in tour:
        if place.link == "unchecked":  # 아직 잇지 않은 곳은 지금 받은 결과 안에서라도 대조합니다.
            place = link(place, hits)
        known = spots.get(place.place_id) if place.place_id else None
        if known:
            if known.tour is None:
                known.tour = place
                known.sources.append("visitkorea")
            continue
        spots[place.place_id or f"tour:{place.content_id}"] = Spot(
            name=place.name, category=place.kind, address=place.address, lat=place.lat, lng=place.lng, place_id=place.place_id, tour=place,
            maybe_same=place.maybe_place_ids, sources=["visitkorea"])
    return list(spots.values())
