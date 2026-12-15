"""'영상 속 장소 찾기'의 분석 방식을 고르고 공통 후보 모양으로 맞춥니다.

- live(기본): Gemini가 영상만 보고 장소를 찾고, 찾은 장소가 화면에 보이는 구간을 한 번 더 찾습니다.
  결과는 화면, 실험 로그, 분석 캐시에만 남고 콘텐츠 DB·보관함에는 쓰지 않습니다.
- precomputed: 검수를 통과한 콘텐츠 DB만 조회합니다. 영상 분석을 쓸 수 없을 때의 대비책이며 Gemini를 부르지 않습니다.
- hybrid: 검수된 장면이 있으면 DB, 없으면 live입니다.
- public_info: 기존 방식(공개 제목·설명·웹 정보 검색)입니다.

result_source에는 요청한 모드가 아니라 실제로 값을 가져온 곳을 적습니다.
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from time import perf_counter
from typing import Literal
from urllib.parse import quote

import httpx

from .config import Settings
from .content_repository import TARGET_SEC, ContentError, ContentPlace, ContentRepository, representative_window, write_json
from .providers import PlaceHit, ProviderError, Providers
from .scene_localizer import POLICY, LocalizeError, LocatedScene, localize
from .travel.extract import Candidate, Clue, ExtractError, GeminiFileExtractor
from .travel.video_job import in_region, match_score, one_spot, verify
from .video_places import VideoLookupError, fetch_metadata, locate_video, maps_url, normalized, youtube_url

logger = logging.getLogger(__name__)
Mode = Literal["precomputed", "live", "hybrid", "public_info"]
MAP_TIMEOUT_SEC = 3  # 지도가 느려도 카드는 바로 나와야 합니다.
CLUE_ORDER = ("ocr", "frame", "caption", "speech")  # 장소가 화면에 보일 가능성이 큰 근거 순
LIVE_POLICY = "live-v2"  # 분석 방법을 바꾸면 올려서 예전 캐시를 쓰지 않게 합니다.
CLUES_PER_PLACE = 3  # 장소마다 장면을 찾아볼 근거 시각 수
LEAD_IN_SEC = 3  # 짧은 장면을 늘릴 때 앞에 붙이는 최대 길이
MAX_CHOICES = 6  # 지점이 여럿일 때 고르게 할 최대 수
QUOTA_MESSAGE = "Gemini 사용량 한도에 도달했어요. 잠시 후 다시 시도해 주세요."


class PlaceResolver:
    """장소 이름을 카카오 장소와 맞춥니다. 결과는 파일에 저장하지 않고 이 프로세스의 메모리에만 둡니다."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.cache: dict[tuple, list[PlaceHit]] = {}

    async def find(self, providers: Providers, name: str, region: str = "", kakao_id: str | None = None) -> PlaceHit | None:
        """한 곳으로 좁혀질 때만 돌려줍니다. 여러 지점이거나 지도를 쓸 수 없으면 None입니다(좌표를 짐작하지 않음)."""
        good = await self.options(providers, name, region, kakao_id)
        return good[0] if good and one_spot(good) else None

    async def options(self, providers: Providers, name: str, region: str = "", kakao_id: str | None = None) -> list[PlaceHit]:
        """이름이 맞는 지도 장소들. 이름이 똑같은 곳이 있으면 그곳만, 없으면 이름을 품은 지점들을 돌려줍니다."""
        key = (normalized(name), normalized(region), kakao_id)
        if key in self.cache:
            return self.cache[key]
        try:
            hits = await asyncio.wait_for(providers.search_places(f"{region} {name}".strip()), MAP_TIMEOUT_SEC)
        except (ProviderError, TimeoutError) as exc:
            logger.info("Map lookup unavailable: %s", type(exc).__name__)
            return []
        if kakao_id:
            good = [hit for hit in hits if hit.place_id == kakao_id]
        else:
            good = [hit for hit in hits if match_score(name, hit.name) >= self.settings.video_auto_min_match]
            if region:
                good = [hit for hit in good if in_region(hit, region)]
            good = [hit for hit in good if normalized(hit.name) == normalized(name)] or good
        if good:
            self.cache[key] = good
        return good


