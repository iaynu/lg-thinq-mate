"""콘텐츠 CSV 읽기·정규화(데이터 구축 스크립트 전용, pandas 필요). 원본 CSV는 읽기만 합니다.

컬럼 이름은 팀 CSV마다 다를 수 있어 별칭으로 맞추고, 맞지 않으면 스크립트의 --map으로 직접 지정합니다.
"""
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .content_repository import (ContentIndex, ContentPlace, ContentScene, ContentVideo, Dataset, representative_window)
from .gilmok_engine import video_id as youtube_id
from .video_places import normalized, safe_https, youtube_url
from .video_timeline import parse_clock

ENCODINGS = ("utf-8-sig", "cp949")
ALIASES = {
    "video_url": ["video_url", "url", "youtube_url", "youtube", "link", "영상url", "영상링크", "영상주소", "유튜브url", "유튜브링크", "링크"],
    "video_id": ["video_id", "videoid", "youtube_id", "영상id", "비디오id"],
    "video_title": ["video_title", "title", "영상제목", "제목", "콘텐츠명", "영상명"],
    "video_duration": ["video_duration", "video_length", "영상길이", "재생시간"],
    "video_file": ["video_file", "file", "file_path", "영상파일"],
    "rights": ["rights", "license", "영상권한", "사용권한"],
    "place_name": ["place_name", "place", "name", "장소명", "장소", "장소이름", "상호명", "상호", "관광지명", "가게명"],
    "region": ["region", "area", "지역", "지역명", "시군구"],
    "category": ["category", "카테고리", "장소카테고리", "분류", "업종", "유형"],
    "address": ["address", "주소", "도로명주소", "소재지"],
    "latitude": ["latitude", "lat", "위도", "y좌표"],
    "longitude": ["longitude", "lng", "lon", "경도", "x좌표"],
    "start": ["start_sec", "start", "start_time", "timestamp", "시작시간", "시작", "등장시간", "타임스탬프"],
    "end": ["end_sec", "end", "end_time", "종료시간", "종료"],
    "thumbnail": ["thumbnail_sec", "대표이미지시간"],
    "photo_url": ["photo_url", "image_url", "image", "사진", "사진url", "이미지", "이미지url"],
    "photo_credit": ["photo_credit", "사진출처", "이미지출처"],
    "description": ["description", "설명", "장소설명", "소개"],
}


class CsvError(Exception):
    pass


def simple(header: str) -> str:
    return re.sub(r"[\s_\-()/]", "", str(header)).casefold()


