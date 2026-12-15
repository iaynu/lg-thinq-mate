"""사람이 적은 영상 정답표(CSV)로 '영상 속 장소 찾기'의 정확도를 잽니다. Gemini는 부르지 않습니다.

    .venv\\Scripts\\python.exe backend\\scripts\\score_truth.py new 영상링크 이름   # 빈 정답표 만들기
    .venv\\Scripts\\python.exe backend\\scripts\\score_truth.py check              # 잘못 적은 곳 찾기
    .venv\\Scripts\\python.exe backend\\scripts\\score_truth.py score              # 채점

화면에서 이미 분석한 영상의 저장된 결과를 채점합니다. 사용자가 화면에서 고친 장면은 반영하지 않고 AI의 원래 결과만 봅니다.
작성 방법은 experiments/truth/README.md에 있습니다.
"""
import argparse
import asyncio
import csv
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from content_cli import CsvError, Settings, now, read_csv
from app.content_repository import ContentRepository
from app.gilmok_engine import video_id
from app.video_analysis import VideoAnalyzer
from app.video_places import normalized
from app.video_scene import names_match
from app.video_timeline import parse_clock

COLUMNS = ["장소 이름", "다른 이름", "시작", "끝", "나온 방식", "메모"]
CHECKED = "[여기까지 다 봄]"
KINDS = ("들름", "지나감", "말로만")
BLANK_ROWS = 30
SAME_SCENE = 0.5  # AI 장면의 절반 이상이 정답 시간 안에 있으면 맞은 장면


@dataclass
class TruePlace:
    name: str
    aliases: list[str]
    visited: bool = False
    spans: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class Truth:
    video_id: str
    checked_until: float | None
    places: list[TruePlace]
    problems: list[str]


def seconds(text: str) -> float | None:
    """'1:05'를 초로 바꿉니다. 엑셀은 31:05를 '31:05:00'으로 저장하므로 끝의 ':00'은 초가 아니라 엑셀이 붙인 값으로 봅니다."""
    parts = text.split(":")
    if not all(re.fullmatch(r"\d+(\.\d+)?", part) for part in parts) or len(parts) not in (2, 3):
        return None
    if len(parts) == 3 and float(parts[2]) == 0:
        parts = parts[:2]
    return parse_clock(":".join(parts))


def read_truth(path: Path) -> Truth:
    frame, _ = read_csv(path)
    missing = [name for name in COLUMNS[:5] if name not in frame.columns]
    if missing:
        raise CsvError(f"{path.name}: 첫 줄의 칸 이름이 없습니다({', '.join(missing)}). 첫 줄은 지우지 마세요.")
    identifier = path.stem[-11:]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", identifier):
        raise CsvError(f"{path.name}: 파일 이름 끝의 영상 ID 11자리를 바꾸지 마세요.")
    checked, places, problems = None, {}, []
    for number, row in enumerate(frame.to_dict("records"), start=2):
        name, start, end, kind = (row[key] for key in ("장소 이름", "시작", "끝", "나온 방식"))
        if name == CHECKED:
            checked = seconds(end) if end else None
            if end and checked is None:
                problems.append(f"{number}번째 줄: '{end}'를 시간으로 읽을 수 없어요. 13:23처럼 적어 주세요.")
            continue
        if not any(row[key] for key in COLUMNS[:5]):
            continue
        if not name:
            problems.append(f"{number}번째 줄: 장소 이름이 비어 있어요.")
            continue
        kind = kind or KINDS[0]
        if kind not in KINDS:
            problems.append(f"{number}번째 줄: 나온 방식은 {', '.join(KINDS)} 중 하나로 적어 주세요(지금 '{kind}').")
            continue
        span = (seconds(start), seconds(end))
        if None in span:
            problems.append(f"{number}번째 줄 {name}: 시작과 끝을 1:05처럼 적어 주세요(지금 '{start}', '{end}').")
            continue
        if span[1] <= span[0]:
            problems.append(f"{number}번째 줄 {name}: 끝 시간이 시작보다 뒤여야 해요.")
            continue
        if checked is not None and span[0] > checked:
            problems.append(f"{number}번째 줄 {name}: '{CHECKED}'에 적은 시각보다 뒤에 나와요.")
        place = places.setdefault(normalized(name), TruePlace(name, []))
        place.aliases += [alias.strip() for alias in re.split(r"[,/;]", row["다른 이름"]) if alias.strip()]
        place.visited |= kind == KINDS[0]
        if kind != KINDS[2]:  # 말로만 나온 시각에는 장소가 화면에 보이지 않습니다.
            place.spans.append(span)
    return Truth(identifier, checked, list(places.values()), problems)


