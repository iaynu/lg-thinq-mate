"""영상 정답셋 검사와 정확도 측정. backend 폴더에서 실행합니다. 사용법은 eval/README.md에 있습니다."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx
from pydantic import TypeAdapter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.providers import PreloadedPlace, ProviderError, Providers  # noqa: E402
from app.travel.evalset import GoldenVideo, evaluate, sealed_in_preloaded  # noqa: E402
from app.travel.extract import GeminiFileExtractor  # noqa: E402
from app.travel.schemas import SavedContent  # noqa: E402
from app.travel.video_job import VideoJobs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def load(settings: Settings) -> tuple[list[GoldenVideo], list[PreloadedPlace]]:
    golden = TypeAdapter(list[GoldenVideo]).validate_json((ROOT / "eval" / "video_goldenset.json").read_text(encoding="utf-8"))
    path = settings.project_path(settings.preloaded_places_path)
    preloaded = TypeAdapter(list[PreloadedPlace]).validate_json(path.read_text(encoding="utf-8")) if path.exists() else []
    return golden, preloaded


def check(golden: list[GoldenVideo], preloaded: list[PreloadedPlace]) -> list[str]:
    problems = []
    ids = [video.video_id for video in golden]
    if len(ids) != len(set(ids)):
        problems.append("정답셋에 같은 video_id가 두 번 있습니다.")
    mixed = sealed_in_preloaded(golden, preloaded)
    if mixed:
        problems.append("봉인 영상이 사전 적재 DB에 들어 있습니다: " + ", ".join(mixed))
    sealed = sum(video.split == "sealed" for video in golden)
    if len(golden) >= 10 and not 0.2 <= sealed / len(golden) <= 0.4:
        problems.append(f"봉인 비율이 30% 근처가 아닙니다: {sealed}/{len(golden)}")
    return problems


async def measure(settings: Settings, golden: list[GoldenVideo]) -> dict:
    async with httpx.AsyncClient() as client:
        contents = {video.video_id: SavedContent(id=video.video_id, file_ref=str(ROOT / video.file), video_id=video.video_id)
                    for video in golden}
        jobs = VideoJobs(settings, Providers(settings, client), GeminiFileExtractor(settings, client), contents.get)
        done = {}
        for video in golden:
            job = jobs.submit(video.video_id)
            await jobs.tasks[job.id]
            done[video.video_id] = job
        return evaluate(golden, done)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="정답셋과 사전 적재 DB만 검사합니다(키 필요 없음).")
    parser.add_argument("--split", choices=["dev", "sealed"], default="dev")
    args = parser.parse_args()
    settings = Settings()
    golden, preloaded = load(settings)
    problems = check(golden, preloaded)
    try:
        Providers(settings).team_fact("")  # 실사 확인값 파일 모양 검사
    except ProviderError as exc:
        problems.append(str(exc))
    for problem in problems:
        print("문제:", problem)
    if args.check or problems:
        print(f"정답셋 {len(golden)}개, 사전 적재 {len(preloaded)}건 검사 완료")
        return 1 if problems else 0
    chosen = [video for video in golden if video.split == args.split]
    print(json.dumps(asyncio.run(measure(settings, chosen)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
