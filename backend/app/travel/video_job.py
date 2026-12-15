"""M3 영상·찜: analyze(content_id) 비동기 작업 → ExtractedPlace[].

"후보 → 검증 → 확정" 3단입니다(개정안 5장).
1. 후보: Extractor가 영상에서 장소 이름과 근거 구간을 읽습니다.
2. 검증: providers.search_places로 장소 검색 결과와 대조합니다.
3. 확정: 검색에서 한 곳으로 좁혀지고, 서로 다른 종류의 글자·말 근거가 기준 개수 이상일 때만 자동 확정합니다.
   나머지(동명 지점, 근거 부족)는 미확정으로 남겨 사용자가 확인합니다. 오확정 1건이 경로 오류로 이어지므로 정밀도가 먼저입니다.

추출이 실패하거나 확정된 곳이 하나도 없으면 같은 video_id의 사전 적재 장소로 대체하고 source를 preloaded로 표기합니다(C-11).

하지 않는 것: 추천 순위, 경로·시간 계산(개발 C), 저장(개발 A의 M6). M4를 직접 부르지 않습니다.
"""
import asyncio
import logging
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable
from uuid import uuid4

from ..config import Settings
from ..providers import Area, PlaceHit, PreloadedPlace, ProviderError, Providers, distance_m
from ..video_places import normalized
from ..video_scene import core_name, names_match
from .extract import VISUAL_MIN_CONFIDENCE, Candidate, ExtractError, Extractor, Reading
from .schemas import Evidence, ExtractedPlace, SavedContent, VideoJob

logger = logging.getLogger(__name__)
TEXT_KINDS = {"speech", "ocr", "caption"}


def match_score(name: str, hit_name: str) -> float:
    """영상에서 읽은 이름과 검색 결과 이름이 얼마나 같은지(0~1)."""
    mine, theirs = core_name(name), normalized(hit_name)
    if not mine or not theirs:
        return 0.0
    ratio = SequenceMatcher(None, mine, theirs).ratio()
    # '두물머리카페'와 '두물머리카페 본점'처럼 한쪽이 다른 쪽을 품으면 같은 상호로 봅니다. 지점이 여럿이면 뒤에서 미확정이 됩니다.
    return max(ratio, 0.9) if mine in theirs else ratio


def independent_clues(candidate: Candidate) -> int:
    """이름이 실제로 적히거나 들린 근거의 종류 수(간판·자막·말). 같은 종류가 여러 번 나와도 1로 셉니다."""
    return len({clue.kind for clue in candidate.clues if clue.kind in TEXT_KINDS and names_match(candidate.name, clue.text)})


def in_region(hit: PlaceHit, region: str) -> bool:
    address = normalized(hit.address)
    return any(len(part) >= 2 and part in address for part in map(normalized, region.split()))


