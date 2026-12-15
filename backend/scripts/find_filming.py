"""드라마·영화 영상의 촬영지 찾기(실험). Gemini와 OpenAI 웹 검색을 부르는 유료 실행입니다.

    .venv\\Scripts\\python.exe backend\\scripts\\find_filming.py https://www.youtube.com/watch?v=영상ID
    .venv\\Scripts\\python.exe backend\\scripts\\find_filming.py 영상ID --refresh   # 장면을 다시 읽기(Gemini 다시 호출)

장면 읽기 결과는 experiments/results/filming_<영상ID>.json에 남겨 다음 실행에서 다시 씁니다(웹 검색은 매번 합니다).
카카오 지도 값은 place_id만 남깁니다(R-11).
"""
import argparse
import asyncio
import json
import logging
import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import PROJECT_ROOT, Settings  # noqa: E402
from app.filming import FilmingError, find_filming  # noqa: E402
from app.gilmok_engine import video_id as youtube_id  # noqa: E402
from app.providers import Providers  # noqa: E402
from app.video_timeline import clock  # noqa: E402

RESULTS = PROJECT_ROOT / "experiments" / "results"


async def length_of(client: httpx.AsyncClient, video_id: str) -> float | None:
    """공개 영상 페이지에 적힌 길이(초). 못 읽으면 None이고 --duration으로 넣어야 합니다."""
    try:
        page = await client.get(f"https://www.youtube.com/watch?v={video_id}", headers={"Accept-Language": "ko"}, timeout=15)
        found = re.search(r'"lengthSeconds":"(\d+)"', page.text)
        return float(found[1]) if found else None
    except httpx.HTTPError:
        return None


def storable(result: dict) -> dict:
    copy = json.loads(json.dumps(result))
    for place in copy["locations"] + [place for scene in copy["results"] for place in scene["places"]]:
        place["map"] = {"place_id": place["map"]["place_id"]} if place.get("map") else None
    return copy


def show(result: dict):
    print(f"\n영상: {result['video_title']}\n작품: {result['work_title'] or '(알아내지 못함)'}")
    reading, search = result["reading"], result["search"]
    print(f"장면 읽기: {reading['calls']}회, ${reading['cost_usd']}, {reading['elapsed_sec']}초"
          f"{' (저장된 장면 사용, 이번 비용 없음)' if reading.get('cached') else ''}, 실패 구간 {reading['failed_parts']}")
    print(f"촬영지 검색({search['model']}): 웹 검색 {search['web_searches']}회, 토큰 {search['input_tokens']}/{search['output_tokens']}, "
          f"{search['elapsed_sec']}초\n  이번 검색에서 출처 확인 {search['found']}곳, 그중 목록에 새로 더한 곳 {search['added']}곳")
    print(f"\n== 출처가 있는 촬영지 {len(result['locations'])}곳")
    for place in result["locations"]:
        if place["private"]:
            print(f"- (개인 공간이라 이름을 밝히지 않음) {place['role']}")
            continue
        spot = place["map"]
        times = ", ".join(clock(next(s for s in result["results"] if s["index"] == row["scene_index"])["start_sec"]) for row in place["scenes"])
        print(f"- {place['name']} ({place['region']}) · {place['role']} | 지도: {spot['address'] if spot else '하나로 확인 못 함'}"
              f" | 연결된 장면: {times or '없음'}")
        checked = f"({place['found_on']} 확인)" if place["found_on"] else ""
        print(f"    출처{checked}: {place['source_title'][:50]} {place['source_url']}\n    인용: \"{place['quote'][:110]}\"")
    print("\n== 장면별")
    for scene in result["results"]:
        mark = {"private": "개인 공간이라 안내 안 함", "not_found": "연결된 촬영지 없음"}.get(scene["status"])
        names = ""
        if scene["places"]:  # 한 장면에는 한 묶음만 연결됩니다. 묶음이 여럿이면 어느 곳인지는 모릅니다.
            joined = " 또는 ".join(place["name"] for place in scene["places"])
            names = f"{scene['places'][0]['role']}: {joined} (연결 추정: {scene['places'][0]['reason']})"
        print(f"[{clock(scene['start_sec'])}] {scene['setting']} · {scene['looks'][:50]} → {mark or names}")
    for row in result["dropped"]:
        print(f"버림: {row['name']} — {row['reason']}")


async def main():
    parser = argparse.ArgumentParser(description="드라마·영화 촬영지 찾기")
    parser.add_argument("video")
    parser.add_argument("--duration", type=float)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--model", help="이번 실행에서만 쓸 OpenAI 모델(.env의 GILMOK_ANALYSIS_MODEL 대신)")
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    video_id = youtube_id(args.video) or args.video
    path = RESULTS / f"filming_{video_id}.json"
    saved = None if args.refresh or not path.exists() else json.loads(path.read_text(encoding="utf-8"))
    settings = Settings(**({"gilmok_analysis_model": args.model} if args.model else {}))
    async with httpx.AsyncClient(follow_redirects=True) as client:
        duration = args.duration or (saved or {}).get("reading", {}).get("duration_sec") or await length_of(client, video_id)
        if not duration:
            sys.exit("영상 길이를 읽지 못했습니다. --duration 초 를 넣어 주세요.")
        def keep(reading: dict):
            path.write_text(json.dumps(reading, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"장면 {len(reading['scenes'])}개를 읽어 저장했습니다(${reading['reading']['cost_usd']}).")

        result = await find_filming(client, settings, Providers(settings, client), video_id, duration, saved, keep)
    path.write_text(json.dumps(storable(result), ensure_ascii=False, indent=1), encoding="utf-8")
    show(result)
    print(f"\n기록: {path}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        asyncio.run(main())
    except FilmingError as exc:
        sys.exit(f"멈춤: {exc} {exc.__cause__ or ''}")
