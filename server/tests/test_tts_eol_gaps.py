"""1/6 OpenAI TTS 종료 대비: 응답 문장이 미리 만든 소리 목록에 있는지 잰다(읽기·시험만, 서버 기동·외부 호출 없음).

서버는 응답을 문장 단위로 잘라 소리를 찾고, 문장 하나라도 없으면 응답 전체가 기기 목소리가 된다(docs/iaynu/tts-server-design.md).
그래서 응답 단위로 센다: 응답의 문장이 모두 소리 목록(tts/pregen_texts_all.txt + 서버 고정 문장)에 있으면 "서버 소리", 하나라도
없으면 "기기 소리". 발화 모음(docs/iaynu/utterance-corpus-2026-12-21.md)의 말과 시연 대본 흐름을 턴으로 돌린다.

- 시험: 시연 대본 흐름의 응답은 모두 서버 소리여야 한다(아래 test_demo_script_has_no_gaps).
- 보고서: 환경 변수 TTS_GAP_REPORT=<json 경로>를 주고 `pytest tests/test_tts_eol_gaps.py -k corpus -s`를 돌리면 전체 결과를 JSON으로
  쓴다(docs/iaynu/tts-eol-gaps.md의 표와 tts/pregen_texts_eol_gap.txt의 재료).
"""

import json
import os
import re
from collections import Counter
from pathlib import Path

import pytest

from test_mvp_demo import Demo
from test_mvp_flow import confirmed_outdoor_course, demo_server, http  # noqa: F401
from tts import pregen
from tts.sentences import split_sentences

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
CORPUS = ROOT / "docs" / "iaynu" / "utterance-corpus-2026-12-21.md"
ALL_TEXTS = SERVER / "tts" / "pregen_texts_all.txt"

# 시연 대본(docs/iaynu/demo-scenario.md 본 흐름의 사용자 문장) + 이번에 더한 장면(상태 조회, 코스 확인 안내)
SCRIPT = ["여행 모드로 가자", "혼자", "여유롭게", "여섯 시까지 돌아와야 해", "비 오면 실내로", "코스 만들어 줘", "순서 바꿔줘",
          "응", "응", "다음 목적지로 가자", "얼마나 남았어", "몇 시에 도착해", "케어 모드로 바꿔줘", "유지해", "여행 모드로 가자",
          "여행 끝내줘"]


def known_sentences():
    """서버가 미리 만든 소리를 찾을 수 있는 문장 전체: 고정 문장 + 글 목록(pregen_texts_all.txt)."""
    texts = pregen.read_texts(ALL_TEXTS)
    return {text for _, text in pregen.sentences(texts)}


def corpus_utterances():
    """발화 모음 표의 말 칸(넷째 칸). 같은 말은 한 번만."""
    seen = {}
    for line in CORPUS.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 4 and cells[0] not in ("상황", "---") and not set(cells[0]) <= {"-"}:
            seen.setdefault(cells[2], None)
    return list(seen)


def classify(reply, known):
    sentences = split_sentences(reply.text or "")
    missing = [x for x in sentences if x not in known]
    return {"template_id": reply.template_id, "text": reply.text, "sentences": len(sentences), "missing": missing}


def run_script(http, known):
    demo = Demo(http)
    rows = []
    for text in SCRIPT:
        rows.append(dict(classify(demo.say(text), known), said=text, context="script"))
    return rows


@pytest.mark.pipeline
def test_demo_script_has_no_gaps(http):
    """시연 대본 흐름(시나리오 본 흐름 + 상태 조회)의 응답은 모두 서버 소리 목록 안에 있다. 값이 든 문장은 열거된 시각·장소만."""
    known = known_sentences()
    rows = run_script(http, known)
    gaps = [(r["said"], r["template_id"], r["missing"]) for r in rows if r["missing"]]
    # 추천 문장(rec.*)의 장소 이름은 가상 fixture 장소라 목록에 없다(시연 서버는 지역 파일을 쓴다): 그것만 허용
    assert [g for g in gaps if not g[1].startswith(("rec.", "revise.", "ack.approved", "course."))] == [], gaps


