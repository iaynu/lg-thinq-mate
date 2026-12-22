"""시연 시작 말 "하이 메이트, 여행 모드" 점검(주인이 정한 시작 방식, 2026-12-21). 실제 LLM·서버 기동 없음.

화면에는 호출어 감지가 없다(마이크 버튼 "메이트 부르기"로 듣기 시작, travel.test.js "대기 문구는 마이크 버튼 안내"). 그래서
시작 말은 받아쓴 글 그대로 말 턴으로 서버에 오고, 서버가 맨 앞 호출어를 떼고 읽는다(nlu/wake.py). 여기서는 시연 프로필마다
그 말 턴이 여행을 열고 첫 준비 질문(동행)을 걸며, 화면이 새 여행을 따라가게 하는 mode.changed를 내는지 본다
(화면 쪽: logic.js needsSessionSync·tripChange "started" → travel.js followSession이 setup 화면으로, demo.test.js).
"""

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from nlu.understand import understand_rules

from test_destination_voice import Voice, waiting
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline

START = "하이 메이트, 여행 모드"


@pytest.fixture(params=["script", "spec", "places216", "unified"])
def http(request, monkeypatch):
    monkeypatch.setenv(scenario.ENV, request.param)
    monkeypatch.setenv("STUB_MODE", "m3,m7")  # 진짜 M2(규칙 → LLM, LLM은 꺼짐)
    with TestClient(main.app) as client:
        yield client


def first_question():
    """(시작 템플릿, 첫 질문 키). 216곳 시연 프로필은 지역 먼저 묻기(app/prep.py), 그 밖은 확정 시연 대본 01."""
    from app import prep

    return ("ack.start_travel.region", "destination") if prep.region_mode() else ("ack.start_travel", "companions")


def event_types(voice, since=0):
    return [e.type for e in main.core.bus.history(voice.session)[since:]]


def test_the_wake_start_phrase_opens_a_trip_in_every_profile(http):
    voice = Voice(http)
    reply = voice.say(START)
    template, key = first_question()
    text = "어느 지역으로 가세요?" if key == "destination" else "누구와 함께 가세요?"  # 확정 시연 대본 01(216곳 시연 밖)
    assert (reply.template_id, reply.text) == (template, text)
    session = main.core.get_session(voice.session)
    assert session.mode == "travel" and session.active_trip_id
    assert waiting(voice).question_id == "prep:%s:%s" % (session.active_trip_id, key)
    assert "mode.changed" in event_types(voice)  # 화면이 세션을 다시 읽고 새 여행·질문을 연다


def test_the_wake_start_phrase_starts_a_new_trip_after_ending(http):
    voice = Voice(http)
    voice.say(START)
    first = main.core.get_session(voice.session).active_trip_id
    assert voice.say("여행 끝내줘").template_id == "ack.end_trip"
    seen = len(event_types(voice))
    reply = voice.say(START)
    session = main.core.get_session(voice.session)
    assert reply.template_id == first_question()[0]
    assert session.active_trip_id and session.active_trip_id != first
    assert "mode.changed" in event_types(voice, seen)


def test_saying_the_start_phrase_again_keeps_the_question(http):
    """이미 여행 중에 다시 말하면 "이미 그렇게 되어 있어요."이고 걸린 동행 질문은 그대로다(새 여행을 만들지 않는다)."""
    voice = Voice(http)
    voice.say(START)
    trip_id = main.core.get_session(voice.session).active_trip_id
    reply = voice.say(START)
    assert reply.template_id == "ack.already_set"
    assert main.core.get_session(voice.session).active_trip_id == trip_id
    assert waiting(voice).question_id == "prep:%s:%s" % (trip_id, first_question()[1])


@pytest.mark.parametrize("text", [
    "하이 메이트, 여행 모드", "하이 메이트 여행 모드", "하이 메이트. 여행 모드.", "하이메이트 여행 모드", "하이, 메이트. 여행 모드",
    "헤이 메이트, 여행 모드", "하이 메이드, 여행 모드", "하이 매이트 여행 모드", "하이 메이트야, 여행 모드", "Hi mate, 여행 모드",
    "하이 메이트, 여행모드요", "하이 메이트, 여행 모드 켜줘", "하이 메이트, 여행 모드 시작해",
])
@pytest.mark.parametrize("mode", ["daily", "care", "thinq"])
def test_start_phrase_variants_are_start_travel_rules(text, mode):
    intent = understand_rules(text, s.UnderstandContext(session_id="s", trip_id=None, mode=mode))
    assert intent is not None and intent.type == s.IntentType.START_TRAVEL and intent.slots == {}
