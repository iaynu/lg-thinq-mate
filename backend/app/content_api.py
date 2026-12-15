"""콘텐츠 DB 조회와 검수 API. 영상 분석은 기존 /api/gilmok/sessions/{id}/video-analysis를 그대로 씁니다."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from .config import Settings
from .content_repository import ContentError, ContentRepository, SceneReview
from .wake import LOOPBACK

Seconds = Annotated[float, Field(ge=0, le=86_400)]


class ReviewRequest(BaseModel):
    scene_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    status: Literal["pending", "verified", "rejected", "not_found"]
    start_sec: Seconds | None = None
    end_sec: Seconds | None = None
    thumbnail_sec: Seconds | None = None
    note: Annotated[str, StringConstraints(max_length=300, strip_whitespace=True)] = ""


def build_content_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["Content DB"])
    content = ContentRepository(settings)

    def guard(request: Request):
        if not request.client or request.client.host not in LOOPBACK:
            raise HTTPException(403, "콘텐츠 DB는 로컬에서 열어 주세요.")

    def listing(video_id: str, include: str) -> dict:
        video = content.video(video_id)
        if not video:
            raise HTTPException(404, "콘텐츠 DB에 등록되지 않은 영상이에요.")
        places = [{**place.model_dump(), "scenes": scenes} for place, scenes in content.places(video_id, verified_only=include == "verified")]
        return {"video": video.model_dump(exclude={"file_path"}), "dataset": content.dataset_kind, "places": places}

    @router.get("/content/videos")
    def videos(request: Request):
        guard(request)
        try:
            return {"mode": settings.video_analysis_mode, "live_available": settings.gemini_configured,
                    "dataset": content.dataset_kind, "videos": content.summary()}
        except ContentError as exc:
            raise HTTPException(500, str(exc)) from exc

    @router.get("/content/{video_id}/places")
    def places(video_id: str, request: Request, include: Literal["verified", "all"] = "verified"):
        guard(request)
        try:
            return listing(video_id, include)
        except ContentError as exc:
            raise HTTPException(500, str(exc)) from exc

    @router.get("/content/{video_id}/places/{place_id}")
    def place(video_id: str, place_id: str, request: Request, include: Literal["verified", "all"] = "verified"):
        guard(request)
        try:
            found = next((row for row in listing(video_id, include)["places"] if row["place_id"] == place_id), None)
        except ContentError as exc:
            raise HTTPException(500, str(exc)) from exc
        if not found:
            raise HTTPException(404, "이 영상에서 해당 장소를 찾지 못했어요.")
        return found

    @router.get("/content/media/{kind}/{name}")
    def media(kind: Literal["clips", "thumbnails"], name: str, request: Request):
        guard(request)
        path = content.media(kind, name)
        if not path:
            raise HTTPException(404, "파일을 찾지 못했어요.")
        return FileResponse(path)

    @router.post("/video/review")
    def review(payload: ReviewRequest, request: Request):
        guard(request)
        try:
            return content.review(payload.scene_id, SceneReview(**payload.model_dump(exclude={"scene_id"})))
        except KeyError as exc:
            raise HTTPException(404, "검수할 장면을 찾지 못했어요.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ContentError as exc:
            raise HTTPException(500, str(exc)) from exc

    return router
