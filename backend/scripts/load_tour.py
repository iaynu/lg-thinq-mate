"""한국관광공사 장소를 시·군·구 단위로 적재하고 카카오 장소와 잇습니다. 두 서비스 모두 무료 한도 안에서만 부릅니다.

    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py load 경기도 양평군   # 관광공사에서 받기(다시 부르면 갱신)
    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py link                 # 카카오와 잇기(장소 하나에 1회, 이어서 실행 가능)
    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py link --retry         # 잇지 못한 곳만 다시 대조
    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py review               # 확인이 필요한 곳의 O/X 확인표 만들기(호출 없음)
    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py apply                # 확인표의 답 반영(호출 없음)
    .venv\\Scripts\\python.exe backend\\scripts\\load_tour.py status               # 적재한 내용 보기(호출 없음)

load에는 .env의 VISITKOREA_API_KEY, link에는 KAKAO_REST_API_KEY가 필요합니다.
"""
import argparse
import asyncio
import logging
import sys
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import PROJECT_ROOT, Settings  # noqa: E402
from app.content_csv import CsvError, read_csv  # noqa: E402
from app.providers import ProviderError, Providers, TourRegion  # noqa: E402
from app.travel.tour import find_link  # noqa: E402
from app.travel.tour_review import COLUMNS, decide, read_rows, sheet  # noqa: E402

SAVE_EVERY = 20
REVIEW = PROJECT_ROOT / "experiments" / "tour_review.csv"


def carry_links(old: TourRegion | None, new: TourRegion) -> tuple[TourRegion, dict[str, int]]:
    """이름과 좌표가 그대로인 곳은 카카오와 이은 결과를 이어받습니다. 바뀐 곳만 다시 잇습니다."""
    before = {place.content_id: place for place in old.places} if old else {}
    places, counts = [], Counter(added=0, changed=0, removed=0)
    for place in new.places:
        known = before.pop(place.content_id, None)
        if known and (known.name, known.lat, known.lng) == (place.name, place.lat, place.lng):
            place = place.model_copy(update={name: getattr(known, name) for name in ("link", "place_id", "maybe_place_ids", "reviewed")})
            counts["changed"] += known != place
        else:
            counts["changed" if known else "added"] += 1
        places.append(place)
    counts["removed"] = len(before)
    return new.model_copy(update={"places": places}), dict(counts)


async def load(providers: Providers, sido: str, sigungu: str):
    old = next((region for region in providers.tour_regions() if region.region == f"{sido} {sigungu}"), None)
    region, counts = carry_links(old, await providers.fetch_tour_region(sido, sigungu))
    providers.save_tour_region(region)
    print(f"{region.region}: 전체 {region.total}건 중 {len(region.places)}곳 적재"
          f" (새로 {counts['added']}, 바뀜 {counts['changed']}, 빠짐 {counts['removed']})")


async def link_all(providers: Providers, pause: float = 0.6, retry: bool = False):
    """아직 대조하지 않은 곳만(retry면 잇지 못한 곳까지) 잇습니다. 중간에 멈춰도 그때까지의 결과가 남습니다. 1분 한도를 넘지 않게 쉬어 가며 부릅니다."""
    for region in list(providers.tour_regions()):
        places = list(region.places)
        todo = [index for index, place in enumerate(places) if place.link == "unchecked" or retry and place.link != "linked" and not place.reviewed]
        print(f"{region.region}: 카카오 검색 {len(todo)}회 예정")
        try:
            for count, index in enumerate(todo, 1):
                places[index] = await find_link(places[index], providers)
                if count % SAVE_EVERY == 0:
                    providers.save_tour_region(region.model_copy(update={"places": places}))
                await asyncio.sleep(pause)
        finally:
            if todo:
                providers.save_tour_region(region.model_copy(update={"places": places}))


def read_review(path: Path) -> dict:
    frame, _ = read_csv(path)
    if missing := [name for name in COLUMNS if name not in frame.columns]:
        raise CsvError(f"{path.name}: 첫 줄에 없는 칸이 있습니다: {', '.join(missing)}")
    return read_rows(frame.to_dict("records"))


def review(providers: Providers, path: Path = REVIEW):
    """확인표를 만듭니다. 이미 있으면 적어 둔 답은 남기고 줄만 새로 맞춥니다."""
    places = [place for region in providers.tour_regions() for place in region.places]
    text, count = sheet(places, read_review(path) if path.exists() else None)
    path.write_text(text, encoding="utf-8-sig", newline="")
    print(f"확인표: {path} ({count}줄)")


def apply(providers: Providers, path: Path = REVIEW):
    """확인표의 답을 반영합니다. 잘못 적은 곳은 건너뛰고 알려 줍니다."""
    if not path.exists():
        raise CsvError("확인표가 없습니다. 먼저 review를 실행하세요.")
    rows, problems, done = read_review(path), [], 0
    for region in list(providers.tour_regions()):
        places, wrong = decide(region.places, rows)
        done += sum(old != new for old, new in zip(region.places, places))
        problems += [text for text in wrong if text not in problems]
        if places != region.places:
            providers.save_tour_region(region.model_copy(update={"places": places}))
    print(f"{done}곳에 반영했습니다.")
    for text in problems:
        print("  고칠 곳:", text)


def status(providers: Providers):
    if not providers.tour_regions():
        print("적재한 관광공사 장소가 없습니다.")
    for region in providers.tour_regions():
        print(f"{region.region} · 적재 {region.loaded_at.astimezone():%Y-%m-%d %H:%M} · {len(region.places)}곳(관광공사 전체 {region.total}건)")
        print("  종류:", dict(Counter(place.kind for place in region.places)))
        print("  카카오와 잇기:", dict(Counter(place.link for place in region.places)))
        print("  사진 유형:", dict(Counter(place.image_license or "없음" for place in region.places)))


async def main():
    parser = argparse.ArgumentParser(description="관광공사 장소 적재와 카카오 장소 잇기")
    commands = parser.add_subparsers(dest="command", required=True)
    loading = commands.add_parser("load")
    loading.add_argument("sido")
    loading.add_argument("sigungu")
    linking = commands.add_parser("link")
    linking.add_argument("--retry", action="store_true")
    commands.add_parser("review")
    commands.add_parser("apply")
    commands.add_parser("status")
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # 요청 주소에 인증키가 들어갑니다.
    async with httpx.AsyncClient() as client:
        providers = Providers(Settings(), client)
        if args.command == "load":
            await load(providers, args.sido, args.sigungu)
        elif args.command == "link":
            if providers.mode != "live":  # 녹화 응답으로 이은 결과가 실제 데이터에 섞이지 않게 합니다.
                raise ProviderError("카카오 실제 호출(live)에서만 잇습니다. KAKAO_REST_API_KEY와 PROVIDERS_MODE를 확인하세요.")
            await link_all(providers, retry=args.retry)
        elif args.command == "review":
            review(providers)
        elif args.command == "apply":
            apply(providers)
        status(providers)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        asyncio.run(main())
    except (ProviderError, CsvError) as exc:
        sys.exit(f"멈춤: {exc}")
    except PermissionError as exc:
        sys.exit(f"멈춤: {Path(exc.filename or '').name} 파일이 열려 있습니다. 엑셀을 닫고 다시 실행하세요.")
