"""시작 말 변형(주인 승인 2026-12-21). 실제 LLM·서버 기동 없음.

"여행 모드 시작해 줘/시작해줘/시작해 주세요", "여행 모드 가자", "여행 모드 부탁해"와 붙여 쓴 "하이메이트여행모드"를 규칙이
여행 시작으로 받는다. 끝말은 모드 이름 표(nlu/mode_phrases.py)에 붙어서 다른 모드 말은 그 모드로 간다(여행과 섞이지 않는다).
"아이 메이트"처럼 일반 말과 겹칠 수 있는 받아쓰기 오인식은 호출어로 보지 않는다.
"""

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from nlu.understand import understand_rules
from nlu.wake import strip_wake

from test_destination_voice import Voice, waiting
from test_spec_profile import clean  # noqa: F401 (autouse)

NEW_ENDINGS = ["시작해 줘", "시작해줘", "시작해 주세요", "가자", "부탁해"]
MODES = ["daily", "care", "thinq", "content", "travel"]


def rule(text, mode="daily", trip_id=None):
    return understand_rules(text, s.UnderstandContext(session_id="s", trip_id=trip_id, mode=mode))


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", [
    *("여행 모드 " + e for e in NEW_ENDINGS), *("나들이 모드 " + e for e in NEW_ENDINGS),
    *("하이 메이트, 여행 모드 " + e for e in NEW_ENDINGS),
    "하이메이트여행모드", "하이메이트여행모드시작해", "헤이메이트여행모드", "하이메이트나들이모드", "하이메이트야여행모드",
    "하이 메이트, 여행 모드 시작해 주세요.",
])
def test_new_start_phrases_are_start_travel(text, mode):
    intent = rule(text, mode)
    assert intent is not None and (intent.type, intent.slots, intent.source) == (s.IntentType.START_TRAVEL, {}, "rule")


@pytest.mark.parametrize("name, mode", [("케어", "care"), ("돌봄", "care"), ("씽큐", "thinq"), ("콘텐츠", "content"),
                                        ("일상", "daily")])
@pytest.mark.parametrize("ending", NEW_ENDINGS)
def test_other_mode_names_with_the_new_endings_do_not_start_travel(name, mode, ending):
    """같은 끝말이 다른 모드 이름에 붙으면 그 모드로 가거나 규칙이 아니다. 여행 시작이 되지 않는다."""
    intent = rule("%s 모드 %s" % (name, ending), "travel", trip_id="t")
    assert intent is None or intent.type != s.IntentType.START_TRAVEL
    if name != "일상":  # 일상 모드로 돌아가는 말은 nlu/modes.py가 따로 읽는다
        assert intent is not None and (intent.type, intent.slots) == (s.IntentType.SET_MODE, {"mode": mode})


@pytest.mark.parametrize("text", [
    "아이 메이트, 여행 모드", "아이메이트여행모드",  # 오인식 "아이 메이트"는 호출어가 아니다
    "하이메이트님", "하이메이트가 뭐야", "하이메이트여행", "하이메이트여행가자",  # 붙여 쓴 호출어는 "… 모드"가 바로 올 때만 뗀다
])
def test_misheard_or_glued_words_are_not_stripped(text):
    assert strip_wake(text) == text


def test_glued_wake_is_stripped_only_before_a_mode_word():
    assert strip_wake("하이메이트여행모드") == "여행모드"
    assert strip_wake("하이메이트나들이 모드 가자") == "나들이 모드 가자"
    assert strip_wake("하이 메이트, 여행 모드") == "여행 모드"  # 기존 그대로


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "places216")
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    with TestClient(main.app) as client:
        yield client


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["여행 모드 시작해 줘", "하이 메이트, 여행 모드 가자", "하이메이트여행모드"])
def test_spoken_new_start_phrase_opens_a_trip_and_again_is_already_set(http, text):
    """말 턴에서 여행을 열고 동행 질문을 건다. 이미 여행 중에 다시 말하면 "이미 그렇게 되어 있어요"이고 질문은 그대로다."""
    voice = Voice(http)
    reply = voice.say(text)
    assert reply.template_id == "ack.start_travel.region"  # 216곳 시연: 지역 먼저 묻기(app/prep.py)
    trip_id = main.core.get_session(voice.session).active_trip_id
    assert waiting(voice).question_id == "prep:%s:destination" % trip_id
    again = voice.say(text)
    assert again.template_id == "ack.already_set"
    assert main.core.get_session(voice.session).active_trip_id == trip_id
    assert waiting(voice).question_id == "prep:%s:destination" % trip_id
