"""여행 끝내는 말투 규칙(주인 결정 2026-12-21). 실제 LLM은 부르지 않는다(가짜 클라이언트, tests/test_llm_core.py).

"여행 끝내줘"와 같은 뜻의 닫힌 말("여행 끝내자"·"여행 끝낼래"·"여행 종료하자"·"나들이 그만하자" 등)은 규칙이 받아
end_trip(확신도 1.0)이 되고, "여행 끝내줘"와 같은 종료 절차(app/pipeline.py _end)를 탄다. 무엇을 끝내는지 없는 말
("끝내자"·"다 끝내자"·"이 얘기는 끝내자"·"비 오면 끝내자")과 끝내지 말자는 말은 규칙이 받지 않는다. 그 말을 LLM이
종료로 읽어도 확신도 상한 0.8이 기준 0.9보다 낮아 바로 끝내지 않고 종료 재확인 질문을 건다.
"""

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from app.pipeline import ACK_END_TRIP, ASK_END_AGAIN
from nlu import llm as L
from nlu.understand import understand_rules

from test_destination_voice import Voice, waiting
from test_llm_core import FakeClient, ok
from test_llm_core import install as install_llm
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline

ACCEPTED = [
    "여행 끝내자", "여행 끝낼래", "여행 끝내", "여행 끝낼게요", "여행 종료하자", "여행 종료해", "여행 종료해 줘",
    "여행 종료할게", "여행 마치자", "여행 마칠게요", "여행 그만하자", "여행 그만할래", "나들이 끝내자", "나들이 종료하자",
    "나들이 그만할게", "이제 여행 끝내자", "이제 여행 끝낼래", "여행 끝내자!", "여행끝내자", "하이 메이트, 여행 끝내자",
]
REJECTED = [
    "끝내자", "끝낼래", "그만하자", "다 끝내자", "끝내자 이 얘기는", "이 얘기는 끝내자", "비 오면 끝내자",
    "여행 끝내자고 하면 어떡해?", "여행 끝내지 말자", "여행 끝내자 말자", "여행 끝내기 싫어", "오늘은 여기까지 하자",
    "이제 집에 갈게", "여행 끝내자고 했던 거 취소",
]


def ctx(question=None):
    return s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=question)


@pytest.fixture(autouse=True)
def llm_off_after():
    L.install()
    yield
    L.install()


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "places216")
    monkeypatch.setenv("STUB_MODE", "m3,m7")  # 진짜 M2(규칙 → LLM). M3·M7만 가짜
    with TestClient(main.app) as client:
        yield client


def trip(voice):
    with main.core.store.transaction():
        return main.core.store.get_trip(voice.trip_id).trip


# --- 규칙 표 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ACCEPTED)
def test_end_trip_phrases_are_rules(text):
    intent = understand_rules(text, ctx())
    assert intent is not None
    assert (intent.type, intent.confidence, intent.source, intent.slots) == (s.IntentType.END_TRIP, 1.0, "rule", {})


@pytest.mark.parametrize("text", REJECTED)
def test_ambiguous_or_negated_ending_words_are_not_end_trip_rules(text):
    """대상 없는 "끝내자", 다른 것을 끝내는 말, 조건·질문·부정은 규칙이 종료로 받지 않는다."""
    intent = understand_rules(text, ctx())
    assert intent is None or intent.type != s.IntentType.END_TRIP


def test_new_phrases_are_never_start_travel_outside_travel_mode():
    """여행 모드 밖에서도 끝내는 말은 여행 시작이 아니다."""
    for text in ACCEPTED:
        intent = understand_rules(text, s.UnderstandContext(session_id="s", trip_id=None, mode="daily"))
        assert intent is not None and intent.type == s.IntentType.END_TRIP, text


# --- 파이프라인: "여행 끝내줘"와 같은 종료 절차 ---------------------------------------------------------------


@pytest.mark.parametrize("text", ["여행 끝내줘", "여행 끝내자", "여행 종료하자", "나들이 그만하자", "이제 여행 끝낼래"])
def test_spoken_end_phrase_ends_the_trip_without_the_llm(http, text):
    """규칙 말은 LLM을 부르지 않고 "여행 끝내줘"와 같은 답(ack.end_trip)으로 여행을 끝낸다."""
    client = FakeClient(ok(s.IntentType.END_TRIP, {}))
    install_llm(client)
    voice = Voice(http)
    voice.start()
    reply = voice.say(text)
    assert reply.template_id == ACK_END_TRIP
    assert client.calls == []
    assert trip(voice).status != "active"


def test_end_phrase_while_barging_in_asks_again_like_the_existing_rule(http):
    """끼어들기 말 턴이면 규칙 말이라도 바로 끝내지 않고 종료 재확인을 건다(기존 "여행 끝내줘"와 같은 안전장치)."""
    from test_destination_voice import new_id, spoken_replies

    for text in ("여행 끝내줘", "여행 끝내자"):
        voice = Voice(http)
        voice.start()
        turn_id = new_id("dv-turn")
        body = {"id": turn_id, "session_id": voice.session, "request_id": new_id("dv-req"),
                "input_mode": "voice", "text": text, "barge_in": True, "observed": {}}
        assert http.post("/v1/turns", json=body).status_code in (200, 202)
        reply = spoken_replies(voice.session, turn_id)[-1]
        assert reply.template_id == ASK_END_AGAIN, text
        assert waiting(voice).question_id == "end_confirm:%s" % voice.trip_id
        assert trip(voice).status == "active"


def test_bare_end_word_with_llm_off_does_not_end(http):
    """대상 없는 "끝내자"는 LLM이 꺼져 있으면 되묻기로 가고 여행은 그대로다."""
    voice = Voice(http)
    voice.start()
    voice.say("끝내자")
    assert trip(voice).status == "active"


@pytest.mark.parametrize("text", ["끝내자", "다 끝내자", "이제 끝내자"])
def test_bare_end_word_read_as_end_by_the_llm_asks_to_confirm(http, text):
    """LLM이 "끝내자"를 종료로 읽어도(확신도 상한 0.8 < 0.9) 바로 끝내지 않고 종료 재확인 질문을 건다."""
    client = FakeClient(ok(s.IntentType.END_TRIP, {}))
    install_llm(client)
    voice = Voice(http)
    voice.start()
    reply = voice.say(text)
    assert len(client.calls) == 1
    assert reply.template_id == ASK_END_AGAIN
    assert waiting(voice).question_id == "end_confirm:%s" % voice.trip_id
    assert trip(voice).status == "active"
