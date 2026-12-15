"""영상에서 찜한 장소를 파일에 남겨 서버를 다시 켜도 보관함에 보이게 합니다.

카카오의 주소·좌표는 저장하지 않습니다(R-11). 장소 ID와 영상에서 얻은 값만 남기고, 불러올 때 지도에서 다시 조회합니다.
시연용 찜과 부탁은 시나리오에 딸린 값이라 저장하지 않습니다.
"""
import asyncio
import json
import logging
import re
from pathlib import Path
from threading import Lock
from urllib.parse import quote

from .content_repository import write_json
from .providers import PlaceHit, Providers
from .video_places import maps_url, normalized

logger = logging.getLogger(__name__)
KAKAO_PLACE = re.compile(r"^https?://place\.map\.kakao\.com/(\d+)")
# 파일에 남기는 값. 여기 없는 값(지도에서 온 주소·좌표·링크)은 남기지 않습니다.
KEPT = ("id", "area", "region", "category", "evidence", "evidence_url", "source", "description", "image", "scenes",
        "verification_status", "confidence_level")


def kakao_id(place: dict) -> str | None:
    found = KAKAO_PLACE.match(place.get("address_source") or "")
    return place.get("place_id") or (found[1] if found else None)


def identity(item: dict) -> str:
    """같은 찜인지 가리는 값. 지도 장소면 장소 ID, 아니면 이름과 지역입니다."""
    place = item["video_place"]
    identifier = kakao_id(place)
    return f"kakao:{identifier}" if identifier else f"name:{normalized(item['title'])}|{normalized(place.get('area') or '')}"


def to_row(item: dict) -> dict:
    place = item["video_place"]
    identifier = kakao_id(place)
    kept = {key: place[key] for key in KEPT if key in place} | {"place_id": identifier}
    if not identifier:  # 지도가 아니라 영상 설명이나 웹에서 얻은 주소는 다시 조회할 수 없어 출처와 함께 남깁니다.
        kept |= {key: place.get(key) or "" for key in ("address", "address_source", "address_source_title")}
    return {"key": identity(item), "id": item["id"], "category": item["category"], "saved_by": item["saved_by"], "saved_at": item["saved_at"],
            "source": item["source"], "video_title": item["video_title"], "place": kept,
            # 지점을 골라 찜했으면 영상에서 읽은 이름으로 다시 찾고, 화면에는 고른 지점의 이름을 씁니다.
            "name": place.get("found_name") or item["title"], "branch": bool(place.get("found_name"))}


def to_item(row: dict, hit: PlaceHit | None) -> dict:
    place, name, identifier = row["place"], row["name"], row["place"]["place_id"]
    title = hit.name if hit and row["branch"] else name
    address = hit.address if hit else place.get("address") or ""
    page = f"https://place.map.kakao.com/{quote(identifier)}" if identifier else ""
    area = place.get("area") or ""
    return {"id": row["id"], "title": title, "category": row["category"], "kind": "place", "status": "pending", "saved_by": row["saved_by"],
            "owner": "family", "source": row["source"], "video_title": row["video_title"], "saved_at": row["saved_at"],
            "video_place": {
                **place, "name": title, "address": address, "latitude": hit.lat if hit else None, "longitude": hit.lng if hit else None,
                "address_source": page or place.get("address_source") or "",
                "address_source_title": "카카오맵" if page else place.get("address_source_title") or "",
                # 지도 조회에 실패해도 장소 ID로 정확한 지도 페이지를 열 수 있습니다.
                "map_url": page if page and not hit else maps_url(title, area, address),
                **({"found_name": name} if row["branch"] else {})}}


class Wishlist:
    def __init__(self, path: Path):
        self.path, self.lock = path, Lock()

    def rows(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))["places"]
        except FileNotFoundError:
            return []

    def change(self, edit) -> bool:
        """파일을 읽어 고친 뒤 저장합니다. 읽거나 쓰지 못하면 기존 파일을 그대로 두고 False를 돌려줍니다."""
        with self.lock:
            try:
                write_json(self.path, {"version": 1, "places": edit(self.rows())})
                return True
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logger.warning("Wishlist write failed: %s", type(exc).__name__)
                return False

    def add(self, item: dict) -> bool:
        row = to_row(item)
        return self.change(lambda rows: rows if any(old["key"] == row["key"] for old in rows) else [*rows, row])

    def update(self, item: dict) -> bool:
        row = to_row(item)
        return self.change(lambda rows: [row if old["key"] == row["key"] else old for old in rows])

    def remove(self, item: dict) -> bool:
        key = identity(item)
        return self.change(lambda rows: [row for row in rows if row["key"] != key])

    async def load(self, providers: Providers, resolver) -> list[dict]:
        """저장한 찜을 보관함 항목으로 되돌립니다. 지도가 응답하지 않아도 이름과 영상 장면은 보여 줍니다."""
        async def restore(row: dict) -> dict:
            identifier = row["place"]["place_id"]
            found = await resolver.options(providers, row["name"], row["place"].get("area") or "", identifier) if identifier else []
            return to_item(row, found[0] if found else None)

        try:
            return list(await asyncio.gather(*(restore(row) for row in self.rows())))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Wishlist read failed: %s", type(exc).__name__)
            return []