def card(*, id: str, name: str, region: str, category: str, hit: PlaceHit | None, source: str, scenes: list[dict], video_url: str,
         evidence: str, status: str, **extra) -> dict:
    """세 모드가 함께 쓰는 장소 후보. 기존 VideoPlace의 값에 영상 장면과 이미지를 더한 모양입니다."""
    address = extra.pop("address", None) or (hit.address if hit else "")
    kakao = hit if hit and hit.provider == "kakao" else None
    start = scenes[0]["start_sec"] if scenes else None
    at = f"&t={int(start)}s" if start is not None and "youtube.com" in video_url else ""
    return {
        "id": id, "place_id": hit.place_id if hit else None, "name": name, "area": region, "category": category or "장소",
        "address": address, "latitude": hit.lat if hit else None, "longitude": hit.lng if hit else None,
        "address_source": f"https://place.map.kakao.com/{quote(kakao.place_id)}" if kakao else "",
        "address_source_title": "카카오맵" if kakao else "콘텐츠 DB" if address else "",
        "evidence": evidence, "source": source, "evidence_url": video_url + at, "map_url": maps_url(name, region, address),
        "verification_status": status, "scenes": scenes,
    } | extra


def image_of(place: ContentPlace, scene: dict, video_id: str, youtube: bool) -> dict | None:
    """실제 영상 프레임, 관광지 참고 사진, 영상 대표 이미지를 구분해서 알려 줍니다."""
    if scene["thumbnail_path"]:
        return {"kind": "video_frame", "url": f"/api/content/media/thumbnails/{quote(scene['thumbnail_path'])}", "credit": ""}
    if place.photo_url:
        return {"kind": "reference_photo", "url": place.photo_url, "credit": place.photo_credit}
    return video_image(video_id) if youtube else None


