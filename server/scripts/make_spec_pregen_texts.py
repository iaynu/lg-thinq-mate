"""명세 흐름(S1~S15)의 동적 문장 목록 tts/pregen_texts_spec.txt를 흐름 시험에서 뽑는다. 소리는 만들지 않는다(비용 없음).

    python scripts/make_spec_pregen_texts.py          # 흐름 시험을 돌려 목록 파일을 다시 쓴다(server/에서)
    python scripts/make_spec_pregen_texts.py --check  # 지금 파일이 뽑은 결과와 같은지만 본다(다르면 종료 코드 1)

뽑는 법: 명세 시나리오(TRAVEL_DEMO_SCENARIO=spec)로 서버를 띄우는 시험 파일(FLOW_TESTS)을 같은 프로세스에서 돌리며
서버가 읽어 준 글을 모은다(listening, spec 시나리오가 켜진 동안만): 명세 흐름 S1~S15 전부(test_spec_flow.py), 대본 밖
코스(세 곳 + 네 번째 곳·어느 순서로든 확정, test_spec_profile.py), 발표 운영 주입 스크립트(test_demo_inject.py).
이벤트의 reply·announce(EventBus.publish를 감싼다: 응답·안내·질문·직행·회고·ThinQ 전환)와
REST 응답의 reply·announce(TestClient.request를 감싼다: 준비 질문 POST /ask, 버튼 종료의 회고 질문 TripSummary.reply).
읽어 주는 것(speak)의 글을 문장 단위로 자르고(tts.sentences.split_sentences, 서버 캐시와 같은 단위), 서버가 이미 아는
고정 문장(tts.pregen.fixed_sentences)을 뺀다. 같은 문장은 한 번만, 처음 나온 순서대로.
검사 두 가지: test_spec_flow.py의 every_spoken_sentence_is_listed가 시험마다 같은 방법으로 모아 이 목록에 모두
있는지 보고, tests/test_spec_pregen_list.py가 --check를 돌려 FLOW_TESTS 전체에서 뽑은 결과와 목록이 줄 단위로 같은지
(빠진 줄·남는 줄 모두) 본다.

소리 만들기(비용)는 주인이 직접 한다:
    python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_spec.txt   # 어림만
    python -m scripts.pregen_tts --run --texts tts/pregen_texts_spec.txt          # 실제 생성(비용)
서버: TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_spec.txt (목록 파일은 하나만 줄 수 있다).
"""

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, List, Optional

SERVER = Path(__file__).resolve().parents[1]
TARGET = SERVER / "tts" / "pregen_texts_spec.txt"
COLLECTING_ENV = "SPEC_PREGEN_COLLECTING"  # 뽑는 중이면 흐름 시험이 목록 파일과 비교하지 않는다(새로 만들 파일이므로)
# 명세 시나리오로 서버를 띄우는 시험 파일 전부. test_spec_flow.py: S1~S15의 모든 갈래(재확인·끼어들기·버튼·주입 경합·
# 회고). test_spec_profile.py: 대본 밖 코스(세 곳 + 첨성대·동궁과 월지·국립경주박물관·불국사, 세 곳의 모든 확정 순서)의
# 버튼 코스 미리보기(proposal.open announce). test_demo_inject.py: 발표 운영 주입 스크립트로 가는 S9~S14
FLOW_TESTS = ["tests/test_spec_flow.py", "tests/test_spec_profile.py", "tests/test_demo_inject.py"]
SCENARIO = "spec"  # 이 시나리오가 켜진 동안 읽어 준 글만 모은다(같은 파일의 다른 시나리오 시험은 이 목록의 몫이 아니다)
SPOKEN_KEYS = ("reply", "announce")  # 읽어 주는 글이 실리는 칸(TurnReply): 이벤트 데이터와 REST 응답 모두
HEADER = """# 명세 흐름(S1~S15, docs/iaynu/spec-align.md)의 동적 문장: 장소 이름·시각이 들어가 고정 문장 목록에 없는 글.
# scripts/make_spec_pregen_texts.py가 명세 시나리오 시험(tests/test_spec_flow.py·test_spec_profile.py·test_demo_inject.py,
# TRAVEL_DEMO_SCENARIO=spec, 시연 시계 10:30 멈춤)에서 서버가 읽어 준 글을 모아 고정 문장을 뺀 것이다.
# 손으로 고치지 않는다: 흐름이 바뀌면 스크립트로 다시 만든다.
# 쓰는 법: python -m scripts.pregen_tts --run --texts tts/pregen_texts_spec.txt   (비용 발생, 주인이 실행)
#          서버에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=tts/pregen_texts_spec.txt
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
"""


