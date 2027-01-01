"""시연 서버가 쓸 합친 소리 목록 tts/pregen_texts_all.txt를 만든다(unified 목록 + 열거 목록).

서버는 TTS_PREGEN_TEXTS로 목록 파일 하나만 받는다. 통합 시연(unified·llm-unified)이 쓰는 pregen_texts_unified.txt와
장소 이름·시각 조합을 열거한 pregen_texts_enumerated.txt의 줄을 그대로 이어 붙인다(같은 줄은 한 번만). 소리는 만들지 않는다.

    python scripts/make_all_pregen_texts.py          # 다시 쓴다(server/에서)
    python scripts/make_all_pregen_texts.py --check  # 지금 파일이 두 목록을 이은 것과 같은지만 본다

두 원본 목록을 고친 뒤에는 이 스크립트로 다시 만든다(원본은 make_unified_pregen_texts.py, enumerate_pregen_texts.py가 만든다).
"""

import sys
from pathlib import Path
from typing import List

SERVER = Path(__file__).resolve().parents[1]
SOURCES = [SERVER / "tts" / "pregen_texts_unified.txt", SERVER / "tts" / "pregen_texts_enumerated.txt",
           SERVER / "tts" / "pregen_texts_eol_gap.txt", SERVER / "tts" / "pregen_texts_eol_fixed.txt"]
TARGET = SERVER / "tts" / "pregen_texts_all.txt"
HEADER = """# 시연 서버 합친 소리 목록: pregen_texts_unified.txt와 pregen_texts_enumerated.txt의 줄을 이은 것(같은 줄은 한 번만).
# scripts/make_all_pregen_texts.py가 만든다. 손으로 고치지 않는다(두 목록을 고친 뒤 다시 만든다).
# 쓰는 법: python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_all.txt   (비용 발생, 주인이 실행. 이미 만든 파일은 건너뛴다)
#          서버에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_all.txt (start-demo.ps1의 unified·llm-unified가 준다)
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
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
        print("같음" if same else "다름: python scripts/make_all_pregen_texts.py로 다시 만드세요")
        return 0 if same else 1
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    print("썼다: %s (%d줄)" % (TARGET, len(body_lines())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
