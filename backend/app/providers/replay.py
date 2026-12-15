"""녹화 응답(fixture). 키 없이 혼자 개발·테스트하고, 시연 날 네트워크가 끊겼을 때 쓰는 경로입니다(C-9).

파일 하나가 함수 하나입니다: search_places.json, route_matrix.json, weather.json.
각 줄은 {"request": 요청, "response": 응답}이고, 요청이 같으면 그 응답을 돌려줍니다.
"""
import json
from pathlib import Path

from .types import ProviderUnavailable


class Fixtures:
    def __init__(self, directory: Path):
        self.directory = directory
        self.cache: dict[str, list[dict]] = {}

    def rows(self, name: str) -> list[dict]:
        if name not in self.cache:
            path = self.directory / f"{name}.json"
            self.cache[name] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        return self.cache[name]

    def find(self, name: str, request: dict):
        for row in self.rows(name):
            if row.get("request") == request:
                return row["response"]
        raise ProviderUnavailable(f"{name}: 이 요청의 녹화 응답이 없습니다. {json.dumps(request, ensure_ascii=False)}")

    def record(self, name: str, request: dict, response):
        rows = [row for row in self.rows(name) if row.get("request") != request]
        rows.append({"request": request, "response": response})
        self.cache[name] = rows
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
