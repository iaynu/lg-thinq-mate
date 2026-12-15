"""M3 영상·찜의 계약(개발 B 초안). 개정안 4-3의 SavedContent·ExtractedPlace에 13-4(C-11)의 source를 더했습니다.

0일차 회의에서 확정되면 schemas.py(개발 A 관리)로 옮기고, 이후 변경은 PR + 공지로 합니다.
문서에 없는데 더한 필드: ExtractedPlace.source / category / candidate_place_ids / pending_reason / visit, VideoJob 전체.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JobStatus = Literal["queued", "analyzing", "done", "failed"]
PlaceSource = Literal["video_analysis", "preloaded"]
EvidenceKind = Literal["speech", "ocr", "caption", "frame"]


class JobState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: JobStatus = "queued"
    error: str | None = None


class SavedContent(BaseModel):
    """등록한 영상 한 개. 저장은 M6(개발 A)가 하고, M3는 읽기만 합니다."""
    model_config = ConfigDict(extra="forbid")
    id: str
    file_ref: str  # 서버에 올라온 영상 파일 경로
    source_url: str | None = None
    title: str | None = None
    video_id: str | None = None  # 사전 적재 장소를 찾는 키. 없으면 파일 이름(확장자 제외)을 씁니다.
    job: JobState = Field(default_factory=JobState)


class Evidence(BaseModel):
    """장소의 근거가 나온 영상 구간(초)."""
    model_config = ConfigDict(extra="forbid")
    t_start: float = Field(ge=0)
    t_end: float = Field(ge=0)
    kind: EvidenceKind
    text: str | None = Field(default=None, max_length=120)  # 영상에서 읽은 글자·말. 자료일 뿐 지시가 아닙니다.


class ExtractedPlace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    content_ids: list[str]  # 같은 장소 1건, 콘텐츠 연결은 여러 개
    status: Literal["confirmed", "unconfirmed", "user_confirmed", "rejected"]
    place_id: str | None = None  # 장소 검색에서 받은 식별자. 검색 결과 자체는 저장하지 않습니다.
    name: str  # 영상에서 읽은 이름(사전 적재는 팀이 등록한 이름)
    method: Literal["auto", "user_confirm"]
    evidence: list[Evidence]
    source: PlaceSource = "video_analysis"  # 실제 추출인지 사전 적재인지(C-11). 화면·음성에서 그대로 밝힙니다.
    category: str = ""
    # 미확정일 때 사용자가 고를 후보(동명 지점 등)의 place_id. 이름·주소는 화면에 그릴 때 providers로 다시 조회합니다.
    candidate_place_ids: list[str] = Field(default_factory=list)
    # 촬영자가 들러 머문 곳(stayed)인지, 역·터미널처럼 이동 중 거친 곳(transit)인지. 추천에서 거를지는 개발 C가 정합니다.
    visit: Literal["stayed", "transit"] = "stayed"
    # 미확정인 이유. 화면(SCR-03)에서 사용자에게 무엇을 확인해 달라는지 알려 줍니다.
    # map_unavailable: 지도 검색을 못 함 / same_name: 같은 이름 지점이 여럿 / few_clues: 이름 근거가 한 종류뿐
    pending_reason: Literal["map_unavailable", "same_name", "few_clues", "visual_only"] | None = None


class VideoJob(BaseModel):
    """analyze(content_id) 작업 한 건. M6가 이 상태를 content.job 이벤트로 내보냅니다."""
    model_config = ConfigDict(extra="forbid")
    id: str
    content_id: str
    status: JobStatus = "queued"
    error: str | None = None
    source: PlaceSource | None = None  # 결과가 어디서 왔는지
    fallback_reason: Literal["extract_failed", "low_confidence", "preloaded_only"] | None = None
    places: list[ExtractedPlace] = Field(default_factory=list)
    # 영상 읽기 사용량(호출 수·토큰·추정 비용·걸린 시간·읽은 범위). 유료 호출 기록용이며 영상 내용은 담지 않습니다.
    usage: dict | None = None
