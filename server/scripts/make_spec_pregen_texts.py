"""명세 흐름(S1~S15)의 동적 문장 목록 tts/pregen_texts_spec.txt를 흐름 시험에서 뽑는다. 소리는 만들지 않는다(비용 없음).

    python scripts/make_spec_pregen_texts.py          # 흐름 시험을 돌려 목록 파일을 다시 쓴다(server/에서)
    python scripts/make_spec_pregen_texts.py --check  # 지금 파일이 뽑은 결과와 같은지만 본다(다르면 종료 코드 1)

뽑는 법: tests/test_spec_flow.py의 발표 흐름 시험(FLOW_TESTS)을 같은 프로세스에서 돌리며 서버가 낸 이벤트를 모은다
(EventBus.publish를 감싼다). 이벤트의 reply·announce 가운데 읽어 주는 것(speak)의 글을 문장 단위로 자르고
(tts.sentences.split_sentences, 서버 캐시와 같은 단위), 서버가 이미 아는 고정 문장(tts.pregen.fixed_sentences)을 뺀다.
같은 문장은 한 번만, 처음 나온 순서대로.

소리 만들기(비용)는 주인이 직접 한다:
    python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_spec.txt   # 어림만
    python -m scripts.pregen_tts --run --texts tts/pregen_texts_spec.txt          # 실제 생성(비용)
서버: TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_spec.txt (목록 파일은 하나만 줄 수 있다).
"""

import os
import sys
from pathlib import Path
from typing import Any, Iterable, List

SERVER = Path(__file__).resolve().parents[1]
TARGET = SERVER / "tts" / "pregen_texts_spec.txt"
COLLECTING_ENV = "SPEC_PREGEN_COLLECTING"  # 뽑는 중이면 흐름 시험이 목록 파일과 비교하지 않는다(새로 만들 파일이므로)
FLOW_TESTS = [
    "tests/test_spec_flow.py::test_spec_flow_s1_to_s14_by_voice_from_the_first_word",
    "tests/test_spec_flow.py::test_yes_right_after_the_wait_injection_confirms_once_more_before_approving",
    "tests/test_spec_flow.py::test_visit_the_cafe_on_the_late_proposal_confirms_with_the_return_warning",
    "tests/test_spec_flow.py::test_later_right_after_the_wait_injection_rejects_saves_and_asks_direct_without_a_question",
]
HEADER = """# 명세 흐름(S1~S15, docs/iaynu/spec-align.md)의 동적 문장: 장소 이름·시각이 들어가 고정 문장 목록에 없는 글.
# scripts/make_spec_pregen_texts.py가 흐름 시험(tests/test_spec_flow.py, TRAVEL_DEMO_SCENARIO=spec, 시연 시계 10:30 멈춤)에서
# 서버가 읽어 준 글을 모아 고정 문장을 뺀 것이다. 손으로 고치지 않는다: 흐름이 바뀌면 스크립트로 다시 만든다.
# 쓰는 법: python -m scripts.pregen_tts --run --texts tts/pregen_texts_spec.txt   (비용 발생, 주인이 실행)
#          서버에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_spec.txt
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
"""


def spoken_texts(events: Iterable[Any]) -> List[str]:
    """이벤트에서 읽어 주는 글(reply·announce, speak가 참인 것)을 나온 순서대로."""
    found: List[str] = []
    for event in events:
        for name in ("reply", "announce"):
            said = getattr(getattr(event, "data", None), name, None)
            text = getattr(said, "text", None)
            if text and getattr(said, "speak", True):
                found.append(text)
    return found


def fixed() -> List[str]:
    from tts import pregen

    return [text for _, text in pregen.fixed_sentences()]


def dynamic_sentences(texts: Iterable[str]) -> List[str]:
    """글을 문장으로 자르고 고정 문장을 뺀다. 같은 문장은 한 번만."""
    from tts.sentences import split_sentences

    known = set(fixed())
    out: dict = {}
    for text in texts:
        for sentence in split_sentences(text):
            if sentence not in known:
                out.setdefault(sentence, None)
    return list(out)


def read_list(path: Path = TARGET) -> List[str]:
    from tts import pregen

    return pregen.read_texts(path) if path.is_file() else []


def render(sentences: List[str]) -> str:
    return HEADER + "".join(sentence + "\n" for sentence in sentences)


def collect() -> List[str]:
    """FLOW_TESTS를 돌려 서버가 낸 이벤트의 동적 문장을 모은다. 시험이 실패하면 RuntimeError."""
    import pytest
    from app import events

    seen: List[Any] = []
    original = events.EventBus.publish

    def publish(self, session_id, type_, data, request_id=None):
        event = original(self, session_id, type_, data, request_id)
        seen.append(event)
        return event

    events.EventBus.publish = publish
    os.environ[COLLECTING_ENV] = "1"
    try:
        code = pytest.main(FLOW_TESTS + ["-q", "-p", "no:cacheprovider"])
    finally:
        events.EventBus.publish = original
        os.environ.pop(COLLECTING_ENV, None)
    if code != 0:
        raise RuntimeError("흐름 시험이 실패했다(종료 코드 %s)" % code)
    return dynamic_sentences(spoken_texts(seen))


def main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.chdir(SERVER)
    sys.path.insert(0, str(SERVER))  # 다른 워크트리의 설치본보다 이 서버 코드가 먼저
    sys.path.append(str(SERVER / "tests"))
    text = render(collect())
    if "--check" in argv:
        same = TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text
        print("같음" if same else "다름: python scripts/make_spec_pregen_texts.py로 다시 만드세요")
        return 0 if same else 1
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print("썼다: %s (%d문장)" % (TARGET, len(text.splitlines()) - HEADER.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