def pair(truths: list[TruePlace], cards: list[dict]) -> dict[int, int]:
    """정답 번호 → AI 후보 번호. 이름이 똑같은 것을 먼저, 한쪽이 다른 쪽을 품는 것을 나중에 짝지어 하나씩만 씁니다."""
    found, used = {}, set()
    for same in (lambda a, b: normalized(a) == normalized(b), names_match):
        for index, truth in enumerate(truths):
            if index in found:
                continue
            hit = next((number for number, card in enumerate(cards) if number not in used
                        and any(same(name, card["name"]) for name in (truth.name, *truth.aliases))), None)
            if hit is not None:
                found[index] = hit
                used.add(hit)
    return found


def inside(scene: dict, spans: list[tuple[float, float]]) -> float:
    """AI 장면 가운데 정답 시간에 들어 있는 비율. 15초로 늘려 재생하는 장면은 AI가 장소가 보인다고 한 시각만 봅니다."""
    start, end = scene.get("visible_start_sec", scene["start_sec"]), scene.get("visible_end_sec", scene["end_sec"])
    covered, reach = 0.0, start
    for first, last in sorted(spans):  # 겹치게 적은 정답 시간을 두 번 세지 않습니다.
        first = max(first, reach)
        if min(last, end) > first:
            covered += min(last, end) - first
            reach = min(last, end)
    return covered / (end - start) if end > start else 0.0


def ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def grade(truth: Truth, cards: list[dict]) -> dict:
    """들른 곳만 '찾아야 하는 곳'으로 셉니다. 지나가거나 말로만 나온 곳은 AI가 찾아도 틀린 것이 아니고, 못 찾아도 놓친 것이 아닙니다."""
    pairs = pair(truth.places, cards)
    visited = [index for index, place in enumerate(truth.places) if place.visited]
    hits = [index for index in visited if index in pairs]
    matched_cards = set(pairs.values())
    wrong, repeated = [], []
    for number, card in enumerate(cards):
        if number in matched_cards:
            continue
        first = min((scene["start_sec"] for scene in card["scenes"]), default=0)
        if any(names_match(name, card["name"]) for place in truth.places for name in (place.name, *place.aliases)):
            repeated.append(card["name"])
        elif truth.checked_until is not None and first <= truth.checked_until:
            wrong.append(card["name"])
    scenes = []
    for index, number in pairs.items():
        for order, scene in enumerate(scene for scene in cards[number]["scenes"] if not scene["estimated"]):
            if truth.checked_until is None or scene["start_sec"] <= truth.checked_until:
                share = inside(scene, truth.places[index].spans)
                scenes.append({"place": truth.places[index].name, "first": order == 0, "start_sec": scene["start_sec"], "end_sec": scene["end_sec"],
                               "inside": round(share, 2), "correct": share >= SAME_SCENE})
    counts = {"visited": len(visited), "found": len(hits), "wrong": len(wrong) if truth.checked_until is not None else None,
              "scenes": len(scenes), "scenes_correct": sum(scene["correct"] for scene in scenes),
              "first_scenes": sum(scene["first"] for scene in scenes), "first_scenes_correct": sum(scene["first"] and scene["correct"] for scene in scenes)}
    return {"video_id": truth.video_id, "checked_until_sec": truth.checked_until, "counts": counts, **rates(counts),
            "pairs": [[truth.places[index].name, cards[number]["name"]] for index, number in sorted(pairs.items())],
            "missed": [truth.places[index].name for index in visited if index not in pairs], "wrong": wrong, "repeated": repeated, "scenes": scenes}


def rates(counts: dict) -> dict:
    """정밀도는 사람이 그 범위를 끝까지 봤을 때만(wrong을 셀 수 있을 때만) 계산합니다."""
    recall = ratio(counts["found"], counts["visited"])
    precision = None if counts["wrong"] is None else ratio(counts["found"], counts["found"] + counts["wrong"])
    return {"recall": recall, "precision": precision,
            "f1": round(2 * precision * recall / (precision + recall), 3) if precision and recall else None,
            "scene_accuracy": ratio(counts["scenes_correct"], counts["scenes"]),
            "first_scene_accuracy": ratio(counts["first_scenes_correct"], counts["first_scenes"])}