async def verify(candidate: Candidate, content_id: str, providers: Providers, settings: Settings,
                 area: Area | None = None) -> ExtractedPlace | None:
    """후보 하나를 검증해 확정·미확정을 정합니다. 버릴 후보면 None입니다."""
    clues = independent_clues(candidate)
    # 글자·말 근거가 없어도 장면 모습만으로 추론한 곳은 사용자 확인 후보로 남깁니다(자동 확정 안 함).
    visual = clues == 0 and candidate.inferred and candidate.confidence >= VISUAL_MIN_CONFIDENCE
    if clues == 0 and not visual:
        return None  # 글자·말 근거가 이름과 맞지 않는 후보는 찜에 넣지 않습니다.
    evidence = [Evidence(t_start=clue.t_start, t_end=max(clue.t_end, clue.t_start), kind=clue.kind, text=clue.text or None)
                for clue in candidate.clues]
    place = ExtractedPlace(id=uuid4().hex, content_ids=[content_id], status="unconfirmed", name=candidate.name,
                           method="user_confirm", evidence=evidence, category=candidate.category, visit=candidate.visit)
    queries = [f"{candidate.region} {candidate.name}".strip()]
    if candidate.region:
        queries.append(candidate.name)  # 모델이 짐작한 지역이 틀렸을 수 있어 이름만으로 한 번 더 찾습니다.
    good = []
    try:
        for query in queries:
            hits = await providers.search_places(query, area)
            good = [hit for hit in hits if match_score(candidate.name, hit.name) >= settings.video_auto_min_match]
            if good:
                break
    except ProviderError as exc:
        logger.info("Place search unavailable during verification: %s", type(exc).__name__)
        place.pending_reason = "map_unavailable"
        return place  # 검색을 못 했으면 확정하지 않고 사용자 확인으로 남깁니다.
    if not good:
        return None  # 검색은 됐는데 같은 이름이 없으면 잘못 읽은 이름으로 보고 버립니다.
    if len(good) > 1 and candidate.region:
        narrowed = [hit for hit in good if in_region(hit, candidate.region)]
        good = narrowed or good  # 영상의 지역 밖 결과는 뺍니다. 지역이 틀렸으면(남는 게 없으면) 그대로 둡니다.
    if visual:
        # 풍경 추론은 모델이 짐작한 지역 안에서 지도에 있을 때만 남기고, 항상 사용자 확인으로 둡니다.
        good = [hit for hit in good if not candidate.region or in_region(hit, candidate.region)]
        if not good:
            return None
        place.candidate_place_ids, place.pending_reason = [hit.place_id for hit in good[:3]], "visual_only"
        return place
    place.candidate_place_ids = [hit.place_id for hit in good[:3]]
    single = len(good) == 1 or one_spot(good)
    # 영상에서 말한 지역이 지도 주소와 맞으면 이름과 별개인 근거 하나로 셉니다(실제 브이로그는 자막 하나로 장소를 알리는 일이 많음).
    region_agrees = bool(candidate.region) and in_region(good[0], candidate.region)
    if single and clues + region_agrees >= settings.video_auto_min_clues:
        place.status, place.method, place.place_id, place.candidate_place_ids = "confirmed", "auto", good[0].place_id, []
    else:
        place.pending_reason = "few_clues" if single else "same_name"
    return place


def one_spot(hits: list[PlaceHit], within_m: float = 500) -> bool:
    """이름이 맞는 결과가 모두 한 자리에 모여 있는지(예: '천안역 1호선'과 '천안역 장항선'). 떨어진 지점이면 다른 곳입니다."""
    first = hits[0]
    return all(distance_m(first, hit) <= within_m for hit in hits[1:])


def from_preloaded(row: PreloadedPlace, content_id: str) -> ExtractedPlace:
    return ExtractedPlace(id=uuid4().hex, content_ids=[content_id], status="confirmed", place_id=row.place_id, name=row.name,
                          method="auto", source="preloaded", category=row.category,
                          evidence=[Evidence(t_start=row.t_start, t_end=max(row.t_end, row.t_start), kind="frame")])


def confirm(place: ExtractedPlace, place_id: str) -> ExtractedPlace:
    """미확정 장소를 사용자가 확인했을 때(POST /v1/places/{id}/confirm에서 M6가 부릅니다)."""
    if place.candidate_place_ids and place_id not in place.candidate_place_ids:
        raise ValueError("후보에 없는 place_id입니다.")
    return place.model_copy(update={"status": "user_confirmed", "method": "user_confirm", "place_id": place_id,
                                    "candidate_place_ids": [], "pending_reason": None})


def reject(place: ExtractedPlace) -> ExtractedPlace:
    return place.model_copy(update={"status": "rejected", "candidate_place_ids": [], "pending_reason": None})


def merge_places(saved: list[ExtractedPlace], new: list[ExtractedPlace]) -> list[ExtractedPlace]:
    """찜 목록에 새 영상의 결과를 합칩니다(M6가 저장 전에 부릅니다). 같은 장소는 1건으로 두고 영상 연결과 근거만 늘립니다.
    같은지 판단은 place_id로만 합니다. place_id가 없는 미확정 장소는 영상마다 따로 남겨 사용자가 각각 확인합니다."""
    merged = [place.model_copy(deep=True) for place in saved]
    by_id = {place.place_id: place for place in merged if place.place_id and place.status != "rejected"}
    for place in new:
        kept = by_id.get(place.place_id) if place.place_id else None
        if kept is None:
            merged.append(place)
            if place.place_id and place.status != "rejected":
                by_id[place.place_id] = place
            continue
        kept.content_ids += [content for content in place.content_ids if content not in kept.content_ids]
        kept.evidence += place.evidence
        if kept.source == "preloaded" and place.source == "video_analysis":
            kept.source = "video_analysis"  # 실제로 찾아낸 근거가 생기면 그쪽을 출처로 밝힙니다.
    return merged


