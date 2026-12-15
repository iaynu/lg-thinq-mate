"""콘텐츠 인덱스를 만드는 데 쓰는 공통 처리: 예상 비용, 구간 탐색 캐시, 실패 기록, 인덱스 합치기."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .config import Settings
from .content_repository import ContentIndex, ContentPlace, ContentRepository, ContentScene, ContentVideo, write_json
from .scene_localizer import MAX_PLACES, POLICY, LocalizeError, Localization, LocatedScene, localize
from .video_scene import PRICES

# 저해상도 1fps 기준 초당 입력 토큰(공식 문서의 약 100토큰). 실제 값은 호출 뒤 usage로 기록합니다.
TOKENS_PER_SEC = 100


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def estimate_cost(settings: Settings, durations: list[float], requests_per_video: int = 1) -> float | None:
    price = PRICES.get(settings.gilmok_gemini_model)
    if not price:
        return None
    seconds = sum(min(value, settings.video_max_sec) for value in durations) * requests_per_video
    parts = sum(max(1, round(min(value, settings.video_max_sec) / settings.video_chunk_sec)) for value in durations) * requests_per_video
    return round((seconds * TOKENS_PER_SEC * price[0] + parts * 600 * price[1]) / 1_000_000, 4)


class LocalizationCache:
    """같은 영상·장소·모델·지시문이면 다시 부르지 않습니다. 실패는 캐시하지 않고 따로 기록합니다."""

    def __init__(self, folder: Path):
        self.path, self.failures = folder / "localization_cache.json", folder / "failures.jsonl"
        self.rows = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    @staticmethod
    def key(settings: Settings, video: ContentVideo, places: list[dict]) -> str:
        source = json.dumps([POLICY, settings.gilmok_gemini_model, settings.video_fps, settings.video_chunk_sec, settings.video_max_sec,
                             video.video_id, video.duration_sec, places], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(source.encode()).hexdigest()[:24]

    async def localize(self, client: httpx.AsyncClient, settings: Settings, video: ContentVideo, places: list[dict],
                       refresh: bool = False) -> tuple[Localization, bool]:
        """(결과, 캐시에서 가져왔는지)"""
        key = self.key(settings, video, places)
        if key in self.rows and not refresh:
            row = self.rows[key]
            return Localization([[LocatedScene(**scene) for scene in scenes] for scenes in row["scenes"]], row["usage"]), True
        try:
            result = await localize(client, settings, video.video_url, video.duration_sec, places)
        except LocalizeError as exc:
            self.fail(video.video_id, [place["name"] for place in places], str(exc))
            raise
        if result.usage["failed_parts"]:
            self.fail(video.video_id, [place["name"] for place in places], f"구간 {result.usage['failed_parts']}개를 읽지 못함")
            return result, False  # 일부만 읽은 결과는 다음에 다시 시도하도록 캐시하지 않습니다.
        self.rows[key] = {"video_id": video.video_id, "at": now(), "usage": result.usage,
                          "scenes": [[scene.model_dump() for scene in scenes] for scenes in result.scenes]}
        write_json(self.path, self.rows)
        return result, False

    def fail(self, video_id: str, places: list[str], reason: str):
        self.failures.parent.mkdir(parents=True, exist_ok=True)
        with self.failures.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"at": now(), "video_id": video_id, "places": places, "reason": reason}, ensure_ascii=False) + "\n")


def batches(places: list[ContentPlace]) -> list[list[ContentPlace]]:
    return [places[start:start + MAX_PLACES] for start in range(0, len(places), MAX_PLACES)]


def question(places: list[ContentPlace]) -> list[dict]:
    return [{"name": place.place_name, "region": place.region, "category": place.category} for place in places]


def to_scenes(video: ContentVideo, places: list[ContentPlace], result: Localization) -> list[ContentScene]:
    """탐색 결과를 검수 대기 장면으로 바꿉니다. 못 찾은 장소는 시각 없이 not_found로 남깁니다."""
    rows = []
    for place, scenes in zip(places, result.scenes):
        for scene in scenes:
            prefix = f"scene_{video.video_id}_{place.place_id[6:]}"
            if not scene.found:
                rows.append(ContentScene(scene_id=f"{prefix}_none", video_id=video.video_id, place_id=place.place_id, status="not_found",
                                         visual_evidence=scene.visual_evidence or scene.problem, localized_by=result.usage["model"]))
                continue
            rows.append(ContentScene(
                scene_id=f"{prefix}_{int(scene.start_sec)}", video_id=video.video_id, place_id=place.place_id, start_sec=scene.start_sec,
                end_sec=scene.end_sec, thumbnail_sec=scene.thumbnail_sec, visual_evidence=scene.visual_evidence,
                confidence_level=scene.confidence_level, localized_by=result.usage["model"]))
    return rows


def merge_index(repository: ContentRepository, fresh: ContentIndex) -> ContentIndex:
    """같은 원본에서 만든 인덱스면 이번에 처리한 영상만 바꿉니다. 사람이 검수한 장면은 새 결과로 바꾸거나 지우지 않습니다."""
    old = repository.index
    if not old or (old.dataset.kind, old.dataset.source) != (fresh.dataset.kind, fresh.dataset.source):
        return fresh
    done = {video.video_id for video in fresh.videos}
    reviewed = set(repository._reviews)
    kept = [scene for scene in old.scenes if scene.video_id not in done or scene.scene_id in reviewed]
    ids = {scene.scene_id for scene in kept}
    places = {place.place_id: place for place in old.places} | {place.place_id: place for place in fresh.places}
    scenes = kept + [scene for scene in fresh.scenes if scene.scene_id not in ids]
    used = {scene.place_id for scene in scenes}
    return ContentIndex(dataset=fresh.dataset, videos=[video for video in old.videos if video.video_id not in done] + fresh.videos,
                        places=[place for key, place in places.items() if key in used], scenes=scenes)
