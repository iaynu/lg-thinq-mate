"""회차별 현재 장면 분석 진입점. HTTP와 (3단계의) 음성 도구가 같은 서비스를 씁니다.

답하는 순서입니다.
- timeline: 영상을 열 때 만들어 둔 장소 타임라인에서 질문 시점을 찾습니다. 모델을 다시 부르지 않아 바로 답합니다.
- current_frame: 타임라인이 아직 없거나 그 장면이 불확실하면 브라우저가 보낸 화면 프레임을 읽습니다.
- current_scene: 화면 프레임도 없으면 YouTube 영상 구간을 Gemini로 읽습니다.
"""
import asyncio
import base64
import logging
from hashlib import sha256
from time import monotonic
from uuid import uuid4

import httpx
from pydantic import ValidationError

from .config import Settings
from .frame_scene import frame_result, read_frames, verify
from .geolocate import GEO_POLICY, locate_visually
from .video_places import fetch_metadata, normalized
from .video_scene import CACHE_BUCKET_SEC, CACHE_TTL_SEC, POLICY_VERSION, SceneError, analyze_scene, chapter_at, overall_status, youtube_url
from .video_timeline import TIMELINE_POLICY, Found, Timelines, lookup, timeline_result

logger = logging.getLogger(__name__)


def trail_entry(result: dict) -> str | None:
    top = next(iter(result.get("candidates") or []), None)
    if not top or top["presence"] != "shown" or top["verification_status"] not in {"verified", "candidate"}:
        return None
    if top.get("source") == "visual_inference":
        return None  # 풍경으로 추정한 곳은 다음 장면 분석의 참고 정보(앞서 찾은 곳)로 넘기지 않습니다.
    minutes, rest = divmod(int(result["target_timestamp_sec"]), 60)
    where = top.get("address") or top.get("region") or ""
    return f"{top['name']}({where + ', ' if where else ''}{minutes}:{rest:02d})"


