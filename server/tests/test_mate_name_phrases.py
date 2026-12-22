"""메이트 이름 말(2026-12-22): "Travel 메이트·트래블 메이트·여행 메이트·travel 모드"는 여행 시작, "케어 메이트·콘텐츠 메이트"는 모드 전환.

화면 카드 이름 그대로 부르는 말이다. 끝말은 기존 _ENDINGS를 그대로 쓰고, 전체가 맞을 때만 규칙이다(음성=버튼 동등성).
실제 LLM·서버 기동 없음.
"""

import pytest

import schemas as s
from nlu import mode_phrases
from nlu.understand import understand_rules

from test_modes_5 import snapshot
from test_session_mode import change, new_core, say


def rule(text, mode="daily"):
    return understand_rules(text, s.UnderstandContext(session_id="s", mode=mode))


@pytest.mark.parametrize("text", ["Travel 메이트", "트래블 메이트", "트레블 메이트", "트레벌 메이트", "여행 메이트", "나들이 메이트",
                                  "travel 모드", "트래블 모드", "Travel Mate 켜줘", "여행 메이트로 가자", "트래블 메이트 시작해 줘",
                                  "여행 메이트 부탁해", "하이 메이트, 여행 메이트"])
def test_travel_names_start_travel(text):
    intent = rule(text)
    assert intent is not None and (intent.type, intent.slots, intent.source) == (s.IntentType.START_TRAVEL, {}, "rule")


@pytest.mark.parametrize("text, mode", [("케어 메이트", "care"), ("Care Mate", "care"), ("케어 메이트로 바꿔줘", "care"),
                                        ("돌봄 메이트 켜줘", "care"), ("콘텐츠 메이트", "content"), ("컨텐츠 메이트 켜줘", "content"),
                                        ("Content Mate", "content"), ("콘텐츠 메이트로 가자", "content"), ("care 모드", "care"),
                                        ("content 모드로", "content")])
def test_care_and_content_names_set_the_mode(text, mode):
    intent = rule(text)
    assert intent is not None and (intent.type, intent.slots, intent.source) == (s.IntentType.SET_MODE, {"mode": mode}, "rule")


@pytest.mark.parametrize("text", ["여행 메이트 추천해줘", "트래블 메이트 근처 맛집", "케어 메이트 음악 틀어줘", "메이트", "트래블 모드를 시작", "여행메이트야"])
def test_partial_or_mixed_phrases_are_not_rules(text):
    assert rule(text) is None


def test_the_name_table_only_adds_the_mate_forms():
    assert mode_phrases.PHRASES["여행메이트"][0] == s.IntentType.START_TRAVEL
    assert mode_phrases.PHRASES["씽큐메이트불러줘"] == (s.IntentType.SET_MODE, {"mode": "thinq"})  # 기존 그대로
    assert mode_phrases.PHRASES["travelmate"][0] == s.IntentType.START_TRAVEL


@pytest.mark.parametrize("text, mode, template_id", [("여행 메이트", "travel", "ack.start_travel"), ("Travel 메이트", "travel", "ack.start_travel"),
                                                       ("트래블 메이트", "travel", "ack.start_travel"), ("travel 모드", "travel", "ack.start_travel"),
                                                       ("케어 메이트", "care", "ack.mode_care"), ("콘텐츠 메이트", "content", "ack.mode_content")])
def test_voice_and_button_give_the_same_session(text, mode, template_id):
    voice, button = new_core(), new_core()
    reply = say(voice, text)
    change(button, "s", mode)
    assert reply.template_id == template_id
    assert snapshot(voice) == snapshot(button) and snapshot(voice)[0] == mode
