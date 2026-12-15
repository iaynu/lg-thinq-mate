"""콘텐츠 CSV를 찾아 구조와 품질을 확인합니다. 원본은 읽기만 하고, Gemini를 부르지 않습니다.

    .venv\\Scripts\\python.exe backend\\scripts\\inspect_content_db.py
    .venv\\Scripts\\python.exe backend\\scripts\\inspect_content_db.py --csv content_db\\raw\\파일.csv --map place_name=장소
"""
import argparse
import json

from content_cli import PROJECT_ROOT, CsvError, Settings, csv_arguments, find_csv, map_columns, read_csv
from app.content_csv import inspect


def main() -> int:
    parser = argparse.ArgumentParser()
    csv_arguments(parser)
    args = parser.parse_args()
    paths = [PROJECT_ROOT / args.csv] if args.csv else find_csv(PROJECT_ROOT)
    reports, failed = [], False
    for path in paths:
        try:
            frame, encoding = read_csv(path)
            columns = map_columns(frame.columns, dict(item.split("=", 1) for item in args.map if "=" in item))
            reports.append({"path": path.relative_to(PROJECT_ROOT).as_posix() if path.is_relative_to(PROJECT_ROOT) else path.name,
                            "encoding": encoding, **inspect(frame, columns)})
        except (CsvError, OSError) as exc:
            failed = True
            reports.append({"path": path.name, "error": str(exc)})
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    raw = Settings().project_path(Settings().content_db_dir) / "raw"
    if not find_csv(raw):
        print("\n안내: content_db/raw에 팀 콘텐츠 CSV가 없습니다. 필요한 컬럼은 docs/CONTENT_DB_SCHEMA.md를 확인해 주세요.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