def spoken_texts(events: Iterable[Any]) -> List[str]:
    """이벤트에서 읽어 주는 글(reply·announce, speak가 참인 것)을 나온 순서대로."""
    found: List[str] = []
    for event in events:
        for name in SPOKEN_KEYS:
            said = getattr(getattr(event, "data", None), name, None)
            text = getattr(said, "text", None)
            if text and getattr(said, "speak", True):
                found.append(text)
    return found


def spoken_in_json(value: Any) -> List[str]:
    """REST 응답 JSON 어디에 있든 reply·announce의 글(speak가 거짓이 아닌 것)을 나온 순서대로.
    준비 질문(AskResult.reply)·버튼 종료(TripSummary.reply)처럼 이벤트 없이 화면이 바로 읽는 글이 여기로 온다."""
    found: List[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            for key, inner in item.items():
                if key in SPOKEN_KEYS and isinstance(inner, dict) and isinstance(inner.get("text"), str) \
                        and inner["text"] and inner.get("speak", True) is not False:
                    found.append(inner["text"])
                walk(inner)
        elif isinstance(item, list):
            for inner in item:
                walk(inner)

    walk(value)
    return found


@contextmanager
def listening(scenario_name: Optional[str] = None) -> Iterator[List[str]]:
    """그동안 서버가 읽어 준 글을 모은 목록을 준다: 이벤트(EventBus.publish)와 REST 응답(TestClient.request)의
    reply·announce. 다른 스레드(주입 경합)에서 낸 이벤트도 모은다. 끝나면 원래대로 돌린다(겹쳐 써도 된다).
    scenario_name을 주면 그 시연 시나리오(TRAVEL_DEMO_SCENARIO)가 켜져 있는 동안 읽어 준 글만 모은다."""
    from fastapi.testclient import TestClient

    from app import events, scenario

    heard: List[str] = []
    publish, request = events.EventBus.publish, TestClient.request

    def wanted() -> bool:
        return scenario_name is None or scenario.name(os.environ) == scenario_name

    def publishing(self, *args, **kwargs):
        event = publish(self, *args, **kwargs)
        if wanted():
            heard.extend(spoken_texts([event]))
        return event

    def requesting(self, *args, **kwargs):
        response = request(self, *args, **kwargs)
        if wanted() and response.headers.get("content-type", "").startswith("application/json"):
            try:
                body = response.json()
            except ValueError:
                body = None
            heard.extend(spoken_in_json(body))
        return response

    events.EventBus.publish, TestClient.request = publishing, requesting
    try:
        yield heard
    finally:
        events.EventBus.publish, TestClient.request = publish, request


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
    """FLOW_TESTS를 돌려 서버가 읽어 준 글의 동적 문장을 모은다. 시험이 실패하면 RuntimeError."""
    import pytest

    os.environ[COLLECTING_ENV] = "1"
    try:
        with listening(SCENARIO) as heard:
            code = pytest.main(FLOW_TESTS + ["-q", "-p", "no:cacheprovider"])
    finally:
        os.environ.pop(COLLECTING_ENV, None)
    if code != 0:
        raise RuntimeError("흐름 시험이 실패했다(종료 코드 %s)" % code)
    return dynamic_sentences(heard)


def main(argv: List[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.chdir(SERVER)
    sys.path.insert(0, str(SERVER))  # 다른 워크트리의 설치본보다 이 서버 코드가 먼저
    sys.path.append(str(SERVER / "tests"))
    sentences = collect()
    text = render(sentences)
    if "--check" in argv:
        same = TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text
        if same:
            print("같음")
            return 0
        listed = read_list()
        print("다름: python scripts/make_spec_pregen_texts.py로 다시 만드세요")
        for label, lines in (("빠진 줄", [x for x in sentences if x not in listed]),
                             ("남는 줄", [x for x in listed if x not in sentences])):
            for line in lines:
                print("%s: %s" % (label, line))
        return 1
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    print("썼다: %s (%d문장)" % (TARGET, len(text.splitlines()) - HEADER.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
