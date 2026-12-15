"""콘텐츠 CSV → 장소 등장 구간 탐색 → 검수 대기 인덱스. 기본은 영상 하나, 장소 최대 5곳입니다.

    .venv\\Scripts\\python.exe backend\\scripts\\build_content_index.py --dry-run      # 대상과 예상 비용만
    .venv\\Scripts\\python.exe backend\\scripts\\build_content_index.py                # 첫 영상 하나
    .venv\\Scripts\\python.exe backend\\scripts\\build_content_index.py --all --yes    # 전체(예상 비용 확인 뒤)

이미 찾은 구간은 캐시를 쓰고, 사람이 검수한 장면은 바꾸지 않습니다.
"""
import argparse
import asyncio

import httpx

from content_cli import CsvError, Settings, csv_arguments, load, select
from app.content_builder import LocalizationCache, batches, estimate_cost, merge_index, question, to_scenes
from app.content_repository import ContentIndex, ContentRepository, write_json
from app.providers import Providers
from app.scene_localizer import MAX_PLACES, LocalizeError
from app.video_analysis import PlaceResolver
from app.video_timeline import clock, parse_clock

COST_LIMIT_USD = 0.10


async def build(args) -> int:
    settings = Settings()
    path, normalized = load(settings, args)
    print(f"CSV: {path.name} ({normalized.index.dataset.kind}) · 영상 {len(normalized.index.videos)}개 · 장소 {len(normalized.index.places)}곳")
    for row in normalized.skipped:
        print(f"  건너뜀 {row['line']}행: {row['reason']}")
    videos = select(normalized, args.video, args.all)
    places = {place.place_id: place for place in normalized.index.places}
    work = []
    for video in videos:
        video.duration_sec = video.duration_sec or parse_clock(args.duration or "")
        waiting = normalized.untimed.get(video.video_id, [])
        if not args.all:
            waiting = waiting[:args.max_places]
        if waiting and video.source_type != "youtube":
            print(f"  {video.video_id}: 파일 영상의 구간 자동 탐색은 아직 지원하지 않습니다. CSV에 시작·종료 시간을 적어 주세요.")
        elif waiting and not video.duration_sec:
            print(f"  {video.video_id}: 영상 길이가 없어 건너뜁니다. CSV의 영상길이 컬럼이나 --duration MM:SS로 알려 주세요.")
        elif waiting:
            work.append((video, [places[key] for key in waiting]))
    requests = [(video, group) for video, group_all in work for group in batches(group_all)]
    cache = LocalizationCache(ContentRepository(settings).root / "processed")
    paid = [(video, group) for video, group in requests if args.refresh or cache.key(settings, video, question(group)) not in cache.rows]
    cost = estimate_cost(settings, [video.duration_sec for video, _ in paid])
    print(f"구간 탐색: 요청 묶음 {len(requests)}개 중 새 호출 {len(paid)}개, 예상 비용 {'알 수 없음' if cost is None else f'약 ${cost}'} ({settings.gilmok_gemini_model})")
    if args.dry_run:
        return 0
    if paid and (cost is None or cost > COST_LIMIT_USD) and not args.yes:
        print(f"예상 비용이 ${COST_LIMIT_USD}를 넘거나 알 수 없습니다. 확인했으면 --yes를 붙여 다시 실행해 주세요.")
        return 1

    chosen = {video.video_id for video in videos}
    fresh = ContentIndex(dataset=normalized.index.dataset, videos=videos,
                         scenes=[scene for scene in normalized.index.scenes if scene.video_id in chosen])
    failed = False
    async with httpx.AsyncClient() as client:
        for video, group in requests:
            try:
                result, cached = await cache.localize(client, settings, video, question(group), args.refresh)
            except LocalizeError as exc:
                failed = True
                print(f"  실패 {video.video_id}: {exc}")
                continue
            fresh.scenes += to_scenes(video, group, result)
            usage = result.usage
            print(f"\n{video.video_title or video.video_id} — {'캐시' if cached else '실제 호출'} {usage['calls']}회, "
                  f"토큰 {usage['input_tokens']:,}/{usage['output_tokens']:,}, 비용 {usage['cost_usd']}, {usage['elapsed_sec']}초")
            for place, scenes in zip(group, result.scenes):
                for scene in scenes:
                    span = f"{clock(scene.start_sec)}~{clock(scene.end_sec)} (대표 {clock(scene.thumbnail_sec)})" if scene.found else f"못 찾음 {scene.problem}"
                    print(f"  {place.place_name}: {span} [{scene.confidence_level}] {scene.visual_evidence}")
        used = {scene.place_id for scene in fresh.scenes}
        fresh.places = [place for place in normalized.index.places if place.place_id in used]
        resolver, providers = PlaceResolver(settings), Providers(settings, client)
        for place in fresh.places:
            hit = await resolver.find(providers, place.place_name, place.region)
            # 카카오 검색 결과는 저장하지 않고 장소 ID만 남깁니다(R-11). 주소·좌표는 화면에 낼 때 다시 조회합니다.
            place.kakao_place_id = hit.place_id if hit and hit.provider == "kakao" else None
            print(f"  지도: {place.place_name} → {f'한 곳으로 확인({hit.name})' if hit else '한 곳으로 좁히지 못함'}")
    repository = ContentRepository(settings)
    merged = merge_index(repository, fresh)
    write_json(repository.index_path, merged.model_dump())
    print(f"\n저장: {repository.index_path}\n장면 {len(merged.scenes)}개. 화면의 '장면 검수'에서 확인을 마친 장면만 장소 후보로 나옵니다.")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    csv_arguments(parser)
    parser.add_argument("--duration", help="CSV에 영상 길이가 없을 때 MM:SS")
    parser.add_argument("--max-places", type=int, default=MAX_PLACES, choices=range(1, MAX_PLACES + 1))
    parser.add_argument("--all", action="store_true", help="CSV의 모든 영상과 장소")
    parser.add_argument("--refresh", action="store_true", help="캐시를 쓰지 않고 다시 찾습니다(유료).")
    parser.add_argument("--dry-run", action="store_true", help="대상과 예상 비용만 보여 줍니다.")
    parser.add_argument("--yes", action="store_true", help="예상 비용을 확인했습니다.")
    try:
        raise SystemExit(asyncio.run(build(parser.parse_args())))
    except CsvError as error:
        print(error)
        raise SystemExit(1)
