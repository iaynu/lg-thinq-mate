"""콘텐츠 DB 스크립트가 함께 쓰는 준비 코드(경로, CSV 찾기, 공통 인자)."""
import argparse
import hashlib
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.stdout.reconfigure(encoding="utf-8")

from app.config import PROJECT_ROOT, Settings  # noqa: E402
from app.content_builder import now  # noqa: E402
from app.content_csv import CsvError, Normalized, map_columns, normalize, read_csv  # noqa: E402
from app.content_repository import Dataset  # noqa: E402

SKIP = {"node_modules", ".venv", ".runtime", ".git", "dist", "__pycache__", ".pytest_cache"}


def find_csv(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*.csv") if not SKIP & set(path.relative_to(folder).parts))


def csv_arguments(parser: argparse.ArgumentParser):
    parser.add_argument("--csv", help="콘텐츠 CSV. 생략하면 content_db/raw에서 찾습니다.")
    parser.add_argument("--map", action="append", default=[], metavar="표준이름=컬럼명", help="컬럼을 직접 지정합니다(여러 번 가능).")
    parser.add_argument("--video", help="처리할 YouTube 영상 ID. 생략하면 첫 영상 하나입니다.")


def choose_csv(settings: Settings, given: str | None) -> Path:
    if given:
        path = Path(given).resolve()
        if not path.is_file():
            raise CsvError(f"CSV를 찾지 못했습니다: {path}")
        return path
    found = find_csv(settings.project_path(settings.content_db_dir) / "raw")
    if len(found) != 1:
        raise CsvError("content_db/raw에 콘텐츠 CSV가 없습니다. 팀 CSV를 넣거나, 기능만 확인하려면 "
                       "--csv content_db/sample/yangpyeong_sample.csv를 지정해 주세요." if not found else
                       "CSV가 여러 개입니다. --csv로 하나를 지정해 주세요: " + ", ".join(path.name for path in found))
    return found[0]


def load(settings: Settings, args) -> tuple[Path, Normalized]:
    path = choose_csv(settings, args.csv)
    overrides = dict(item.split("=", 1) for item in args.map if "=" in item)
    frame, _ = read_csv(path)
    # content_db/raw에 있는 파일만 팀 데이터로 봅니다. 나머지는 표본으로 표시합니다.
    raw = (settings.project_path(settings.content_db_dir) / "raw").resolve()
    shown = path.relative_to(PROJECT_ROOT).as_posix() if path.is_relative_to(PROJECT_ROOT) else path.name
    dataset = Dataset(kind="csv" if raw in path.parents else "sample", source=shown,
                      sha256=hashlib.sha256(path.read_bytes()).hexdigest(), built_at=now())
    return path, normalize(frame, map_columns(frame.columns, overrides), dataset)


def select(normalized: Normalized, video_id: str | None, every: bool = False) -> list:
    videos = normalized.index.videos
    if every:
        return videos
    chosen = [video for video in videos if video.video_id == video_id] if video_id else videos[:1]
    if not chosen:
        raise CsvError("CSV에 해당 영상이 없습니다.")
    return chosen
