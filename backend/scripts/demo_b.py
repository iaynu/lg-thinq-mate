"""개발 B 시연: "목적지 양평" 흐름을 단계별로 화면에 보여 줍니다. backend 폴더에서 실행합니다.

    ..\\.venv\\Scripts\\python.exe scripts\\demo_b.py            # 녹화 응답(키 필요 없음, 비용 0)
    ..\\.venv\\Scripts\\python.exe scripts\\demo_b.py --late 245 # 출발을 245분 늦춰 귀가 여유 부족 장면

- 장소·이동 시간은 녹화해 둔 예시 값(fx-로 시작하는 지어낸 장소)입니다. 실제 양평 장소가 아닙니다.
- 영상 읽기는 실제 영상이 아직 없어 정해 둔 결과(가짜 추출기)를 씁니다. 그 뒤의 검증·확정·대체는 실제 코드가 돕니다.
- 추천·코스·조건 판정은 개발 C 목업(engine_mock.py)입니다. 말 알아듣기(개발 A)는 고정 입력입니다.
"""
import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.providers import Point, Providers  # noqa: E402
from app.travel import engine_mock as engine  # noqa: E402
from app.travel.extract import Candidate, Clue, ExtractError  # noqa: E402
from app.travel.schemas import SavedContent  # noqa: E402
from app.travel.video_job import VideoJobs  # noqa: E402

KST = timezone(timedelta(hours=9))
DATA = ROOT / "tests" / "data"
HOME = Point(lat=37.5665, lng=126.978)
STATE = {"met": "충족", "violated": "위반", "unknown": "확인 불가", "not_applicable": "해당 없음"}
ORIGIN = {"wishlist": "찜(영상 분석)", "preloaded": "미리 등록된 장소", "destination_search": "목적지 주변 추천"}
SOURCE = {"video_analysis": "영상 분석", "preloaded": "미리 등록된 장소"}


class ScriptedExtractor:
    """실제 영상 대신 정해 둔 읽기 결과를 돌려줍니다. 실패 장면은 ExtractError를 냅니다."""

    def __init__(self, candidates=None, fail=False):
        self.candidates, self.fail = candidates or [], fail

    async def read(self, file_ref):
        if self.fail:
            raise ExtractError("영상에서 장소를 읽지 못했습니다.")
        return self.candidates


def step(title: str):
    print(f"\n== {title} ==")


async def main(late_min: int):
    settings = Settings(_env_file=None, providers_mode="replay", preloaded_places_path=DATA / "preloaded_places.json",
                        team_survey_path=DATA / "team_survey.json")
    providers = Providers(settings)
    depart_at = datetime(2026, 12, 12, 10, 0, tzinfo=KST) + timedelta(minutes=late_min)
    return_by = depart_at.replace(hour=18, minute=0)
    prefs = {"문화시설": 1.0, "관광명소": 0.5}

    step("1. 운전자 발화 (개발 A 자리, 고정 입력)")
    print('"양평 쪽으로 가려고. 여섯 시까지 돌아올게. 전시 좋아해"')
    print(f"→ 목적지=양평, 귀가={return_by:%H:%M}(여유 10분), 취향={prefs}, 출발={depart_at:%a %H:%M}(시연 가상 시각)")

    step("2. 목적지 좌표 (M7 locate)")
    found = await providers.locate("양평")
    for row in found:
        print(f"- {row.name} ({row.kind}) {row.lat}, {row.lng}")
    if len(found) != 1:
        print("→ 후보가 여럿이라 개발 A가 되묻습니다.")
        return
    area = engine.destination_area(found[0])
    print(f"→ 검색 범위: 반경 {area.radius_m // 1000}km (개발 C 목업)")

    step("3. 목적지 주변 여행지 (M7 nearby)")
    spots = await providers.nearby("attraction", area) + await providers.nearby("culture", area)
    for hit in spots:
        print(f"- {hit.name} [{hit.category}] place_id={hit.place_id}")

    step("4. 찜한 영상 분석 (M3 analyze)")
    clue = lambda kind, text, start: Clue(kind=kind, t_start=start, t_end=start + 4, text=text)
    bakery = Candidate(name="길목제빵소", region="경기 양평군", category="베이커리",
                       clues=[clue("ocr", "길목제빵소", 10), clue("speech", "오늘은 길목제빵소에 왔어요", 15)])
    cafe = Candidate(name="물안개카페", region="경기 양평군", category="카페",
                     clues=[clue("ocr", "물안개카페", 95), clue("caption", "물안개카페 도착", 96)])
    contents = {"live": SavedContent(id="live", file_ref="videos/demo_live.mp4", title="양평 빵지순례"),
                "fail": SavedContent(id="fail", file_ref="videos/demo_fail.mp4", title="감성 브이로그(간판 없음)")}
    wishlist = []
    for content_id, extractor in (("live", ScriptedExtractor([bakery, cafe])), ("fail", ScriptedExtractor(fail=True))):
        jobs = VideoJobs(settings, providers, extractor, contents.get,
                         on_update=lambda job: print(f"  [작업 상태] {job.status}"))
        places = await jobs.analyze(content_id)
        print(f"영상 「{contents[content_id].title}」")
        for place in places:
            seconds = ", ".join(f"{e.kind} {int(e.t_start)}초" for e in place.evidence)
            more = f" 후보 {place.candidate_place_ids}" if place.candidate_place_ids else ""
            print(f"- {place.name}: {place.status} / 출처 {SOURCE[place.source]} / 근거 {seconds}{more}")
        wishlist += places

    step("5. 후보 최대 5개 (개발 C 목업 recommend)")
    candidates = engine.recommend(wishlist, spots, prefs)
    for c in candidates:
        print(f"{c.rank}. {c.name} [{c.category}] — {ORIGIN[c.origin]}, 취향 {c.taste.score}")
    print("→ 미확정 찜(물안개카페)은 사용자가 확인하기 전까지 후보에 넣지 않습니다.")

    step("6. 1번과 3번으로 코스 (M7 route_matrix + 개발 C 목업 plan)")
    chosen = [candidates[0], candidates[2]]
    points = {"fx-201": Point(lat=37.5012, lng=127.4777), "fx-401": Point(lat=37.4887, lng=127.4921)}
    matrix = await providers.route_matrix([HOME] + [points[c.place_id] for c in chosen])
    facts = {c.place_id: providers.team_fact(c.place_id) for c in chosen}
    course = engine.plan(HOME, [(c.place_id, c.category) for c in chosen], matrix, depart_at, facts, return_by)
    names = {c.place_id: c.name for c in chosen}
    print(f"출발 {depart_at:%H:%M}")
    for stop in course.stops:
        print(f"- {names[stop.place_id]} {stop.arrive:%H:%M}~{stop.depart:%H:%M} (체류 {stop.dwell.min}분, 추정)")
    print(f"귀가 예상 {course.return_eta:%H:%M}" if course.return_eta else "귀가 예상: 확인 불가")

    step("7. 조건 판정")
    for check in course.checks:
        who = names.get(check.place_id, "코스 전체")
        flag = " ⚠ 귀가 여유 부족" if check.flags else ""
        detail = f" ({check.evidence})" if check.evidence else ""
        source = f" 출처: {check.data_source}" if check.data_source not in ("engine", "none") else ""
        print(f"- {who} · {check.key}: {STATE[check.state]}{detail}{flag}{source}")
    print("\n※ 장소·이동 시간은 지어낸 예시, 추천·코스는 개발 C 목업입니다.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--late", type=int, default=0, help="출발을 몇 분 늦출지(지연 주입 장면)")
    asyncio.run(main(parser.parse_args().late))
