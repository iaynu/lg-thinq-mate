"""통합 시연(서버 하나, TRAVEL_DEMO_SCENARIO=unified)의 미리 만들 소리 목록 tts/pregen_texts_unified.txt를 만든다.

서버는 TTS_PREGEN_TEXTS로 목록 파일 하나만 받는다. 통합 서버는 명세 장면(/spec)과 216곳 장면을 함께 내므로 두 목록
(tts/pregen_texts_spec.txt, tts/pregen_texts_places216.txt)의 줄을 그대로 이어 붙인다(같은 줄은 한 번만). 소리는 만들지 않는다.

    python scripts/make_unified_pregen_texts.py          # 다시 쓴다(server/에서)
    python scripts/make_unified_pregen_texts.py --check  # 지금 파일이 두 목록을 이은 것과 같은지만 본다
"""

import sys
from pathlib import Path
from typing import List

SERVER = Path(__file__).resolve().parents[1]
SOURCES = [SERVER / "tts" / "pregen_texts_spec.txt", SERVER / "tts" / "pregen_texts_places216.txt"]
TARGET = SERVER / "tts" / "pregen_texts_unified.txt"
HEADER = """# 통합 시연(TRAVEL_DEMO_SCENARIO=unified) 소리 목록: pregen_texts_spec.txt와 pregen_texts_places216.txt의 줄을 이은 것.
# scripts/make_unified_pregen_texts.py가 만든다. 손으로 고치지 않는다(두 목록을 고친 뒤 다시 만든다).
# 쓰는 법: python -m scripts.pregen_tts --run --texts tts/pregen_texts_unified.txt   (비용 발생, 주인이 실행)
#          서버에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_unified.txt
"""


def body_lines() -> List[str]:
    out: dict = {}
    for path in SOURCES:
        for line in path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if text and not text.startswith("#"):
                out.setdefault(text, None)
    return list(out)


def render() -> str:
    return HEADER + "".join(line + "\n" for line in body_lines())


def main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    text = render()
    if "--check" in argv:
        same = TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text
        print("같음" if same else "다름: python scripts/make_unified_pregen_texts.py로 다시 만드세요")
        return 0 if same else 1
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    print("썼다: %s (%d줄)" % (TARGET, len(body_lines())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
