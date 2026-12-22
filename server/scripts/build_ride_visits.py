"""주행 화면 장소표 web/demo/visits.json 만들기. 실행: server/ 에서 `python -m scripts.build_ride_visits [--check]`

주행 화면(ride.js)은 장소 이름·좌표·찜·영업시간·실내 여부를 이 표에서 읽는다. 시연 지역 파일의 장소가 하나라도 빠지면
그 장소에서는 근처 찜·야외 비·영업 확인이 동작하지 않으므로, 배포 시나리오가 쓰는 지역 파일 전부에서 만든다.
set은 장소가 속한 시연 데이터다: 화면이 다른 데이터의 장소(서버가 모르는 ID)를 제안하지 않게 한다.
"""

import json
import sys
from pathlib import Path

from travel.providers.fixture import load_fixture

VISITS = Path(__file__).resolve().parents[2] / "web" / "demo" / "visits.json"
SOURCES = (("demo16.json", "near"), ("demo16-spec.json", "near"), ("places216.json", "nation"))


def build() -> str:
    visits = {}
    for name, group in SOURCES:
        data = load_fixture(name)
        for p in data["places"]:
            value = lambda key: (p.get(key) or {}).get("value")
            visits.setdefault(p["place_id"], {
                "name": p["name"], "point": p["location"], "saved": p["place_id"] in data["saved"],
                "hours": value("hours"), "indoor": value("indoor"), "set": group})
    return "{\n" + ",\n".join(json.dumps(k) + ": " + json.dumps(v, ensure_ascii=False) for k, v in visits.items()) + "\n}\n"


def main(args) -> int:
    text = build()
    if "--check" in args:
        return 0 if VISITS.read_text(encoding="utf-8") == text else 1
    VISITS.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
