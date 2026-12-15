"""실제 Gemini 성능 실험. 영상 하나를 실제로 호출하고 결과를 experiments/results에 남깁니다(유료).

    A: 영상 주소만 주고 장소를 스스로 찾게 합니다. CSV의 장소명은 채점에만 씁니다.
    B: CSV의 장소명을 알려 주고 등장 구간을 찾게 합니다. A의 정확도와 합치지 않습니다.

    .venv\\Scripts\\python.exe backend\\scripts\\benchmark_gemini.py A --csv content_db\\sample\\yangpyeong_sample.csv
    .venv\\Scripts\\python.exe backend\\scripts\\benchmark_gemini.py B --csv ... --absent 남산서울타워

정밀도와 F1은 CSV가 그 영상의 모든 장소를 담고 있을 때만 뜻이 있어, --complete를 붙인 경우에만 계산합니다.
"""
import argparse
import asyncio
import json
from datetime import datetime

import httpx

from content_cli import CsvError, Settings, csv_arguments, load, select
from app.content_builder import LocalizationCache, now, question
from app.content_repository import ContentPlace, ContentRepository
from app.providers import Providers
from app.scene_localizer import MAX_PLACES, LocalizeError
from app.travel.extract import ExtractError, GeminiFileExtractor
from app.travel.video_job import verify
from app.video_scene import names_match
from app.video_timeline import parse_clock


def score(expected: list[str], found: list[str], complete: bool) -> dict:
    """이름으로 하나씩 짝지어 셉니다."""
    left, matched = list(found), []
    for name in expected:
        hit = next((item for item in left if names_match(name, item)), None)
        if hit:
            left.remove(hit)
            matched.append([name, hit])
    recall = len(matched) / len(expected) if expected else None
    precision = len(matched) / len(found) if found and complete else None
    return {"matched": matched, "missed": [name for name in expected if name not in [pair[0] for pair in matched]],
            "not_in_csv": left, "recall": None if recall is None else round(recall, 3),
            "precision": None if precision is None else round(precision, 3),
            "f1": round(2 * precision * recall / (precision + recall), 3) if precision and recall else None,
            "ground_truth_complete": complete}


def overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    shared = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    return shared / (max(a[1], b[1]) - min(a[0], b[0]))


async def blind(client, settings, video, places, args) -> dict:
    reading = await GeminiFileExtractor(settings, client).read_uri(video.video_url, None, video.duration_sec)
    providers = Providers(settings, client)
    checked = [await verify(row, video.video_id, providers, settings) for row in reading.candidates]
    names = [place.place_name for place in places]
    return {"experiment": "A_blind_extraction", "input": "영상 주소만(장소명 미제공)", "usage": reading.usage,
            "raw": score(names, [row.name for row in reading.candidates], args.complete),
            "after_map_check": score(names, [row.name for row, place in zip(reading.candidates, checked) if place], args.complete),
            "extracted": [{"name": row.name, "region": row.region, "visit": row.visit, "confidence": row.confidence,
                           "map_result": place.status if place else "dropped", "clues": [clue.model_dump() for clue in row.clues]}
                          for row, place in zip(reading.candidates, checked)]}


async def targeted(client, settings, video, places, args) -> dict:
    absent = [ContentPlace(place_id=f"place_absent{index}", place_name=name) for index, name in enumerate(args.absent)]
    asked = places[:MAX_PLACES - len(absent)] + absent
    repository = ContentRepository(settings)
    # 속도를 재는 실험이라 항상 새로 부릅니다. 결과는 캐시에 남아 같은 질문이면 인덱스 구축이 다시 쓰지만, 대조 장소를 섞으면 질문이 달라집니다.
    result, _ = await LocalizationCache(repository.root / "processed").localize(client, settings, video, question(asked), refresh=True)
    verified = {place.place_id: scenes for place, scenes in repository.places(video.video_id)}
    rows = []
    for place, scenes in zip(asked, result.scenes):
        truth = verified.get(place.place_id, [])
        row = {"place_name": place.place_name, "expected_absent": place in absent, "scenes": [scene.model_dump() for scene in scenes]}
        if truth and scenes[0].found:
            span = (scenes[0].start_sec, scenes[0].end_sec)
            nearest = max(truth, key=lambda item: overlap(span, (item["start_sec"], item["end_sec"])))
            row["against_human_review"] = {"iou": round(overlap(span, (nearest["start_sec"], nearest["end_sec"])), 3),
                                           "start_error_sec": round(abs(span[0] - nearest["start_sec"]), 1)}
        rows.append(row)
    real = [row for row in rows if not row["expected_absent"]]
    return {"experiment": "B_targeted_localization", "input": "영상 주소 + CSV 장소명", "usage": result.usage,
            "found": sum(row["scenes"][0]["found"] for row in real), "asked": len(real),
            "absent_rejected": sum(not row["scenes"][0]["found"] for row in rows if row["expected_absent"]), "absent_asked": len(absent),
            "timestamp_accuracy": "사람이 검수한 장면과 비교" if any("against_human_review" in row for row in rows) else "측정 안 함(검수된 정답 구간 없음)",
            "results": rows, "note": "장소명을 알려 준 실험입니다. AI가 장소를 스스로 찾은 정확도로 쓰지 마세요."}


async def main(args) -> int:
    settings = Settings()
    if not settings.gemini_configured:
        print("GEMINI_API_KEY가 없어 실제 실험을 할 수 없습니다.")
        return 1
    _, normalized = load(settings, args)
    video = select(normalized, args.video)[0]
    video.duration_sec = video.duration_sec or parse_clock(args.duration or "")
    if video.source_type != "youtube" or not video.duration_sec:
        print("YouTube 영상과 영상 길이가 필요합니다(--duration MM:SS).")
        return 1
    used = {scene.place_id for scene in normalized.index.scenes if scene.video_id == video.video_id} | set(normalized.untimed.get(video.video_id, []))
    places = [place for place in normalized.index.places if place.place_id in used]
    async with httpx.AsyncClient() as client:
        try:
            report = await (blind if args.experiment == "A" else targeted)(client, settings, video, places, args)
        except (ExtractError, LocalizeError) as exc:
            print(f"실험 실패: {exc} {exc.__cause__ or ''}")
            return 1
    report = {"at": now(), "mode": "live_ai(실제 호출)", "video_id": video.video_id, "dataset": normalized.index.dataset.model_dump(), **report}
    folder = settings.project_path(settings.experiment_log_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{args.experiment}_{video.video_id}_{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n저장: {path}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment", choices=["A", "B"])
    csv_arguments(parser)
    parser.add_argument("--duration", help="CSV에 영상 길이가 없을 때 MM:SS")
    parser.add_argument("--complete", action="store_true", help="CSV가 이 영상의 모든 장소를 담고 있음(정밀도·F1 계산)")
    parser.add_argument("--absent", action="append", default=[], help="B에서 영상에 없는 대조 장소. 못 찾아야 정상입니다.")
    try:
        raise SystemExit(asyncio.run(main(parser.parse_args())))
    except CsvError as error:
        print(error)
        raise SystemExit(1)