class SceneService:
    def __init__(self, settings: Settings, slots: asyncio.Semaphore):
        self.settings = settings
        self.slots = slots
        self.cache: dict[tuple, tuple[float, dict]] = {}
        self.running: dict[str, int] = {}
        self.metadata: dict[str, dict] = {}
        self.tasks: set[asyncio.Task] = set()
        self.timelines = Timelines(settings)
        # 영상별로 이미 지도·웹으로 확인한 장소. 같은 곳을 다시 물을 때 확인을 반복하지 않습니다.
        self.checked: dict[tuple, dict] = {}

    async def context(self, client: httpx.AsyncClient, video_id: str, target: float, title: str) -> dict:
        """영상 제목과 그 시점의 챕터. 지역을 좁히는 참고 자료이며 장소 근거로는 쓰지 않습니다."""
        info = self.metadata.get(video_id)
        if info is None and (self.settings.youtube_api_key.get_secret_value().strip() or not title):
            # 설명란 챕터는 YouTube Data API 키가 있을 때만 읽을 수 있습니다. 제목은 플레이어가 이미 알려 줍니다.
            try:
                info = await fetch_metadata(client, self.settings, video_id)
            except Exception:  # 참고 정보일 뿐이므로 실패해도 분석은 계속합니다.
                logger.info("Video metadata for scene context unavailable")
                info = {}
            self.metadata[video_id] = info
            while len(self.metadata) > 64:
                self.metadata.pop(next(iter(self.metadata)))
        info = info or {}
        return {key: value for key, value in {
            "title": (info.get("title") or title)[:200],
            "chapter": chapter_at(info.get("description", ""), target),
        }.items() if value}

    def verifier(self) -> str:
        if self.settings.kakao_rest_api_key.get_secret_value().strip():
            return "kakao"
        return "web_search" if self.settings.api_key_configured else "none"

    def key(self, video_id: str, target: float, mode: str = "current_scene", frames: list[tuple[float, bytes]] | None = None) -> tuple:
        settings = self.settings
        geo = (GEO_POLICY, settings.geo_model, settings.gilmok_geo_window_sec, settings.gilmok_geo_fps) if self.geo_on else ()
        if mode == "current_frame":
            # 같은 재생 시각이어도 캡처한 화면이 다를 수 있으므로 보낸 화면 내용까지 키에 넣습니다.
            digest = sha256(b"".join(data for _, data in frames or [])).hexdigest()[:16]
            return (video_id, mode, int(target // CACHE_BUCKET_SEC), digest, POLICY_VERSION, settings.gilmok_gemini_model,
                    settings.gilmok_analysis_model, self.verifier(), *geo)
        return (video_id, mode, int(target // CACHE_BUCKET_SEC), POLICY_VERSION, settings.gilmok_gemini_model,
                settings.gilmok_scene_windows_sec, settings.gilmok_scene_fps, settings.gilmok_scene_max_calls, *geo)

    @property
    def geo_on(self) -> bool:
        return self.settings.gilmok_geo_enabled and self.settings.gemini_configured

    async def add_geo(self, client: httpx.AsyncClient, video_id: str, target: float, frames: list[tuple[float, bytes]] | None,
                      context: dict, result: dict) -> dict:
        """글자 근거로 지금 화면의 장소를 못 찾았을 때만, 같은 장면을 풍경·건물·지형으로 한 번 더 읽어 위치를 추론합니다.
        추론에 실패해도 먼저 만든 답은 그대로 돌려줍니다."""
        if not self.geo_on or result.get("status") == "error" or any(row["presence"] == "shown" for row in result["candidates"]):
            return result
        settings = self.settings
        if frames:
            media = []
            for time_sec, data in frames:
                media += [{"text": f"영상 {time_sec:g}초 화면"},
                          {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(data).decode()}}]
        else:
            start = max(0.0, target - settings.gilmok_geo_window_sec)
            end = max(target, start + 3)
            media = [{"fileData": {"fileUri": youtube_url(video_id), "mimeType": "video/mp4"},
                      "videoMetadata": {"startOffset": f"{start:g}s", "endOffset": f"{end:g}s", "fps": settings.gilmok_geo_fps}}]
        try:
            geo = await locate_visually(client, settings, video_id, media, context, target)
        except (httpx.HTTPError, ValidationError, ValueError, KeyError, TypeError, IndexError, StopIteration) as error:
            code = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else type(error).__name__
            logger.info("Visual geolocation failed: %s", code)
            return {**result, "geo": {"state": "failed"}}
        metrics, used = dict(result.get("metrics") or {}), geo["usage"]
        for name in ("api_calls", "input_tokens", "output_tokens"):
            if metrics.get(name) is not None and used[name] is not None:
                metrics[name] = metrics[name] + used[name]
        cost = metrics.get("estimated_cost_usd")
        metrics["estimated_cost_usd"] = None if cost is None or used["estimated_cost_usd"] is None else round(cost + used["estimated_cost_usd"], 6)
        metrics.update({"geo_model": used["model"], "geo_policy": used["policy_version"]})
        found = geo["candidates"]
        merged = {**result, "metrics": metrics, "geo": {"state": "done", "country": geo["country"], "found": len(found)},
                  "observations": result.get("observations") or geo["observations"],
                  "scene_summary": result.get("scene_summary") or geo["scene_summary"]}
        if found:
            # 풍경 추정을 앞에 두고, 말·자막으로만 언급된 곳이나 앞 장면의 곳은 참고로 뒤에 남깁니다.
            merged.update({"status": "ready", "verification_status": "candidate", "inference": "visual",
                           "candidates": (found + result["candidates"])[:4], "message": geo["message"],
                           "geo_observations": geo["observations"]})
        elif result["status"] == "no_place":
            merged["message"] = geo["message"]
        return merged

    def remember(self, room, result: dict):
        entry = trail_entry(result)
        if entry:
            trail = room.scene_trail.setdefault(result["video_id"], [])
            if entry not in trail:
                trail.append(entry)
                del trail[:-8]

    def store(self, key: tuple, result: dict):
        self.cache[key] = (monotonic(), result)
        while len(self.cache) > 64:
            self.cache.pop(next(iter(self.cache)))

    async def analyze(self, room, round_id: str, snapshot: dict, question: str, client: httpx.AsyncClient,
                      frames: list[tuple[float, bytes]] | None = None) -> dict:
        """room은 DemoRoom입니다. 영상 ID와 시각은 서버가 보관한 재생 스냅샷에서만 가져옵니다."""
        if room.round_id != round_id:
            raise SceneError(409, "새 시연 회차가 시작됐어요. 현재 화면을 확인해 주세요.")
        mode = "current_frame" if frames else "current_scene"
        video_id, target = snapshot["video_id"], float(snapshot["current_time_sec"])
        found = lookup(self.timelines.get(video_id), target)
        # 타임라인이 그 장면을 확실히 알면 바로 답합니다. 불확실하고 화면이 있으면 화면을 읽습니다.
        # 화면이 없어도 타임라인에 이름 있는 장소가 없는 장면(자막·간판 없음)이면 영상을 다시 읽고 풍경으로 위치를 추론합니다.
        named = found is not None and bool(found.rows) and found.named[0]
        if found is not None and (found.confident or (not frames and (named or not self.geo_on))):
            return self.from_timeline(room, round_id, snapshot, question, found, client)
        if mode == "current_scene" and not self.settings.gemini_configured:
            raise SceneError(503, "현재 장면을 분석하려면 서버에 GEMINI_API_KEY가 필요해요.")
        if mode == "current_frame" and not (self.settings.gemini_configured or self.settings.api_key_configured):
            raise SceneError(503, "화면을 분석하려면 서버에 GEMINI_API_KEY 또는 OPENAI_API_KEY가 필요해요.")
        key = self.key(video_id, target, mode, frames)
        current = room.scene_analysis
        if current and current["status"] == "processing" and room.scene_key == key:
            raise SceneError(409, "이 장면을 확인하고 있어요. 결과를 기다려 주세요.")

        base = {"id": uuid4().hex, "analysis_mode": mode, "video_id": video_id, "url": youtube_url(video_id),
                "title": snapshot.get("title", ""), "target_timestamp_sec": round(target, 1), "question": question,
                "snapshot_id": snapshot.get("id"), "snapshot_reason": snapshot.get("reason")}
        cached = self.cache.get(key)
        if cached and monotonic() - cached[0] < CACHE_TTL_SEC:
            # 같은 장면을 다시 물으면 모델을 다시 부르지 않습니다. 후보 ID는 저장 중복 검사를 위해 그대로 둡니다.
            result = {**cached[1], **base, "target_timestamp_sec": cached[1]["target_timestamp_sec"]}
            result["metrics"] = {**result["metrics"], "cache_hit": True, "latency_ms": 0, "api_calls": 0}
            room.scene_seq += 1
            room.scene_key = key
            room.scene_analysis = result
            room.emit()
            return result
        if self.running.get(room.id, 0) >= 2 or self.slots.locked():
            raise SceneError(429, "영상 분석이 사용 중이에요. 잠시 후 다시 시도해 주세요.")

        # 뒤에 온 요청이 항상 이깁니다. 늦게 끝난 이전 분석은 화면 상태를 덮어쓰지 못합니다.
        room.scene_seq += 1
        sequence = room.scene_seq
        room.scene_key = key
        room.scene_analysis = {**base, "status": "processing", "verification_status": "unknown", "candidates": []}
        room.emit()
        self.running[room.id] = self.running.get(room.id, 0) + 1
        result = {**base, "status": "error", "verification_status": "error", "candidates": [],
                  "message": "영상 장면 분석이 종료됐어요. 다시 시도해 주세요."}
        pending = None
        try:
            async with self.slots:
                context = await self.context(client, video_id, target, snapshot.get("title", ""))
                if room.scene_trail.get(video_id):
                    context["trail"] = list(room.scene_trail[video_id])
                if frames:
                    read = await read_frames(client, self.settings, video_id, frames, target, question, context)
                    result = {**base, **frame_result(video_id, target, question, context, frames, read, self.settings,
                                                     self.verifier())}
                    if result["verification"]["state"] == "pending":
                        pending = read["graded"]
                    else:
                        result = await self.add_geo(client, video_id, target, frames, context, result)
                        self.store(key, result)
                else:
                    found = await analyze_scene(client, self.settings, video_id, target, question, context)
                    result = await self.add_geo(client, video_id, target, None, context, {**base, **found})
                    # 위쪽 서비스 장애로 중간에 끊긴 결과는 다음 질문에서 다시 읽습니다.
                    if not found["partial"]:
                        self.store(key, result)
        except SceneError as error:
            result = {**result, "message": error.detail}
        finally:
            count = self.running.get(room.id, 1) - 1
            if count > 0:
                self.running[room.id] = count
            else:
                self.running.pop(room.id, None)
            # 취소로 끝나도 '확인 중' 상태가 화면에 남지 않게 합니다.
            if room.round_id == round_id and room.scene_seq == sequence:
                room.scene_analysis = result
                if not pending:
                    self.remember(room, result)
                room.emit()
        if room.round_id != round_id or room.scene_seq != sequence:
            return {**result, "superseded": True}
        if pending:
            # 화면에서 읽은 내용은 먼저 보여 주고, 지도·웹 확인은 이어서 반영합니다.
            task = asyncio.create_task(self.confirm(room, round_id, sequence, key, result, pending, client))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        return result

    def from_timeline(self, room, round_id: str, snapshot: dict, question: str, found: Found, client: httpx.AsyncClient) -> dict:
        video_id, target = snapshot["video_id"], float(snapshot["current_time_sec"])
        verifier = self.verifier()
        context = {"title": snapshot.get("title", "")[:200]} if snapshot.get("title") else {}
        result = {"id": uuid4().hex, "title": snapshot.get("title", ""), "snapshot_id": snapshot.get("id"),
                  "snapshot_reason": snapshot.get("reason"),
                  **timeline_result(video_id, target, question, context, found, verifier)}
        # 이미 확인한 곳이면 그 결과를 다시 씁니다. 확인됨 여부는 이번 장면의 근거 수준으로 다시 정합니다.
        for index, (candidate, row) in enumerate(zip(result["candidates"], found.rows)):
            known = self.checked.get((video_id, normalized(candidate["name"]), verifier))
            if known and candidate["map_match"] == "pending":
                result["candidates"][index] = self.reuse(candidate, row, known)
        if result["candidates"] and result["candidates"][0]["map_match"] != "pending":
            result["verification"] = {**result["verification"], "state": "done"}
            for candidate in result["candidates"]:
                if candidate["map_match"] == "pending":
                    candidate["map_match"] = "unavailable"
        result["verification_status"] = overall_status(result["candidates"])
        if result["verification_status"] == "verified":
            result["message"] = None
        room.scene_seq += 1
        sequence = room.scene_seq
        key = (video_id, "timeline", int(target // CACHE_BUCKET_SEC), TIMELINE_POLICY)
        room.scene_key = key
        room.scene_analysis = result
        pending = result["verification"]["state"] == "pending"
        if not pending:
            self.remember(room, result)
        room.emit()
        if pending:
            task = asyncio.create_task(self.confirm(room, round_id, sequence, key, result, found.rows, client))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        return result

    @staticmethod
    def reuse(candidate: dict, row, known: dict) -> dict:
        fields = ("address", "address_source", "address_source_title", "region", "area", "latitude", "longitude",
                  "place_id", "map_match", "verification_sources", "check_note", "map_url", "name")
        reused = {**candidate, **{name: known[name] for name in fields if name in known}}
        match = reused["map_match"]
        verified = row.level == "strong" and row.recent and match == "matched" and bool(reused.get("address_source"))
        reused["verification_status"] = "ambiguous" if match == "multiple" else "verified" if verified else "candidate"
        reused["confidence_level"] = "high" if verified else candidate["confidence_level"]
        return reused

    async def confirm(self, room, round_id: str, sequence: int, key: tuple, result: dict, rows, client: httpx.AsyncClient):
        context = result.get("context") or {}
        try:
            checked = await verify(client, self.settings, result, rows, result["video_id"], context)
        except Exception:  # 확인에 실패해도 먼저 보낸 답은 그대로 둡니다.
            logger.exception("Scene place check failed")
            checked = {**result, "verification": {**result["verification"], "state": "done"},
                       "candidates": [{**row, "map_match": "unavailable"} for row in result["candidates"]]}
        self.store(key, checked)
        method = checked["verification"]["method"]
        for row, candidate in zip(rows, checked["candidates"]):
            if candidate["map_match"] in {"matched", "multiple", "none"}:
                for name in {row.guess.name, candidate["name"]}:
                    self.checked[(checked["video_id"], normalized(name), method)] = candidate
        while len(self.checked) > 256:
            self.checked.pop(next(iter(self.checked)))
        if room.round_id == round_id and room.scene_seq == sequence:
            room.scene_analysis = checked
            self.remember(room, checked)
            room.emit()