@pytest.mark.pipeline
def test_corpus_gap_report(http):
    """발화 모음을 두 상황(새 여행 / 확정 코스가 있는 여행)에서 돌려 응답별로 빠진 문장을 센다. TTS_GAP_REPORT가 있을 때만 쓴다."""
    path = os.environ.get("TTS_GAP_REPORT")
    if not path:
        pytest.skip("TTS_GAP_REPORT 없음: 보고서는 쓰지 않는다")
    known = known_sentences()
    rows = run_script(http, known)
    utterances = corpus_utterances()
    for context in ("fresh", "confirmed"):
        for text in utterances:
            demo = Demo(http) if context == "fresh" else confirmed_outdoor_course(http)
            try:
                reply = demo.say(text)
            except AssertionError:  # 턴이 말하기에 닿지 않았다(LLM 몫 말이 규칙 길에 없을 때 등)
                rows.append({"said": text, "context": context, "template_id": None, "text": None, "sentences": 0, "missing": []})
                continue
            rows.append(dict(classify(reply, known), said=text, context=context))
    Path(path).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    answered = [r for r in rows if r["text"]]
    print("\n응답 %d개, 기기 소리가 되는 응답 %d개" % (len(answered), sum(1 for r in answered if r["missing"])))


def test_eol_lists_are_in_sync_and_inside_the_combined_list():
    """빈 곳 목록(scripts/make_eol_gap_texts.py)과 합친 목록(make_all_pregen_texts.py)이 다시 만든 것과 같고, 새 문장이 합친 목록에 들어 있다."""
    from scripts import make_all_pregen_texts as make_all
    from scripts import make_eol_gap_texts as make_gap

    assert make_gap.main(["--check"]) == 0
    assert make_all.main(["--check"]) == 0
    known = known_sentences()
    assert "도착은 오후 3시 30분까지로 할게요." in known and "돌아오는 시각은 오후 8시까지로 할게요." in known
    assert "정오요, 자정이요?" in known and "오전 3시요, 오후 3시요?" in known
    for sentence in ("열려 있던 변경안은 닫았어요.", "잠시만요.", "확인해 볼게요."):
        assert sentence in known, sentence


def test_filler_sentences_never_start_with_yes():
    """즉시 맞장구는 "네"로 시작하지 않는다(승인·동의로 들리면 안 된다)."""
    lines = [x.strip() for x in (SERVER / "tts" / "pregen_texts_eol_fixed.txt").read_text(encoding="utf-8").splitlines()
             if x.strip() and not x.startswith("#")]
    fillers = lines[-4:]
    assert len(fillers) == 4 and all(not x.startswith(("네", "예", "응")) for x in fillers), fillers


def test_fixed_and_filler_sentences_are_in_the_combined_list():
    """손으로 쓴 고정 문장(pregen_texts_eol_fixed.txt)이 합친 목록에 들어 있고, 맞장구는 "네"로 시작하지 않는다."""
    known = known_sentences()
    for sentence in ("열려 있던 변경안은 닫았어요.", "남은 일정을 다시 계산했어요.", "잠시만요.", "확인해 볼게요.", "한번 볼게요.", "금방 알아볼게요."):
        assert sentence in known, sentence
    lines = [x.strip() for x in (SERVER / "tts" / "pregen_texts_eol_fixed.txt").read_text(encoding="utf-8").splitlines()
             if x.strip() and not x.startswith("#")]
    fillers = lines[-4:]
    assert fillers == ["잠시만요.", "확인해 볼게요.", "한번 볼게요.", "금방 알아볼게요."]
    assert all(not x.startswith(("네", "예", "응")) for x in fillers)