def video_image(video_id: str) -> dict:
    return {"kind": "video_thumbnail", "url": f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg", "credit": "YouTube"}


def scene_view(scene: dict) -> dict:
    return {key: scene[key] for key in ("scene_id", "start_sec", "end_sec", "duration_sec", "thumbnail_sec", "short_clip",
                                        "visual_evidence", "confidence_level")} | {
        "estimated": False, "clip_url": f"/api/content/media/clips/{quote(scene['clip_path'])}" if scene["clip_path"] else None}


def play_range(start: float, end: float, duration: float) -> tuple[float, float]:
    """짧은 장면을 보기 편하게 15초로 늘립니다. 간판이 보인 뒤 장소로 들어가는 일이 많아 뒤쪽을 더 길게 붙이고, 영상 밖으로는 나가지 않습니다."""
    missing = TARGET_SEC - (end - start)
    if missing <= 0:
        return start, end
    first = max(0.0, start - min(LEAD_IN_SEC, missing / 2))
    last = min(duration, first + TARGET_SEC)
    return round(max(0.0, last - TARGET_SEC), 1), round(last, 1)


def short_region(region: str) -> str:
    """지도 주소는 '대전 유성구'처럼 줄여 쓰므로 '대전광역시'와 '대전시'를 '대전'으로 맞춥니다."""
    return re.sub(r"(서울|부산|대구|인천|광주|대전|울산|세종)(특별자치시|광역시|특별시|시)", r"\1", region).strip()


def clue_rank(clue: Clue) -> tuple:
    return CLUE_ORDER.index(clue.kind), clue.t_start


def combine(first: dict, second: dict) -> dict:
    """1단계(읽은 범위·실패 구간)의 기록에 2단계의 호출·토큰·비용을 더합니다."""
    costs = (first["cost_usd"], second["cost_usd"])
    return {**first, **{key: first[key] + second[key] for key in ("calls", "input_tokens", "output_tokens")},
            "elapsed_sec": round(first["elapsed_sec"] + second["elapsed_sec"], 1),
            "cost_usd": None if None in costs else round(sum(costs), 6)}


class VideoAnalyzer:
    def __init__(self, settings: Settings, content: ContentRepository):
        self.settings, self.content, self.resolver = settings, content, PlaceResolver(settings)

    async def run(self, client: httpx.AsyncClient, video_id: str, mode: Mode, duration: float | None = None, refresh: bool = False) -> dict:
        started = perf_counter()
        try:
            if mode == "public_info":
                result = await locate_video(client, self.settings, video_id)
                result = {**result, "status": "ready" if result["candidates"] else "no_place", "result_source": "public_info",
                          "metrics": {"api_calls": None}}
            else:
                result = None if mode == "live" else await self.precomputed(client, video_id)
                if mode == "live" or (mode == "hybrid" and result["status"] != "ready"):
                    result = await self.live(client, video_id, duration, refresh)
        except ContentError as exc:
            raise VideoLookupError(str(exc)) from exc
        result["analysis_mode"] = mode
        result["metrics"]["latency_ms"] = round((perf_counter() - started) * 1000)
        return result

    async def precomputed(self, client: httpx.AsyncClient, video_id: str) -> dict:
        started = perf_counter()
        video = self.content.video(video_id)
        rows = self.content.places(video_id) if video else []
        waiting = sum(scene["status"] == "pending" for scene in self.content.scenes(video_id))
        lookup_ms = round((perf_counter() - started) * 1000, 2)
        kind = self.content.dataset_kind
        base = {"title": video.video_title if video else "", "candidates": [], "dataset": kind, "pending_scenes": waiting,
                "result_source": "mock" if kind == "mock" else "precomputed", "metrics": {"api_calls": 0, "db_lookup_ms": lookup_ms}}
        if not video:
            return {**base, "status": "not_registered", "message": "콘텐츠 DB에 등록되지 않은 영상이에요. 목록에서 영상을 고르거나 분석 방식을 바꿔 주세요."}
        if not rows:
            if waiting:
                return {**base, "status": "review_pending", "message": f"검수를 기다리는 장면이 {waiting}개 있어요. 검수를 마치면 장소 후보로 보여 드려요."}
            return {**base, "status": "no_place", "message": "이 영상에는 검수를 통과한 장소가 없어요."}

        providers = Providers(self.settings, client)
        hits = await asyncio.gather(*(self.resolver.find(providers, place.place_name, place.region, place.kakao_place_id)
                                      for place, _ in rows))
        youtube = video.source_type == "youtube"
        url = video.video_url or (youtube_url(video_id) if youtube else "")
        for (place, scenes), hit in zip(rows, hits):
            entry = card(id=place.place_id, name=place.place_name, region=place.region, category=place.category, hit=hit,
                         source="precomputed", scenes=[scene_view(scene) for scene in scenes], video_url=url,
                         evidence=scenes[0]["visual_evidence"] or place.place_name, status="verified", address=place.address,
                         description=place.description, image=image_of(place, scenes[0], video_id, youtube))
            if place.latitude is not None and place.longitude is not None:
                entry |= {"latitude": place.latitude, "longitude": place.longitude}
            base["candidates"].append(entry)
        return {**base, "status": "ready"}

    @property
    def cache_path(self):
        return self.settings.project_path(self.settings.experiment_log_dir) / "live_cache.json"

    def cache_key(self, video_id: str) -> str:
        settings = self.settings
        return "|".join(map(str, (video_id, settings.gilmok_gemini_model, LIVE_POLICY, POLICY, settings.video_fps, settings.video_chunk_sec, settings.video_max_sec)))

    def cached(self) -> dict:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    async def read_video(self, client: httpx.AsyncClient, video_id: str, duration: float | None) -> dict:
        """1단계: 장소 이름을 알려 주지 않고 영상에서 장소를 찾습니다(Blind Place Extraction)."""
        if not self.settings.gemini_configured:
            raise VideoLookupError("영상을 분석하려면 서버에 GEMINI_API_KEY가 필요해요.")
        if not duration:
            # 길이를 모르면 영상 전체를 한 번에 읽게 되어 비용 상한을 지킬 수 없습니다.
            raise VideoLookupError("영상 길이를 확인하지 못해 분석을 시작하지 않았어요. 영상이 재생되는지 확인한 뒤 다시 시도해 주세요.")
        try:
            reading, metadata = await asyncio.gather(
                GeminiFileExtractor(self.settings, client).read_uri(youtube_url(video_id), None, duration),
                fetch_metadata(client, self.settings, video_id))
        except ExtractError as exc:
            self.log({"video_id": video_id, "status": "error", "error": str(exc.__cause__ or exc)})
            raise VideoLookupError(QUOTA_MESSAGE if "(429)" in str(exc.__cause__ or "") else
                                   "Gemini가 영상을 읽지 못했어요. 공개 영상인지 확인하고 다시 시도해 주세요.") from exc
        return {"video_id": video_id, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "title": metadata["title"],
                "duration_sec": duration, "usage": reading.usage, "scenes": None,
                "candidates": [row.model_copy(update={"region": short_region(row.region)}) for row in reading.candidates]}

    async def locate(self, client: httpx.AsyncClient, reading: dict, rows: list[Candidate]) -> dict | None:
        """2단계: 1단계에서 스스로 찾고 지도에서 확인한 장소가 화면에 보이는 구간을, 근거가 나온 시각 주변에서 찾습니다.

        실패해도 장소는 보여 주고, scenes를 비워 두어 다음에 이 단계만 다시 합니다.
        """
        if not rows:
            reading["scenes"] = {}
            return None
        times = [[clue.t_start for clue in sorted(row.clues, key=clue_rank)[:CLUES_PER_PLACE]] for row in rows]
        try:
            result = await localize(client, self.settings, youtube_url(reading["video_id"]), reading["duration_sec"],
                                    [{"name": row.name, "region": row.region, "category": row.category} for row in rows], times)
        except LocalizeError as exc:
            self.log({"video_id": reading["video_id"], "status": "localize_error", "error": str(exc)})
            return None
        reading["scenes"] = {row.name: [scene for scene in scenes if scene.found] for row, scenes in zip(rows, result.scenes)}
        return result.usage

    async def match(self, providers: Providers, row: Candidate, video_id: str) -> dict | None:
        """지도 대조. 이름이 똑같고 영상의 지역 안에 한 곳뿐이면, 비슷한 이름의 부속 시설(주차장 등)이 있어도 그곳으로 봅니다.
        지점이 여럿이면 짐작하지 않고 choices로 내어 사용자가 고르게 합니다."""
        place = await verify(row, video_id, providers, self.settings)
        if not place:
            return None
        options = []
        if place.pending_reason != "map_unavailable":
            options = await self.resolver.options(providers, row.name, row.region, place.place_id)
        hit = options[0] if options and one_spot(options) else None
        if place.status == "confirmed" or (place.pending_reason == "same_name" and hit and row.region):
            return {"hit": hit, "status": "verified", "reason": None, "choices": []}
        if place.pending_reason == "same_name":
            return {"hit": None, "status": "ambiguous", "reason": "same_name", "choices": [
                {"place_id": item.place_id, "name": item.name, "address": item.address, "latitude": item.lat, "longitude": item.lng,
                 "map_url": maps_url(item.name, "", item.address)} for item in options[:MAX_CHOICES]]}
        return {"hit": hit, "status": "candidate", "reason": place.pending_reason, "choices": []}

    async def live(self, client: httpx.AsyncClient, video_id: str, duration: float | None, refresh: bool = False) -> dict:
        """영상만 보고 장소와 구간을 찾습니다. 콘텐츠 DB의 장소 이름은 쓰지 않습니다.

        유료 호출 결과(모델이 읽은 값)만 캐시하고, 지도 정보는 저장하지 않고 매번 다시 조회합니다.
        """
        saved = None if refresh else self.cached().get(self.cache_key(video_id))
        calls, scene_usage = 0, None
        if saved:
            scenes = saved["scenes"]
            reading = {**saved, "candidates": [Candidate(**row) for row in saved["candidates"]],
                       "scenes": None if scenes is None else {name: [LocatedScene(**scene) for scene in rows] for name, rows in scenes.items()}}
        else:
            video = self.content.video(video_id)
            reading = await self.read_video(client, video_id, (video.duration_sec if video else None) or duration)
            calls = reading["usage"]["calls"]
        providers = Providers(self.settings, client)
        matches = await asyncio.gather(*(self.match(providers, row, video_id) for row in reading["candidates"]))
        kept, seen = [], set()
        for row, matched in zip(reading["candidates"], matches):
            # '두물머리'와 '양수리 두물머리'처럼 지도에서 같은 곳이면 하나만 보여 줍니다.
            hit = matched and matched["hit"]
            if matched and (not hit or hit.place_id not in seen):
                kept.append((row, matched))
                seen |= {hit.place_id} if hit else set()
        if reading["scenes"] is None:
            scene_usage = await self.locate(client, reading, [row for row, _ in kept])
            complete = reading["scenes"] is not None and not (scene_usage and scene_usage["failed_parts"])
            if scene_usage:
                calls += scene_usage["calls"]
                reading["usage"] = combine(reading["usage"], scene_usage)
            # 1단계를 다 읽었으면 남깁니다. 2단계가 덜 끝났으면 장면은 비워 두고 다음에 그 단계만 다시 합니다.
            if not reading["usage"]["failed_parts"]:
                self.save(reading if complete else {**reading, "scenes": None})
            reading["scenes"] = reading["scenes"] or {}
            self.log({"video_id": video_id, "status": "ready" if kept else "no_place", "usage": reading["usage"], "scene_usage": scene_usage,
                      "extracted": [{**row.model_dump(), "result": matched["status"] if matched else "dropped"}
                                    for row, matched in zip(reading["candidates"], matches)],
                      "scenes": {name: [scene.model_dump() for scene in rows] for name, rows in reading["scenes"].items()}})
        else:
            complete = True
        usage = reading["usage"]
        candidates = [self.live_card(index, row, matched, reading) for index, (row, matched) in enumerate(kept)]
        candidates.sort(key=lambda entry: entry["scenes"][0]["start_sec"] if entry["scenes"] else float("inf"))
        return {
            "title": reading["title"], "candidates": candidates, "status": "ready" if candidates else "no_place",
            "result_source": "live_ai", "dataset": None, "pending_scenes": 0,
            **({} if candidates else {"message": "영상에서 지도로 확인되는 장소를 찾지 못했어요."}),
            "metrics": {"api_calls": calls, "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
                        "estimated_cost_usd": usage["cost_usd"], "model": usage["model"], "covered_sec": usage["covered_sec"],
                        "duration_sec": reading["duration_sec"], "failed_parts": usage["failed_parts"], "scenes_incomplete": not complete,
                        "dropped": sum(matched is None for matched in matches),
                        "dropped_names": [row.name for row, matched in zip(reading["candidates"], matches) if matched is None],
                        "analyzed_at": reading["at"], "cached": calls == 0},
        }

    def save(self, reading: dict):
        row = {**reading, "candidates": [item.model_dump() for item in reading["candidates"]],
               "scenes": None if reading["scenes"] is None else
               {name: [scene.model_dump() for scene in scenes] for name, scenes in reading["scenes"].items()}}
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.cache_path, {**self.cached(), self.cache_key(reading["video_id"]): row})
        except (OSError, ContentError) as exc:
            logger.warning("Live cache write failed: %s", type(exc).__name__)

    @staticmethod
    def live_card(index: int, row: Candidate, matched: dict, reading: dict) -> dict:
        video_id, duration = reading["video_id"], reading["duration_sec"]
        clue = min(row.clues, key=clue_rank)
        located = reading["scenes"].get(row.name) or []
        located = [scene for scene in located if scene.confidence_level != "low"] or located
        windows = [(scene.start_sec, scene.end_sec, scene.thumbnail_sec, scene.visual_evidence, scene.confidence_level) for scene in located]
        if not windows:
            # 화면에 보이는 구간을 못 찾았으면 근거가 나온 순간부터 15초를 냅니다. 장소가 보인다는 뜻이 아니므로 estimated로 표시합니다.
            window = representative_window(clue.t_start, max(clue.t_end, clue.t_start + 15), clue.t_start, duration)
            windows = [(*window, clue.text, None)] if window else []
        scenes = []
        for seen_from, seen_to, thumbnail, text, level in windows:
            start, end = play_range(seen_from, seen_to, duration)
            if any(scene["start_sec"] <= seen_from and seen_to <= scene["end_sec"] for scene in scenes):
                continue  # 늘린 앞 장면에 이미 들어 있는 장면
            scenes.append({"scene_id": f"live-{index}-{len(scenes)}", "start_sec": start, "end_sec": end, "duration_sec": round(end - start, 1),
                           "thumbnail_sec": thumbnail, "short_clip": seen_to - seen_from < TARGET_SEC, "visual_evidence": text,
                           "confidence_level": level, "estimated": not located, "clip_url": None,
                           # 재생 구간을 늘려도 장소가 실제로 보이는 시각은 그대로 알려 줍니다.
                           **({"visible_start_sec": seen_from, "visible_end_sec": seen_to} if located else {})})
        evidence = (scenes[0]["visual_evidence"] if scenes else "") or clue.text or row.name
        return card(id=f"live-{index}", name=row.name, region=row.region, category=row.category, hit=matched["hit"], source="live_ai", scenes=scenes,
                    video_url=youtube_url(video_id), evidence=evidence, status=matched["status"], description="",
                    image=video_image(video_id), pending_reason=matched["reason"], choices=matched["choices"])

    def log(self, entry: dict):
        """실제 Gemini를 부른 분석만 남기는 실험 로그입니다. 로그를 못 써도 화면 결과는 그대로 냅니다."""
        path = self.settings.project_path(self.settings.experiment_log_dir) / "live_runs.jsonl"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "result_source": "live_ai",
                                       "experiment": "blind_extraction_then_localization", **entry}, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("Experiment log write failed: %s", type(exc).__name__)
