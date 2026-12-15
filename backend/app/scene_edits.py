"""AI가 찾은 장면을 사용자가 고치거나 뺀 기록(live 분석 전용).

AI의 원본 분석(live_cache.json)과 검수용 콘텐츠 DB는 바꾸지 않고, 사용자의 수정만 따로 남겨 화면에 낼 때 덧씌웁니다.
그래서 언제든 되돌릴 수 있고, 다시 분석해 AI의 시각이 조금 달라져도 같은 장면이면 수정이 그대로 적용됩니다.
"""
import json
import logging
from copy import deepcopy
from pathlib import Path
from threading import Lock
from typing import Literal

from .content_repository import MAX_SEC, TARGET_SEC, write_json
from .video_places import normalized

logger = logging.getLogger(__name__)
Operation = Literal["fix", "remove", "hide", "restore"]
MIN_SEC = 3  # 이보다 짧으면 무엇이 나왔는지 알아보기 어렵습니다.
SAME_SCENE = 0.5  # 짧은 쪽의 절반 이상이 겹치면 같은 장면으로 봅니다.
MAX_FIXED = 6  # 한 장소에 직접 정할 수 있는 장면 수
EDITED_EVIDENCE = "사용자가 직접 정한 장면"


class EditError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류입니다."""


def same_scene(scene: dict, window: list[float]) -> bool:
    start, end = window
    shared = min(scene["end_sec"], end) - max(scene["start_sec"], start)
    return shared > 0 and shared >= SAME_SCENE * min(scene["end_sec"] - scene["start_sec"], end - start)


def find(rows: list[dict], place: dict) -> dict | None:
    """같은 장소의 수정 기록. 지도의 장소 ID가 같으면 이름을 조금 다르게 읽었어도 같은 곳입니다."""
    identifier = place.get("place_id")
    return next((row for row in rows if identifier and row["place_id"] == identifier), None) or next(
        (row for row in rows if row["name"] == normalized(place["name"]) and not (identifier and row["place_id"])), None)


def overlay(place: dict, row: dict) -> dict:
    """AI 후보 하나에 수정 기록을 덧씌운 후보."""
    scenes = [{"scene_id": f"{place['id']}-fixed-{index}", "start_sec": start, "end_sec": end, "duration_sec": round(end - start, 1),
               "thumbnail_sec": start, "short_clip": end - start < TARGET_SEC, "visual_evidence": "", "confidence_level": None,
               "estimated": False, "edited": True, "clip_url": None} for index, (start, end) in enumerate(row["fixed"])]
    scenes += [scene for scene in place["scenes"] if not any(same_scene(scene, window) for window in row["removed"])]
    if not scenes:
        return {**place, "scenes": [], "edited": True, "evidence_url": place["evidence_url"].split("&t=")[0]}
    first = scenes[0]
    return {**place, "scenes": scenes, "edited": True,
            "evidence": EDITED_EVIDENCE if first.get("edited") else first["visual_evidence"] or place["evidence"],
            "evidence_url": f"{place['evidence_url'].split('&t=')[0]}&t={int(first['start_sec'])}s"}


class SceneEdits:
    def __init__(self, path: Path):
        self.path, self.lock = path, Lock()

    def read(self) -> dict[str, list[dict]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))["videos"]
        except FileNotFoundError:
            return {}

    def apply(self, video_id: str, places: list[dict]) -> dict:
        """AI가 찾은 후보에 수정을 반영합니다. 고칠 때 카드가 자리를 옮기지 않게 순서는 그대로 둡니다. 뺀 장소는 되돌릴 수 있게 hidden_places로 따로 알려 줍니다."""
        try:
            rows = self.read().get(video_id, [])
            shown, hidden = [], []
            for place in places:
                row = find(rows, place)
                if row and row["hidden"]:
                    hidden.append({"id": place["id"], "name": place["name"]})
                else:
                    shown.append(overlay(place, row) if row else place)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Scene edits read failed: %s", type(exc).__name__)
            return {"candidates": places, "hidden_places": []}
        return {"candidates": shown, "hidden_places": hidden}

    def change(self, video_id: str, place: dict, operation: Operation, *, scene_id: str | None = None,
               window: tuple[float, float] | None = None, duration: float | None = None):
        """수정 하나를 파일에 남깁니다. place는 수정 전의 AI 후보입니다. 파일을 쓰지 못하면 OSError를 올립니다."""
        with self.lock:
            videos = deepcopy(self.read())
            rows = videos.setdefault(video_id, [])
            row = find(rows, place)
            if operation == "restore":
                rows[:] = [other for other in rows if other is not row]
            else:
                if row is None:
                    row = {"name": normalized(place["name"]), "place_id": place.get("place_id"), "hidden": False, "removed": [], "fixed": []}
                    rows.append(row)
                if operation == "hide":
                    row["hidden"] = True
                else:
                    self.edit_scene(row, overlay(place, row), operation, scene_id, window, duration)
            if not rows:
                del videos[video_id]
            write_json(self.path, {"version": 1, "videos": videos})

    @staticmethod
    def edit_scene(row: dict, shown: dict, operation: Operation, scene_id: str | None, window: tuple[float, float] | None,
                   duration: float | None):
        scene = next((scene for scene in shown["scenes"] if scene["scene_id"] == scene_id), None)
        if scene is None and (scene_id or operation == "remove"):
            raise EditError("고칠 장면을 찾지 못했어요. 화면을 새로 고친 뒤 다시 시도해 주세요.")
        fixed = None
        if operation == "fix":
            fixed = checked(window, duration)
        old = [scene["start_sec"], scene["end_sec"]] if scene else None
        if scene and scene.get("edited"):
            at = row["fixed"].index(old)
            row["fixed"][at:at + 1] = [fixed] if fixed else []
            return
        if fixed:
            if len(row["fixed"]) >= MAX_FIXED:
                raise EditError(f"한 장소에 직접 정할 수 있는 장면은 {MAX_FIXED}개까지예요.")
            if fixed not in row["fixed"]:
                row["fixed"].append(fixed)
        if old:
            row["removed"].append(old)


def checked(window: tuple[float, float] | None, duration: float | None) -> list[float]:
    if window is None:
        raise EditError("장면의 시작과 끝 시간을 입력해 주세요.")
    start, end = (round(value, 1) for value in window)
    if end <= start:
        raise EditError("끝 시간은 시작 시간보다 뒤여야 해요.")
    if duration is not None and end > duration:
        raise EditError("끝 시간이 영상 길이를 넘어요.")
    if not MIN_SEC <= round(end - start, 1) <= MAX_SEC:
        raise EditError(f"장면은 {MIN_SEC}초에서 {MAX_SEC}초 사이로 정해 주세요.")
    return [start, end]
