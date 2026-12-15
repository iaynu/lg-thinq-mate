"""관광공사·카카오 '확인 필요' 장소를 사람이 엑셀에서 O/X로 판단하는 표(CSV)와, 그 답을 적재 데이터에 반영하는 규칙입니다.

카카오 검색 결과는 저장하지 않으므로(R-11) 표에는 카카오 장소 이름 대신 place_id로 만든 지도 링크만 적습니다.
"""
import csv
import io
import re

from ..providers import TourPlace

COLUMNS = ["번호", "관광공사 이름", "종류", "주소", "카카오맵(눌러서 확인)", "같은 곳(O/X)", "메모"]
NUMBER, LINK, ANSWER, NOTE = COLUMNS[0], COLUMNS[4], COLUMNS[5], COLUMNS[6]
KIND = {"attraction": "관광지", "culture": "문화시설", "leports": "레포츠", "shopping": "쇼핑", "food": "음식점"}
YES, NO = {"o", "ㅇ", "○", "〇"}, {"x", "ㅌ", "×", "✕"}

Pair = tuple[str, str]  # (관광공사 content_id, 카카오 place_id)


def sheet(places: list[TourPlace], kept: dict[Pair, dict] | None = None) -> tuple[str, int]:
    """확인표 내용과 줄 수. 이미 적어 둔 답과 메모(kept)는 그대로 옮깁니다."""
    out, count = io.StringIO(newline=""), 0
    writer = csv.DictWriter(out, COLUMNS)
    writer.writeheader()
    for place in places:
        for place_id in place.maybe_place_ids if place.link == "unsure" else []:
            before = (kept or {}).get((place.content_id, place_id), {})
            url = f"https://place.map.kakao.com/{place_id}"
            writer.writerow(dict(zip(COLUMNS, (
                place.content_id, place.name, KIND[place.kind], place.address,
                f'=HYPERLINK("{url}")',  # 엑셀에서 바로 누를 수 있게 합니다. CSV로 다시 저장하면 주소만 남습니다.
                before.get(ANSWER, ""), before.get(NOTE, "")))))
            count += 1
    return out.getvalue(), count


def read_rows(rows: list[dict]) -> dict[Pair, dict]:
    """(번호, place_id) → 줄. 링크가 수식이든 주소든 place_id를 읽습니다."""
    found = {}
    for row in rows:
        place_id = re.search(r"place\.map\.kakao\.com/(\d+)", row.get(LINK, ""))
        if row.get(NUMBER) and place_id:
            found[row[NUMBER], place_id[1]] = row
    return found


def decide(places: list[TourPlace], rows: dict[Pair, dict]) -> tuple[list[TourPlace], list[str]]:
    """답을 반영한 새 목록과 잘못 적은 곳. O가 하나면 잇고, 모두 X면 카카오에 없는 곳으로, 빈칸이 남으면 확인 필요로 둡니다."""
    answers, problems = {}, []
    for (content_id, place_id), row in rows.items():
        text = row.get(ANSWER, "").strip().casefold()
        if text and text not in YES | NO:
            problems.append(f"{row.get(COLUMNS[1], content_id)}: '{row[ANSWER]}' 대신 O나 X를 적어 주세요.")
        elif text:
            answers.setdefault(content_id, {})[place_id] = text in YES
    result = []
    for place in places:
        # 표를 만든 뒤 데이터가 바뀌었을 수 있어, 지금도 확인이 필요한 후보의 답만 씁니다.
        mine = {key: same for key, same in answers.get(place.content_id, {}).items() if key in place.maybe_place_ids}
        same = [place_id for place_id, yes in mine.items() if yes]
        if place.link != "unsure" or not mine:
            result.append(place)
        elif len(same) > 1:
            problems.append(f"{place.name}: O가 {len(same)}개입니다. 가장 맞는 한 곳에만 O를 적어 주세요.")
            result.append(place)
        elif same:
            result.append(place.model_copy(update={"link": "linked", "place_id": same[0], "maybe_place_ids": [], "reviewed": True}))
        else:
            left = [place_id for place_id in place.maybe_place_ids if place_id not in mine]
            result.append(place.model_copy(update={"link": "unsure" if left else "none", "maybe_place_ids": left, "reviewed": not left}))
    return result, problems
