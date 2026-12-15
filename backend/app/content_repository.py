"""콘텐츠 DB(사전 분석 모드). 영상, 장소, 영상 속 장면을 나눠 보관하고 검수된 장면만 장소 후보로 내줍니다.

파일은 두 개입니다.
- processed/content_index.json: 데이터 구축 스크립트가 만듭니다. AI가 찾은 구간은 여기서 항상 pending 또는 not_found입니다.
- processed/review.json: 사람의 검수 결과입니다. 인덱스를 다시 만들어도 지워지지 않고, 값이 있으면 인덱스보다 우선합니다.

실시간 분석 결과를 이 파일들에 쓰는 코드는 없습니다(검증되지 않은 결과가 DB를 바꾸지 않게 하기 위함).
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import sleep
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .config import Settings

TARGET_SEC = 15  # 대표 구간 목표 길이
MAX_SEC = 20  # '약 15초'로 볼 수 있는 최대 길이. 이보다 길면 검수를 통과시키지 않습니다.
ReviewStatus = Literal["pending", "verified", "rejected", "not_found"]


class ContentError(Exception):
    """콘텐츠 DB 파일을 읽거나 쓰지 못했습니다."""


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Dataset(Record):
    # csv: 팀 콘텐츠 CSV / sample: 기능 확인용 표본 / mock: 자동 테스트용 가짜 데이터
    kind: Literal["csv", "sample", "mock"]
    source: str = ""
    sha256: str = ""
    built_at: str = ""


class ContentVideo(Record):
    content_id: str
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")  # YouTube ID 또는 영상 파일 이름(확장자 제외)
    video_url: str | None = None
    video_title: str = ""
    duration_sec: float | None = Field(default=None, gt=0)
    source_type: Literal["youtube", "file"] = "youtube"
    file_path: str | None = None
    rights: str = ""  # 파일 영상의 사용·편집 권한 근거. 비어 있으면 클립을 만들지 않습니다.


class ContentPlace(Record):
    place_id: str
    place_name: str = Field(min_length=1)
    region: str = ""
    category: str = "장소"
    # 주소·좌표는 CSV에 있던 값만 넣습니다. 없으면 null이고, 화면에 낼 때 카카오에서 조회합니다(저장하지 않음).
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    kakao_place_id: str | None = None
    description: str = ""
    photo_url: str | None = None  # 관광지 참고 사진(영상 장면이 아님)
    photo_credit: str = ""


class ContentScene(Record):
    scene_id: str
    video_id: str
    place_id: str
    start_sec: float | None = None
    end_sec: float | None = None
    thumbnail_sec: float | None = None
    thumbnail_path: str | None = None
    clip_path: str | None = None
    visual_evidence: str = ""
    confidence_level: Literal["high", "medium", "low"] | None = None
    status: Literal["pending", "not_found"] = "pending"
    localized_by: str = ""  # 구간을 누가 정했는지(예: gemini-3.5-flash-lite, csv)


class ContentIndex(Record):
    schema_version: Literal[1] = 1
    dataset: Dataset
    videos: list[ContentVideo] = Field(default_factory=list)
    places: list[ContentPlace] = Field(default_factory=list)
    scenes: list[ContentScene] = Field(default_factory=list)


class SceneReview(Record):
    """사람이 남긴 검수 결과. 시각을 비워 두면 인덱스의 값을 그대로 씁니다."""
    status: ReviewStatus
    start_sec: float | None = None
    end_sec: float | None = None
    thumbnail_sec: float | None = None
    note: str = Field(default="", max_length=300)
    reviewed_at: str = ""


def scene_problems(start: float | None, end: float | None, thumbnail: float | None, duration: float | None) -> list[str]:
    """구간이 규칙에 맞는지. 비어 있으면 통과입니다."""
    if start is None or end is None:
        return ["시작·종료 시간이 없어요."]
    problems = []
    if start < 0:
        problems.append("시작 시간은 0초 이상이어야 해요.")
    if end <= start:
        problems.append("종료 시간은 시작 시간보다 커야 해요.")
    elif end - start > MAX_SEC:
        problems.append(f"대표 구간은 {MAX_SEC}초를 넘을 수 없어요.")
    if duration is not None and end > duration:
        problems.append("종료 시간이 영상 길이를 넘어요.")
    if thumbnail is None or not start <= thumbnail <= end:
        problems.append("대표 이미지 시간은 구간 안에 있어야 해요.")
    return problems


def representative_window(start: float, end: float, thumbnail: float | None, duration: float | None,
                          target: float = TARGET_SEC) -> tuple[float, float, float] | None:
    """장소가 보이는 구간에서 대표 구간(시작, 종료, 대표 이미지 시각)을 고릅니다.

    target보다 길면 대표 이미지를 가운데 두고 잘라 내고, 짧으면 실제로 보이는 만큼만 씁니다(없는 장면을 덧붙이지 않음).
    영상 밖에서 시작하거나 길이가 없는 구간은 None입니다."""
    if duration is not None:
        if start >= duration:
            return None
        end = min(end, duration)
    if start < 0 or end <= start:
        return None
    middle = thumbnail if thumbnail is not None and start <= thumbnail <= end else (start + end) / 2
    if end - start > target:
        start = min(max(middle - target / 2, start), end - target)
        end = start + target
    return round(start, 1), round(end, 1), round(min(max(middle, start), end), 1)


def write_json(path: Path, data):
    """임시 파일에 쓴 뒤 바꿔 넣습니다. 동기화 프로그램이 잠깐 잡고 있으면 몇 번 다시 시도합니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(draft, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            sleep(0.1)


class ContentRepository:
    def __init__(self, settings: Settings):
        self.root = settings.project_path(settings.content_db_dir)
        self.index_path = self.root / "processed" / "content_index.json"
        self.review_path = self.root / "processed" / "review.json"
        self._writing = Lock()
        self._stamp = None
        self._index: ContentIndex | None = None
        self._reviews: dict[str, SceneReview] = {}

    def _load(self):
        """파일이 바뀌었을 때만 다시 읽습니다. JSON을 직접 고쳐도 서버 재시작이 필요 없습니다."""
        stamp = tuple((path.stat().st_mtime_ns, path.stat().st_size) if path.exists() else None
                      for path in (self.index_path, self.review_path))
        if stamp == self._stamp:
            return
        try:
            index = ContentIndex.model_validate_json(self.index_path.read_text(encoding="utf-8-sig")) if stamp[0] else None
            rows = json.loads(self.review_path.read_text(encoding="utf-8-sig")) if stamp[1] else {}
            reviews = {key: SceneReview.model_validate(row) for key, row in rows.items()}
        except (OSError, ValidationError, ValueError, AttributeError) as exc:
            raise ContentError("콘텐츠 DB 파일을 읽지 못했어요. JSON 형식을 확인해 주세요.") from exc
        self._stamp, self._index, self._reviews = stamp, index, reviews

    @property
    def index(self) -> ContentIndex | None:
        self._load()
        return self._index

    @property
    def dataset_kind(self) -> str | None:
        return self.index.dataset.kind if self.index else None

    def video(self, video_id: str) -> ContentVideo | None:
        return next((row for row in self.index.videos if row.video_id == video_id), None) if self.index else None

    def by_content_id(self, content_id: str) -> ContentVideo | None:
        return next((row for row in self.index.videos if row.content_id == content_id), None) if self.index else None

    def scenes(self, video_id: str) -> list[dict]:
        """그 영상의 장면에 검수 결과를 얹은 값입니다. 검수를 통과했어도 시각이 규칙에 어긋나면 pending으로 되돌립니다."""
        video = self.video(video_id)
        if not video:
            return []
        rows = []
        for scene in self.index.scenes:
            if scene.video_id != video_id:
                continue
            row = scene.model_dump()
            review = self._reviews.get(scene.scene_id)
            if review:
                row["status"] = review.status
                for key in ("start_sec", "end_sec", "thumbnail_sec"):
                    if getattr(review, key) is not None:
                        row[key] = getattr(review, key)
            row["review_note"] = review.note if review else ""
            row["reviewed_at"] = review.reviewed_at if review else None
            row["problems"] = scene_problems(row["start_sec"], row["end_sec"], row["thumbnail_sec"], video.duration_sec)
            if row["status"] == "verified" and row["problems"]:
                row["status"] = "pending"
            timed = row["start_sec"] is not None and row["end_sec"] is not None
            row["duration_sec"] = round(row["end_sec"] - row["start_sec"], 1) if timed else None
            row["short_clip"] = timed and row["duration_sec"] < TARGET_SEC
            rows.append(row)
        return rows

    def places(self, video_id: str, *, verified_only: bool = True) -> list[tuple[ContentPlace, list[dict]]]:
        """영상 하나의 장소와 장면들(일대다). 기본은 검수를 통과한 장면만입니다."""
        grouped: dict[str, list[dict]] = {}
        for scene in self.scenes(video_id):
            if not verified_only or scene["status"] == "verified":
                grouped.setdefault(scene["place_id"], []).append(scene)
        by_id = {place.place_id: place for place in self.index.places} if self.index else {}
        found = [(by_id[place_id], scenes) for place_id, scenes in grouped.items() if place_id in by_id]
        if verified_only:
            for _, scenes in found:
                scenes.sort(key=lambda scene: scene["start_sec"])
            found.sort(key=lambda row: row[1][0]["start_sec"])
        return found

    def summary(self) -> list[dict]:
        rows = []
        for video in self.index.videos if self.index else []:
            scenes = self.scenes(video.video_id)
            rows.append({**video.model_dump(include={"content_id", "video_id", "video_url", "video_title", "duration_sec", "source_type"}),
                         "place_count": len({scene["place_id"] for scene in scenes}),
                         "scenes": {status: sum(scene["status"] == status for scene in scenes)
                                    for status in ("verified", "pending", "rejected", "not_found")}})
        return rows

    def review(self, scene_id: str, review: SceneReview) -> dict:
        """검수 결과를 저장하고 바뀐 장면을 돌려줍니다. 규칙에 어긋난 구간은 verified로 저장하지 않습니다."""
        scene = next((row for row in self.index.scenes if row.scene_id == scene_id), None) if self.index else None
        if not scene:
            raise KeyError(scene_id)
        if review.status == "verified":
            times = [getattr(review, key) if getattr(review, key) is not None else getattr(scene, key)
                     for key in ("start_sec", "end_sec", "thumbnail_sec")]
            problems = scene_problems(*times, self.video(scene.video_id).duration_sec)
            if problems:
                raise ValueError(" ".join(problems))
        stamped = review.model_copy(update={"reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        with self._writing:
            self._load()  # 그사이 파일을 직접 고쳤거나 다른 검수가 저장됐으면 그 위에 더합니다.
            rows = {key: row.model_dump() for key, row in self._reviews.items()} | {scene_id: stamped.model_dump()}
            try:
                write_json(self.review_path, rows)
            except OSError as exc:
                raise ContentError("검수 결과를 저장하지 못했어요. 잠시 후 다시 시도해 주세요.") from exc
        return next(row for row in self.scenes(scene.video_id) if row["scene_id"] == scene_id)

    def media(self, kind: Literal["clips", "thumbnails"], name: str) -> Path | None:
        """clips·thumbnails 폴더 안의 파일만 내줍니다."""
        folder = (self.root / kind).resolve()
        path = (folder / name).resolve()
        return path if path.parent == folder and path.is_file() else None
