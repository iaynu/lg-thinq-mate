"""216곳 시연 장면 A·B의 동적 문장 목록 tts/pregen_texts_places216.txt를 장면 시험에서 뽑는다. 소리는 만들지 않는다(비용 없음).

    python scripts/make_places216_pregen_texts.py          # 장면 시험을 돌려 목록 파일을 다시 쓴다(server/에서)
    python scripts/make_places216_pregen_texts.py --check  # 지금 파일이 뽑은 결과와 같은지만 본다(다르면 종료 코드 1)

뽑는 법은 명세 목록(scripts/make_spec_pregen_texts.py)과 같다: 216곳 시나리오(TRAVEL_DEMO_SCENARIO=places216)로 서버를 띄우는
tests/test_places216_scene.py를 같은 프로세스에서 돌리며 서버가 읽어 준 글(이벤트·REST 응답의 reply·announce)을 모아
문장으로 자르고 고정 문장을 뺀다. 같은 문장은 한 번만, 처음 나온 순서대로.
검사 두 가지: test_places216_scene.py의 every_spoken_sentence_is_listed가 시험마다 목록에 있는지 보고,
tests/test_places216_pregen_list.py가 --check로 목록과 뽑은 결과가 줄 단위로 같은지 본다.

소리 만들기(비용)는 주인이 직접 한다:
    python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_places216.txt   # 어림만
    python -m scripts.pregen_tts --run --texts tts/pregen_texts_places216.txt          # 실제 생성(비용)
서버(216곳, 8001): TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_places216.txt
"""

import os
import sys
from pathlib import Path
from typing import List

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))  # 다른 워크트리의 설치본보다 이 서버 코드가 먼저

from scripts.make_spec_pregen_texts import dynamic_sentences, listening  # noqa: E402,F401  (같은 뽑는 법)

TARGET = SERVER / "tts" / "pregen_texts_places216.txt"
COLLECTING_ENV = "PLACES216_PREGEN_COLLECTING"  # 뽑는 중이면 장면 시험이 목록 파일과 비교하지 않는다
FLOW_TESTS = ["tests/test_places216_scene.py"]
SCENARIO = "places216"
HEADER = """# 216곳 시연 장면 A·B(TRAVEL_DEMO_SCENARIO=places216, 시계 2026-12-19 10:30 멈춤)의 동적 문장: 장소 이름·시각이 들어가
# 고정 문장 목록에 없는 글. scripts/make_places216_pregen_texts.py가 tests/test_places216_scene.py에서 서버가 읽어 준 글을
# 모아 고정 문장을 뺀 것이다. 손으로 고치지 않는다: 장면이 바뀌면 스크립트로 다시 만든다.
# 쓰는 법: python -m scripts.pregen_tts --run --texts tts/pregen_texts_places216.txt   (비용 발생, 주인이 실행)
#          서버(8001)에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_places216.txt
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
"""


def read_list(path: Path = TARGET) -> List[str]:
    from tts import pregen

    return pregen.read_texts(path) if path.is_file() else []


def render(sentences: List[str]) -> str:
    return HEADER + "".join(sentence + "\n" for sentence in sentences)


def collect() -> List[str]:
    """장면 시험을 돌려 서버가 읽어 준 글의 동적 문장을 모은다. 시험이 실패하면 RuntimeError."""
    import pytest

    os.environ[COLLECTING_ENV] = "1"
    try:
        with listening(SCENARIO) as heard:
            code = pytest.main(FLOW_TESTS + ["-q", "-p", "no:cacheprovider"])
    finally:
        os.environ.pop(COLLECTING_ENV, None)
    if code != 0:
        raise RuntimeError("장면 시험이 실패했다(종료 코드 %s)" % code)
    return dynamic_sentences(heard)


def main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.chdir(SERVER)
    sys.path.append(str(SERVER / "tests"))
    sentences = collect()
    text = render(sentences)
    if "--check" in argv:
        if TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text:
            print("같음")
            return 0
        listed = read_list()
        print("다름: python scripts/make_places216_pregen_texts.py로 다시 만드세요")
        for label, lines in (("빠진 줄", [x for x in sentences if x not in listed]),
                             ("남는 줄", [x for x in listed if x not in sentences])):
            for line in lines:
                print("%s: %s" % (label, line))
        return 1
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    print("썼다: %s (%d문장)" % (TARGET, len(sentences)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
