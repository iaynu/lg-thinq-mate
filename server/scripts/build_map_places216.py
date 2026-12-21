"""화면 지도(web/demo/map.js)의 216곳 핀 좌표 표(PLACES216)를 places216.json에서 만든다.

화면 지도는 장소 ID로 좌표를 찾는다(계약 PlaceSummary에는 좌표 칸이 없다). 216곳 시연 장소의 좌표는
server/travel/fixtures/places216.json의 places[].location에 있으므로, 거기서 [경도, 위도]를 뽑아 map.js의
`// BEGIN PLACES216` ~ `// END PLACES216` 사이를 다시 쓴다. 손으로 고치지 않는다.

    python scripts/build_map_places216.py          # map.js를 다시 쓴다(server/에서)
    python scripts/build_map_places216.py --check  # map.js의 표가 places216.json과 같은지만 본다
"""

import json
import re
import sys
from pathlib import Path
from typing import List

SERVER = Path(__file__).resolve().parents[1]
FIXTURE = SERVER / "travel" / "fixtures" / "places216.json"
MAP_JS = SERVER.parent / "web" / "demo" / "map.js"
BEGIN = "  // BEGIN PLACES216 (server/scripts/build_map_places216.py가 만든다. 손으로 고치지 않는다)"
END = "  // END PLACES216"
_BLOCK = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), re.S)


def rows() -> List[str]:
    places = json.loads(FIXTURE.read_text(encoding="utf-8"))["places"]
    out = []
    for place in places:
        loc = place["location"]
        out.append('    "%s": [%s, %s],' % (place["place_id"], repr(round(float(loc["lng"]), 6)), repr(round(float(loc["lat"]), 6))))
    return out


def block() -> str:
    return BEGIN + "\n  var PLACES216 = {\n" + "\n".join(rows()) + "\n  };\n" + END


def render(text: str) -> str:
    if not _BLOCK.search(text):
        raise SystemExit("map.js에 BEGIN PLACES216 ~ END PLACES216 자리가 없다")
    return _BLOCK.sub(lambda _m: block(), text, count=1)


def main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raw = MAP_JS.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    new = render(text)
    if "--check" in argv:
        same = new == text
        print("같음" if same else "다름: python scripts/build_map_places216.py로 다시 만드세요")
        return 0 if same else 1
    MAP_JS.write_bytes((new.replace("\n", "\r\n") if crlf else new).encode("utf-8"))
    print("썼다: %s (%d곳)" % (MAP_JS, len(rows())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