async def ai_cards(settings: Settings, client: httpx.AsyncClient, identifier: str) -> list[dict]:
    """화면에 나오는 것과 같은 AI 후보. 저장된 분석이 없으면 유료 호출을 하지 않고 멈춥니다."""
    analyzer = VideoAnalyzer(settings, ContentRepository(settings))
    saved = analyzer.cached().get(analyzer.cache_key(identifier))
    if not saved or saved["scenes"] is None:
        raise CsvError(f"{identifier}: 저장된 분석이 없거나 덜 끝났습니다. 길목 화면에서 이 영상의 장소 찾기를 먼저 실행해 주세요.")
    return (await analyzer.live(client, identifier, None))["candidates"]


def new(folder: Path, link: str, label: str) -> Path:
    identifier = video_id(link) or (link if re.fullmatch(r"[A-Za-z0-9_-]{11}", link) else None)
    if not identifier:
        raise CsvError("공개 YouTube 영상의 링크가 필요합니다.")
    used = next((path for path in folder.glob(f"*_{identifier}.csv")), None)
    if used:
        raise CsvError(f"이 영상의 정답표가 이미 있습니다: {used.name}")  # 적어 둔 정답을 덮어쓰지 않습니다.
    path = folder / f"{re.sub(r'[^0-9A-Za-z가-힣]+', '-', label).strip('-') or '영상'}_{identifier}.csv"
    folder.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        writer.writerow([CHECKED, "", "0:00", "", "", "끝 칸에 어디까지 봤는지 적어 주세요"])
        writer.writerows([[""] * len(COLUMNS)] * BLANK_ROWS)
    return path


def percent(value: float | None) -> str:
    return "계산 안 함" if value is None else f"{value:.0%}"


async def score_all(settings: Settings, truths: list[Truth]) -> dict:
    async with httpx.AsyncClient() as client:
        videos = [grade(truth, await ai_cards(settings, client, truth.video_id)) for truth in truths]
    total = {key: None if any(video["counts"][key] is None for video in videos) else sum(video["counts"][key] for video in videos)
             for key in videos[0]["counts"]}
    return {"at": now(), "experiment": "human_truth", "model": settings.gilmok_gemini_model, "videos": videos, "total": {"counts": total, **rates(total)}}


def main(args) -> int:
    settings = Settings()
    folder = settings.project_path(settings.experiment_log_dir).parent / "truth"
    if args.command == "new":
        if not args.link:
            raise CsvError("영상 링크를 함께 적어 주세요.")
        print(f"만들었습니다: {new(folder, args.link, args.label)}")
        return 0
    truths = []
    for path in sorted(folder.glob("*.csv")):
        if path.stem.startswith("예시"):
            continue
        truth = read_truth(path)
        print(f"{path.name}: 장소 {len(truth.places)}곳(들른 곳 {sum(place.visited for place in truth.places)}곳)")
        for problem in truth.problems:
            print(f"  - {problem}")
        if truth.places and truth.checked_until is None:
            print(f"  - '{CHECKED}' 줄의 끝 칸이 비어 있어, AI가 잘못 찾은 곳의 비율(정밀도)은 계산하지 않아요.")
        if truth.places:
            truths.append(truth)
    if not truths:
        print("아직 적힌 정답이 없습니다.")
        return 1
    if any(truth.problems for truth in truths):
        print("위의 줄을 고친 뒤 다시 실행해 주세요.")
        return 1
    if args.command == "check":
        print("채점할 수 있습니다.")
        return 0
    report = asyncio.run(score_all(settings, truths))
    for video in [*report["videos"], {"video_id": "전체", **report["total"]}]:
        counts = video["counts"]
        print(f"\n[{video['video_id']}] 들른 곳 {counts['visited']}곳 중 {counts['found']}곳 찾음({percent(video['recall'])}) · "
              f"정밀도 {percent(video['precision'])} · 장면 {counts['scenes']}개 중 {counts['scenes_correct']}개 맞음({percent(video['scene_accuracy'])})")
        for key, title in (("missed", "놓친 곳"), ("wrong", "정답에 없는 곳"), ("repeated", "같은 이름으로 한 번 더 나온 곳(채점 제외)")):
            if video.get(key):
                print(f"  {title}: {', '.join(video[key])}")
        if video.get("pairs"):
            print("  짝지은 이름(정답=AI): " + ", ".join("=".join(names) for names in video["pairs"]))
    path = settings.project_path(settings.experiment_log_dir) / f"truth_{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n영상 {len(truths)}편의 표본입니다. 저장: {path}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["new", "check", "score"])
    parser.add_argument("link", nargs="?", help="new에서 정답표를 만들 YouTube 링크")
    parser.add_argument("label", nargs="?", default="영상", help="파일 이름에 붙일 말(예: 양평)")
    try:
        raise SystemExit(main(parser.parse_args()))
    except CsvError as error:
        print(error)
        raise SystemExit(1)