def read_csv(path: Path) -> tuple[pd.DataFrame, str]:
    """모든 값을 문자열로 읽습니다(장소 ID나 시각이 숫자로 바뀌지 않게)."""
    raw = path.read_bytes()
    encodings = ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ENCODINGS
    for encoding in encodings:
        try:
            frame = pd.read_csv(path, dtype=str, encoding=encoding, keep_default_na=False, skipinitialspace=True)
        except UnicodeDecodeError:
            continue
        except (pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
            raise CsvError(f"{path.name}: CSV 형식이 올바르지 않습니다({exc}).") from exc
        return frame.apply(lambda column: column.str.strip()), encoding
    raise CsvError(f"{path.name}: 인코딩을 알 수 없습니다. UTF-8 또는 CP949로 저장해 주세요.")


def map_columns(headers, overrides: dict[str, str] | None = None) -> dict[str, str]:
    """표준 이름 → 실제 컬럼명. 같은 컬럼을 두 번 쓰지 않습니다."""
    found, by_name = {}, {simple(header): header for header in headers}
    for field_name, header in (overrides or {}).items():
        if field_name not in ALIASES or header not in list(headers):
            raise CsvError(f"컬럼 지정이 올바르지 않습니다: {field_name}={header}")
        found[field_name] = header
    for field_name, names in ALIASES.items():
        if field_name in found:
            continue
        header = next((by_name[simple(name)] for name in names if simple(name) in by_name and by_name[simple(name)] not in found.values()), None)
        if header:
            found[field_name] = header
    return found


def identifiers(row: dict) -> tuple[str, str] | None:
    """(영상 ID, 종류). YouTube 주소나 ID가 우선이고, 없으면 영상 파일 이름을 씁니다."""
    found = youtube_id(re.sub(r"^http://", "https://", row.get("video_url", "")))
    if found:
        return found, "youtube"
    if row.get("video_file"):
        stem = re.sub(r"[^A-Za-z0-9_-]", "_", Path(row["video_file"]).stem)[:80]
        return (stem, "file") if stem.strip("_") else None
    if not row.get("video_url") and re.fullmatch(r"[A-Za-z0-9_-]{11}", row.get("video_id", "")):
        return row["video_id"], "youtube"
    return None


def inspect(frame: pd.DataFrame, columns: dict[str, str]) -> dict:
    """원본 상태 그대로의 품질 요약."""
    rows = [{key: record[header] for key, header in columns.items()} for record in frame.to_dict("records")]
    ids = [identifiers(row) for row in rows]
    pairs = [(found[0], normalized(row.get("place_name", "")), row.get("start", "")) for found, row in zip(ids, rows)
             if found and row.get("place_name")]
    per_video: dict[str, set] = {}
    for video, place, _ in pairs:
        per_video.setdefault(video, set()).add(place)
    blank = (frame == "").sum()
    return {
        "rows": len(frame), "columns": list(map(str, frame.columns)), "mapping": columns,
        "has": {key: key in columns for key in ("video_url", "video_id", "place_name", "category", "address", "latitude", "longitude",
                                                "start", "end", "photo_url")},
        "missing_values": {str(key): int(value) for key, value in blank.items() if value},
        "duplicate_rows": int(frame.duplicated().sum()), "duplicate_scenes": len(pairs) - len(set(pairs)),
        "rows_without_video": sum(found is None for found in ids), "rows_without_place": sum(not row.get("place_name") for row in rows),
        "videos": len(per_video), "places_per_video": {key: len(value) for key, value in per_video.items()},
    }


def number(text: str) -> float | None:
    try:
        return float(text) if text else None
    except ValueError:
        return None


def place_key(name: str, where: str) -> str:
    return "place_" + hashlib.sha1(f"{normalized(name)}|{normalized(where)}".encode()).hexdigest()[:10]


@dataclass
class Normalized:
    index: ContentIndex
    skipped: list[dict] = field(default_factory=list)  # 버린 줄과 이유
    untimed: dict[str, list[str]] = field(default_factory=dict)  # 영상 ID → 등장 시간이 없어 찾아야 하는 장소 ID


def normalize(frame: pd.DataFrame, columns: dict[str, str], dataset: Dataset) -> Normalized:
    """CSV를 영상·장소·장면으로 나눕니다. CSV에 시각이 있어도 검수 전이므로 pending입니다."""
    if "place_name" not in columns or not {"video_url", "video_id", "video_file"} & set(columns):
        raise CsvError("영상 주소(또는 ID·파일)와 장소명 컬럼이 필요합니다. --map으로 지정해 주세요. "
                       f"실제 컬럼: {', '.join(map(str, frame.columns))}")
    result = Normalized(ContentIndex(dataset=dataset))
    videos, places, seen = {}, {}, set()
    for line, record in enumerate(frame.to_dict("records"), start=2):
        row = {key: record[header] for key, header in columns.items()}
        found = identifiers(row)
        name = row.get("place_name", "")
        if not found or not name:
            result.skipped.append({"line": line, "reason": "영상 주소를 읽을 수 없음" if not found else "장소명 없음"})
            continue
        video, kind = found
        start, end = parse_clock(row.get("start", "")) if row.get("start") else None, parse_clock(row.get("end", "")) if row.get("end") else None
        identifier = place_key(name, row.get("address") or row.get("region", ""))
        if (video, identifier, start) in seen:
            result.skipped.append({"line": line, "reason": "중복"})
            continue
        seen.add((video, identifier, start))
        entry = videos.setdefault(video, ContentVideo(
            content_id=f"content_{video}", video_id=video, source_type=kind, video_url=youtube_url(video) if kind == "youtube" else None,
            file_path=row.get("video_file") or None if kind == "file" else None))
        entry.video_title = entry.video_title or row.get("video_title", "")
        entry.rights = entry.rights or row.get("rights", "")
        entry.duration_sec = entry.duration_sec or (parse_clock(row["video_duration"]) or None if row.get("video_duration") else None)
        lat, lng = number(row.get("latitude", "")), number(row.get("longitude", ""))
        if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            lat = lng = None
        photo = row.get("photo_url", "")
        places.setdefault(identifier, ContentPlace(
            place_id=identifier, place_name=name, region=row.get("region", ""), category=row.get("category") or "장소",
            address=row.get("address") or None, latitude=lat, longitude=lng, description=row.get("description", ""),
            photo_url=photo if safe_https(photo) else None, photo_credit=row.get("photo_credit", "")))
        window = representative_window(start, end if end is not None else start + 15, parse_clock(row.get("thumbnail", "")) if row.get("thumbnail") else None,
                                       entry.duration_sec) if start is not None else None
        if not window:
            if start is not None:
                result.skipped.append({"line": line, "reason": "등장 시간이 올바르지 않아 다시 찾아야 함"})
            waiting = result.untimed.setdefault(video, [])
            if identifier not in waiting:
                waiting.append(identifier)
            continue
        result.index.scenes.append(ContentScene(
            scene_id=f"scene_{video}_{identifier[6:]}_{int(window[0])}", video_id=video, place_id=identifier, start_sec=window[0],
            end_sec=window[1], thumbnail_sec=window[2], localized_by="csv"))
    result.index.videos, result.index.places = list(videos.values()), list(places.values())
    return result