class VideoJobs:
    """영상 분석 작업을 돌리고 상태를 알려 줍니다. 결과 저장은 on_update를 받은 M6가 합니다."""

    def __init__(self, settings: Settings, providers: Providers, extractor: Extractor,
                 contents: Callable[[str], SavedContent | None], on_update: Callable[[VideoJob], None] | None = None,
                 area: Area | None = None):
        self.settings, self.providers, self.extractor = settings, providers, extractor
        self.contents, self.on_update, self.area = contents, on_update, area
        self.jobs: dict[str, VideoJob] = {}
        self.tasks: dict[str, asyncio.Task] = {}

    def submit(self, content_id: str) -> VideoJob:
        """작업을 등록하고 바로 돌아옵니다. 진행 상태는 on_update와 get()으로 봅니다."""
        job = VideoJob(id=uuid4().hex, content_id=content_id)
        self.jobs[job.id] = job
        self.tasks[job.id] = asyncio.create_task(self.run(job))
        self.notify(job)
        return job

    def get(self, job_id: str) -> VideoJob | None:
        return self.jobs.get(job_id)

    async def analyze(self, content_id: str) -> list[ExtractedPlace]:
        """공개 인터페이스. 작업이 끝날 때까지 기다려 장소 목록을 돌려줍니다. 실패한 작업은 빈 목록이고 사유는 job.error에 있습니다."""
        job = self.submit(content_id)
        await self.tasks[job.id]
        return job.places

    def notify(self, job: VideoJob):
        if self.on_update:
            self.on_update(job.model_copy(deep=True))

    async def run(self, job: VideoJob):
        try:
            await self.work(job)
        except Exception:  # 작업 하나가 죽어도 서버와 다른 작업은 계속 돕니다.
            logger.exception("Video job crashed")
            job.status, job.error = "failed", "영상 분석 중 오류가 났습니다."
        finally:
            self.tasks.pop(job.id, None)
        self.notify(job)

    async def work(self, job: VideoJob):
        content = self.contents(job.content_id)
        if not content:
            job.status, job.error = "failed", "등록된 영상을 찾지 못했습니다."
            return
        job.status = "analyzing"
        self.notify(job)
        video_id = content.video_id or Path(content.file_ref).stem
        places, reason = [], None
        if self.settings.video_preloaded_only:
            reason = "preloaded_only"  # 시연 조작판의 '사전 적재만 사용' 스위치
        else:
            try:
                result = await self.extractor.read(content.file_ref)
                candidates = result.candidates if isinstance(result, Reading) else result
                job.usage = result.usage if isinstance(result, Reading) else None
                checked = await asyncio.gather(*(verify(candidate, content.id, self.providers, self.settings, self.area)
                                                 for candidate in candidates))
                places = self.dedupe([place for place in checked if place])
                if not any(place.status == "confirmed" for place in places):
                    reason = "low_confidence"
            except ExtractError as exc:
                reason, job.error = "extract_failed", str(exc)
        if reason:
            rows = self.providers.preloaded(video_id)
            if rows:
                job.places, job.source, job.fallback_reason, job.error = [from_preloaded(row, content.id) for row in rows], "preloaded", reason, None
                job.status = "done"
                return
            if reason != "low_confidence":
                job.status, job.error = "failed", job.error or "이 영상에 미리 등록된 장소가 없습니다."
                return
        job.places, job.source, job.status = places, "video_analysis", "done"

    @staticmethod
    def dedupe(places: list[ExtractedPlace]) -> list[ExtractedPlace]:
        kept: dict[str, ExtractedPlace] = {}
        for place in places:
            key = place.place_id or normalized(place.name)
            if key in kept:
                kept[key].evidence += place.evidence
            else:
                kept[key] = place
        return list(kept.values())
