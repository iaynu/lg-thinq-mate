"""장소 검색(계약 1.6.7 GET /v1/places/search, places216 실사용 4단계, 개발 A). 읽기만 한다.

지금 서버가 읽는 지역 파일(TRAVEL_FIXTURE, places216이면 216곳 전체) 안에서 찾는다. 외부 API는 부르지 않는다.
지역 파일에 검색 전용 보조 카탈로그(search_catalog, 예: spec의 places216.json)가 있으면 그 장소도 찾는다.
본 파일과 place_id나 이름이 같거나 같은 곳으로 적어 둔(search_catalog_same) 보조 장소는 빼고 본 파일의 것을 낸다
(travel/providers/fixture.py skips_catalog_place, 담기와 같은 규칙).
- q가 지역 이름(provenance.region)과 같으면 그 지역 장소 전부(찜 먼저, 지역 안 순서).
- 아니면 이름·업종·태그·주소·지역에 q가 든 장소. 이름이 q로 시작하는 곳, 찜, 이름 순.
카드 모양은 추천 후보와 같은 PlaceSummary(travel/bridge.py _summary)에 사진 파일·찜·담을 수 있는지를 더한다.
"""

from functools import lru_cache
from typing import List, Tuple

import schemas as s
from travel.bridge import _summary
from travel.engine.schemas import PlaceInfo
from travel.providers import fixture_name
from travel.providers.fixture import catalog_same, load_fixture, search_catalog, skips_catalog_place

DEFAULT_LIMIT = 20
MAX_LIMIT = 50


@lru_cache(maxsize=None)
def _table(name: str) -> Tuple[Tuple[dict, PlaceInfo], ...]:
    data = load_fixture(name)
    rows = tuple((p, PlaceInfo(**p)) for p in data["places"])
    catalog = search_catalog(data, name)
    if not catalog:
        return rows
    ids = {info.place_id for _, info in rows}
    names = {info.name for _, info in rows if info.name}
    same = catalog_same(data, name)
    extra = tuple((p, info) for p, info in ((p, PlaceInfo(**p)) for p in load_fixture(catalog)["places"])
                  if not skips_catalog_place(info, ids, names, same))
    return rows + extra


@lru_cache(maxsize=None)
def _saved(name: str) -> frozenset:
    return frozenset(load_fixture(name)["saved"])


def _photo(raw: dict) -> str | None:
    """올린 사진 파일 이름(web/demo/assets/places 아래). 지역 파일에 올렸다고 적힌 것만. 없으면 None."""
    prov = raw.get("provenance") or {}
    file = prov.get("photo_file")
    photo = prov.get("photo")
    if not file or (isinstance(photo, dict) and not str(photo.get("status", "")).startswith("올림")):
        return None
    return file


def _text(raw: dict, info: PlaceInfo) -> str:
    prov = raw.get("provenance") or {}
    return " ".join(filter(None, [info.name, info.category, *info.tags, prov.get("address"), prov.get("region")]))


def search(q: str, limit: int = DEFAULT_LIMIT) -> s.PlaceSearchResult:
    name = fixture_name()
    table, saved = _table(name), _saved(name)
    query = q.strip()
    folded = query.casefold()
    region = [(raw, info) for raw, info in table if (raw.get("provenance") or {}).get("region") == query]
    if region:
        rows = sorted(region, key=lambda x: (x[1].place_id not in saved,
                                             (x[0].get("provenance") or {}).get("region_order", 99), x[1].place_id))
    else:
        rows = [(raw, info) for raw, info in table if folded in _text(raw, info).casefold()]
        rows.sort(key=lambda x: (not (x[1].name or "").casefold().startswith(folded), x[1].place_id not in saved,
                                 x[1].name or "", x[1].place_id))
    hits: List[s.PlaceSearchHit] = [
        s.PlaceSearchHit(place_id=info.place_id, place=_summary(info), photo=_photo(raw),
                         saved=info.place_id in saved, addable=info.location is not None)
        for raw, info in rows[:limit]]
    return s.PlaceSearchResult(query=query, hits=hits)
