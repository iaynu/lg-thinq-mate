"""사람이 적은 정답표를 읽고 채점하는 규칙. 모두 만든 값이며 실제 정확도와 관계가 없습니다."""
import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from score_truth import CHECKED, Truth, TruePlace, ai_cards, grade, inside, new, read_truth, seconds  # noqa: E402
from app.content_csv import CsvError  # noqa: E402
from test_content_db import Room, live_upstream, settings_for  # noqa: E402

VIDEO = "AbCdEfGhIj1"
HEADER = "장소 이름,다른 이름,시작,끝,나온 방식,메모\n"


def write(tmp_path, body, encoding="utf-8-sig"):
    path = tmp_path / f"시험_{VIDEO}.csv"
    path.write_text(HEADER + body, encoding=encoding)
    return path


def scene(start, end, **extra):
    return {"start_sec": start, "end_sec": end, "estimated": False, **extra}


def test_reads_times_the_way_excel_saves_them():
    assert [seconds(text) for text in ("0:43", "13:06", "31:05:00", "1:02:03", "0:43:00")] == [43, 786, 1865, 3723, 43]
    assert [seconds(text) for text in ("", "43", "일분", "1:2:3:4")] == [None] * 4


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp949"])
def test_rows_of_the_same_place_are_merged(tmp_path, encoding):
    truth = read_truth(write(tmp_path, f"{CHECKED},,0:00,13:23,,\n세미원,세미원 연꽃박물관,1:05,1:20,들름,\n세미원,,9:00,9:30,,입구\n양수역,,0:50,1:00,말로만,\n,,,,,\n", encoding))
    assert (truth.video_id, truth.checked_until, truth.problems) == (VIDEO, 803, [])
    first, second = truth.places
    assert (first.aliases, first.visited, first.spans) == (["세미원 연꽃박물관"], True, [(65, 80), (540, 570)])
    assert not second.visited and second.spans == []


def test_mistakes_are_reported_by_line(tmp_path):
    truth = read_truth(write(tmp_path, f"{CHECKED},,0:00,5:00,,\n가게,,1:20,1:05,들름,\n,,1:00,1:10,,\n가게,,한시,1:10,,\n가게,,1:00,1:10,방문,\n가게,,6:00,6:10,,\n"))
    assert [problem.split(":")[0].split()[0] for problem in truth.problems] == ["3번째", "4번째", "5번째", "6번째", "7번째"]
    with pytest.raises(CsvError, match="첫 줄"):
        path = tmp_path / f"다른_{VIDEO}.csv"
        path.write_text("이름,시각\n가게,1:00\n", encoding="utf-8")
        read_truth(path)


def test_only_visited_places_must_be_found_and_optional_ones_are_not_wrong():
    truth = Truth(VIDEO, 600, [TruePlace("세미원", [], True, [(60, 80)]), TruePlace("두물머리", [], True, [(700, 720)]),
                               TruePlace("양수역", [], False, [])], [])
    cards = [{"name": "세미원", "scenes": [scene(60, 75), scene(300, 315)]}, {"name": "양수역", "scenes": [scene(50, 65, estimated=True)]},
             {"name": "엉뚱한 카페", "scenes": [scene(100, 115)]}, {"name": "나중 카페", "scenes": [scene(650, 665)]}, {"name": "세미원 매점", "scenes": [scene(90, 105)]}]
    result = grade(truth, cards)
    assert (result["recall"], result["missed"]) == (0.5, ["두물머리"])
    assert result["wrong"] == ["엉뚱한 카페"] and result["precision"] == 0.5  # 안 본 구간의 장소는 틀렸다고 세지 않음
    assert result["repeated"] == ["세미원 매점"] and result["f1"] == 0.5
    assert (result["scene_accuracy"], result["first_scene_accuracy"]) == (0.5, 1.0)
    unchecked = grade(Truth(VIDEO, None, truth.places, []), cards)
    assert unchecked["precision"] is None and unchecked["f1"] is None and unchecked["wrong"] == []


def test_scene_share_uses_the_visible_time_and_counts_overlaps_once():
    assert inside(scene(97, 112, visible_start_sec=100, visible_end_sec=104), [(100, 102), (101, 102)]) == 0.5
    assert inside(scene(60, 75), [(0, 10), (200, 300)]) == 0


def test_exact_names_are_paired_before_similar_ones():
    truth = Truth(VIDEO, None, [TruePlace("성심당", [], True, [(0, 9)]), TruePlace("성심당 본점", [], True, [(20, 29)])], [])
    cards = [{"name": "성심당 본점", "scenes": []}, {"name": "성심당", "scenes": []}]
    assert grade(truth, cards)["pairs"] == [["성심당", "성심당"], ["성심당 본점", "성심당 본점"]]


def test_blank_sheet_is_readable_and_never_overwritten(tmp_path):
    path = new(tmp_path, f"https://youtu.be/{VIDEO}", "양평 나들이")
    assert path.name == f"양평-나들이_{VIDEO}.csv"
    assert read_truth(path) == Truth(VIDEO, None, [], [])
    with pytest.raises(CsvError, match="이미"):
        new(tmp_path, VIDEO, "다른 이름")


def test_scoring_reads_the_saved_analysis_without_calling_gemini(tmp_path):
    settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")
    calls = []

    def upstream(request):
        calls.append(request.url.host)
        return live_upstream(request)

    async def cards():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            return await ai_cards(settings, client, VIDEO)

    with pytest.raises(CsvError, match="장소 찾기"):
        asyncio.run(cards())
    assert not calls
    with Room(settings, live_upstream) as room:
        shown = room.analyze(duration_sec=200).json()["candidates"]
    assert asyncio.run(cards()) == shown and set(calls) == {"dapi.kakao.com"}
