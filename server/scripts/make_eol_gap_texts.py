"""1/6 TTS 종료 대비 빈 곳 목록 tts/pregen_texts_eol_gap.txt를 만든다(docs/iaynu/tts-eol-gaps.md).

tests/test_tts_eol_gaps.py가 발화 모음을 턴으로 돌려 찾은 "소리 목록에 없던 문장"의 종류를 서버 코드 값으로 늘어놓는다. 소리는 만들지 않는다.

    python scripts/make_eol_gap_texts.py          # 다시 쓴다(server/에서)
    python scripts/make_eol_gap_texts.py --check  # 지금 파일이 다시 만든 것과 같은지만 본다

1) 시각 되읽기 "{도착은|돌아오는 시각은} {시각}까지로 할게요."(조건을 시각으로 바꾼 응답의 첫 문장): 0:00~23:45를 15분 간격으로.
   문장 글은 app.times.readback이 만든 것과 같다(서버와 같은 함수로 만든다).
2) 오전·오후 되묻기 "{첫째}, {둘째}?"(말이 "3시"처럼 애매할 때): 1~11시 × 0·15·30·45분, 12시 0·15·30·45분(정오·자정).
"""

import sys
from pathlib import Path
from typing import List

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))
TARGET = SERVER / "tts" / "pregen_texts_eol_gap.txt"
HEADER = """# 1/6 OpenAI TTS 종료 대비: 발화 모음을 턴으로 돌려 찾은 "소리 목록에 없던 문장"(docs/iaynu/tts-eol-gaps.md).
# scripts/make_eol_gap_texts.py가 만든다. 손으로 고치지 않는다. 쓰는 법: make_all_pregen_texts.py가 이 목록을 pregen_texts_all.txt에 이어 붙인다.
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
"""


def lines() -> List[str]:
    from app import times

    out: dict = {}
    for hour in range(24):
        for minute in (0, 15, 30, 45):
            value = "%02d:%02d" % (hour, minute)
            for key in times.KEY_NAMES:
                out.setdefault(times.readback([(key, value)]) + "로 할게요.", None)
    for hour in range(1, 13):
        for minute in (0, 15, 30, 45):
            am, pm = "%02d:%02d" % (hour % 12, minute), "%02d:%02d" % (hour % 12 + 12, minute)
            out.setdefault("%s, %s?" % (times.with_yo(times.label(am)), times.with_yo(times.label(pm))), None)
            if hour == 12:  # 12시는 낮·밤의 순서가 보기마다 다를 수 있어 두 순서 모두
                out.setdefault("%s, %s?" % (times.with_yo(times.label(pm)), times.with_yo(times.label(am))), None)
    return list(out)


def content() -> str:
    return HEADER + "\n".join(lines()) + "\n"


def main(argv: List[str]) -> int:
    if "--check" in argv:
        same = TARGET.exists() and TARGET.read_text(encoding="utf-8") == content()
        print("같다" if same else "다르다: python scripts/make_eol_gap_texts.py로 다시 만든다")
        return 0 if same else 1
    TARGET.write_text(content(), encoding="utf-8", newline="\n")
    print("썼다: %s (%d줄)" % (TARGET, len(lines())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
