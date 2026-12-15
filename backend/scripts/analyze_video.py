"""영상 한 개를 실제로 분석합니다(S3 실험용). backend 폴더에서 실행합니다. Gemini 유료 호출이 일어납니다.

    ..\\.venv\\Scripts\\python.exe scripts\\analyze_video.py videos\\yangpyeong_01.mp4
    ..\\.venv\\Scripts\\python.exe scripts\\analyze_video.py videos\\long.mp4 --max-sec 600     # 앞 10분만(비용 상한)
    ..\\.venv\\Scripts\\python.exe scripts\\analyze_video.py --youtube https://www.youtube.com/watch?v=ID --duration 31:31 --max-sec 600

- 파일: Gemini Files API에 올려 읽고, 다 읽으면 올린 파일을 지웁니다.
- --youtube는 시연 영상 파일이 없을 때 정확도만 보려는 실험용입니다. 영상을 내려받지 않고 Gemini가 공개 영상 주소를 직접 읽습니다.
  제품 경로(VideoJobs + 파일 업로드)에는 쓰지 않습니다(R-06).
- 장소 확정은 카카오 장소 검색이 있어야 합니다. KAKAO_REST_API_KEY가 없으면 모두 '미확정(지도 검색 불가)'으로 나옵니다.
- 결과는 화면에만 출력하고 파일로 남기지 않습니다.
"""
import argparse
import asyncio
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.providers import Providers  # noqa: E402
from app.travel.extract import GeminiFileExtractor, Reading  # noqa: E402
from app.travel.schemas import SavedContent  # noqa: E402
from app.travel.video_job import VideoJobs  # noqa: E402
from app.video_timeline import clock, parse_clock  # noqa: E402

YOUTUBE = re.compile(r"^(?:https?://(?:www\.|m\.)?(?:youtube\.com/watch\?v=|youtu\.be/))?([A-Za-z0-9_-]{11})(?:[&?#].*)?$")
STATUS = {"confirmed": "확정", "unconfirmed": "미확정", "user_confirmed": "사용자 확인", "rejected": "제외"}
REASON = {"map_unavailable": "지도 검색 불가", "same_name": "같은 이름 지점 여럿", "few_clues": "이름 근거가 한 종류뿐",
          "visual_only": "글자 근거 없이 풍경으로 추정"}
KIND = {"ocr": "간판", "caption": "자막", "speech": "말", "frame": "장면"}


class YouTubeExperiment:
    """실험용: 공개 YouTube 주소를 Gemini가 직접 읽게 합니다(내려받지 않음)."""

    def __init__(self, extractor: GeminiFileExtractor, url: str, duration: float):
        self.extractor, self.url, self.duration = extractor, url, duration

    async def read(self, file_ref: str) -> Reading:
        return await self.extractor.read_uri(self.url, None, self.duration)


async def run(args) -> int:
    changes = {"video_max_sec": args.max_sec} if args.max_sec else {}
    settings = Settings(**changes)
    if not settings.gemini_configured:
        print("GEMINI_API_KEY가 없습니다.")
        return 1
    async with httpx.AsyncClient() as client:
        extractor = GeminiFileExtractor(settings, client)
        if args.youtube:
            found = YOUTUBE.match(args.youtube.strip())
            duration = parse_clock(args.duration or "")
            if not found or not duration:
                print("--youtube 주소와 --duration(MM:SS)을 확인하세요.")
                return 1
            url = f"https://www.youtube.com/watch?v={found.group(1)}"
            extractor, file_ref, title = YouTubeExperiment(extractor, url, duration), url, f"[실험] {url}"
        else:
            file_ref, title = str(Path(args.file).resolve()), Path(args.file).name
        providers = Providers(settings, client)
        content = SavedContent(id="cli", file_ref=file_ref, title=title)
        jobs = VideoJobs(settings, providers, extractor, {"cli": content}.get,
                         on_update=lambda job: print(f"[작업] {job.status}", flush=True))
        job = jobs.submit("cli")
        await jobs.tasks[job.id]

    print(f"\n영상: {title}")
    print(f"지도 검색: {'카카오' if providers.mode != 'replay' else '없음(녹화 응답만, 카카오 키 필요)'}")
    if job.status != "done":
        print(f"실패: {job.error}")
    if job.fallback_reason:
        print(f"사전 적재로 대체됨: {job.fallback_reason}")
    for place in job.places:
        reason = f" — {REASON[place.pending_reason]}" if place.pending_reason else ""
        stay = "들른 곳" if place.visit == "stayed" else "거쳐 간 곳"
        print(f"\n● {place.name} [{place.category or '-'}] {stay} · {STATUS[place.status]}{reason} (출처: {place.source})")
        if place.place_id:
            print(f"  place_id {place.place_id}")
        if place.candidate_place_ids:
            print(f"  후보 {place.candidate_place_ids}")
        for evidence in place.evidence:
            text = f" “{evidence.text}”" if evidence.text else ""
            print(f"  {clock(evidence.t_start)}~{clock(evidence.t_end)} {KIND[evidence.kind]}{text}")
    if not job.places:
        print("\n찾은 장소가 없습니다.")
    usage = job.usage or {}
    if usage:
        cost = f"${usage['cost_usd']:.4f}" if usage.get("cost_usd") is not None else "알 수 없음"
        covered = usage.get("covered_sec")
        print(f"\n사용량: {usage['model']} 호출 {usage['calls']}회, 구간 {usage['parts']}개(실패 {usage['failed_parts']}), "
              f"읽은 범위 {clock(covered) if covered else '전체'}, 입력 {usage['input_tokens']:,} / 출력 {usage['output_tokens']:,} 토큰, "
              f"추정 비용 {cost}, {usage['elapsed_sec']}초")
    return 0 if job.status == "done" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", nargs="?", help="영상 파일 경로")
    parser.add_argument("--youtube", help="실험용 공개 YouTube 주소(내려받지 않음)")
    parser.add_argument("--duration", help="--youtube 영상 길이 MM:SS")
    parser.add_argument("--max-sec", type=int, help="앞에서부터 읽을 최대 길이(초). 비용 상한")
    arguments = parser.parse_args()
    if not arguments.file and not arguments.youtube:
        parser.error("영상 파일 경로나 --youtube 중 하나가 필요합니다.")
    raise SystemExit(asyncio.run(run(arguments)))
