"""준비 질문의 말 답: 화면 버튼 이름과 화면 힌트 문구를 그대로 말해도 그 버튼과 같은 값이다(2026-12-21 주인 리허설:
테마 질문에서 "맛집 중심"·"맛집 가자"가 "잘 못 알아들었어요"가 됐다).

규칙(nlu/prep_answers.py, nlu/rules.py TIME_FREE, nlu/destinations.py NO_DESTINATION)은 질문이 걸려 있을 때만 쓰이고
발화 전체가 목록과 같아야 맞는다. 시작 프로필(spec·places216·unified 기본·unified /spec)과 상관없이 같아야 한다.
"""

import contextlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, prep, scenario
from nlu.destinations import destination_answer
from nlu.understand import understand_rules
from travel import demo_env

from test_destination_voice import Voice, waiting
from test_spec_profile import clean  # noqa: F401 (autouse)

WEB = Path(__file__).resolve().parents[2] / "web" / "demo"


def ctx(key):
    return s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=prep.question("t", key))


def heard(key, text):
    if key == "destination":  # 목적지 질문의 말 답은 nlu/destinations.py가 받는다
        found = destination_answer(text, prep.question("t", key))
        return None if found is None else found[1].get("value", found[0].value)
    intent = understand_rules(text, ctx(key))
    if intent is None:
        return None
    if intent.type == s.IntentType.ANSWER:
        return intent.slots.get("value")
    conditions = intent.slots.get("conditions") or [{}]
    return "unlimited" if conditions[0].get("unlimited") else intent.type.value


MOOD = {
    # 화면 보기 이름(web/demo/flow.js MOODS)
    "느긋한 휴식": "relaxed", "맛집 중심": "food", "문화와 산책": "culture", "바다와 자연": "view", "즉흥 여행": "skip",
    # 화면 힌트("쉬고 싶어", "맛집 가자", "산책하고 싶어")와 리허설에서 나온 말
    "쉬고 싶어": "relaxed", "맛집 가자": "food", "맛집 갈래요": "food", "산책하고 싶어": "culture",
    # 결과 화면 이름(web/demo/explain.js)과 자연스러운 변형
    "풍경·산책": "view", "전시·역사": "culture", "느긋하게": "relaxed", "맛있는 거 먹고 싶어": "food", "먹방 여행": "food",
    "맛집 위주로": "food", "바다 보고 싶어": "view", "아무 데나": "skip", "발길 닿는 대로": "skip",
    # 원래 되던 말
    "맛집": "food", "휴식": "relaxed", "자연": "view", "즉흥": "skip",
}
COMPANIONS = {
    "혼자": "solo", "혼자 갈게": "solo", "혼자서 갈래": "solo", "친구·연인": "friends", "친구랑 가": "friends",
    "여자친구랑": "friends", "남자친구랑": "friends", "애인이랑": "friends", "연인과": "friends",
    "가족": "family", "가족과 함께": "family", "아이들이랑": "family", "부모님이랑": "family", "아내랑": "family",
    "남편이랑": "family",
}
DESTINATION_NONE = ("정해진 곳 없어요", "정해진 데 없어", "아무 데나", "상관없어", "목적지 없어", "없어")


@pytest.mark.parametrize("text,value", MOOD.items())
def test_mood_answers(text, value):
    assert heard("mood", text) == value


@pytest.mark.parametrize("text,value", COMPANIONS.items())
def test_companion_answers(text, value):
    assert heard("companions", text) == value


@pytest.mark.parametrize("key", ["return_by", "arrive_by"])
@pytest.mark.parametrize("text", ["제한 없어", "제한 없어요", "상관없어", "아무 때나"])
def test_no_time_limit(key, text):
    assert heard(key, text) == "unlimited"


@pytest.mark.parametrize("text", DESTINATION_NONE)
def test_no_destination(text):
    assert heard("destination", text) == "none"


def test_the_phrases_are_answers_only_while_the_question_is_asked():
    """질문 없이 "맛집 중심"·"쉬고 싶어"는 준비 답이 아니다(규칙이 질문에 묶여 있다)."""
    plain = s.UnderstandContext(session_id="s", trip_id="t", mode="travel")
    for text in ("맛집 중심", "느긋한 휴식", "바다와 자연", "여자친구랑"):
        intent = understand_rules(text, plain)
        assert intent is None or intent.type != s.IntentType.ANSWER


def _screen(key, array):
    """flow.js의 보기 배열(두 번째 칸이 보기 이름, 마지막 칸이 서버 값)과 그 질문 힌트의 “…” 문구."""
    flow = (WEB / "flow.js").read_text(encoding="utf-8")
    block = flow[flow.index("var %s = [" % array):]
    block = block[:block.index("];")]
    rows = re.findall(r'\["[\w-]+", "([^"]+)", "[\w-]+", "[^"]+", "(\w+)"\]', block)
    hint = re.search(r'%s: \{ ask: "[^"]*", hint: "([^"]+)"' % key, flow).group(1)
    return rows, re.findall(r"“([^”]+)”", hint)


@pytest.mark.parametrize("key,array", [("mood", "MOODS"), ("companions", "PARTY")])
def test_every_screen_label_and_hint_is_understood(key, array):
    """화면 보기 이름은 그 보기의 값으로, 화면 힌트 문구는 어떤 답으로든 읽는다. 화면 글자가 바뀌면 여기서 알린다."""
    rows, hints = _screen(key, array)
    assert len(rows) >= 4 and hints
    for label, value in rows:
        assert heard(key, label) == value, label
    for text in hints:
        assert heard(key, text) is not None, text


# --- 시작 프로필마다 같은 답 ------------------------------------------------------------------------------------

PROFILES = [("spec", ""), ("places216", ""), ("unified", ""), ("unified", scenario.UNIFIED_SPEC_PREFIX)]


@pytest.mark.pipeline
@pytest.mark.parametrize("profile,prefix", PROFILES)
def test_screen_theme_names_work_in_every_profile(profile, prefix, monkeypatch):
    monkeypatch.setenv(scenario.ENV, profile)
    side = demo_env.overlay(scenario.OVERLAYS[scenario.UNIFIED][prefix]) if prefix else contextlib.nullcontext()
    with TestClient(main.app, base_url="http://testserver" + prefix) as http, side:
        for text in ("맛집 중심", "맛집 가자", "느긋한 휴식", "바다와 자연", "즉흥 여행"):
            voice = Voice(http)
            voice.start()
            if waiting(voice).kind == "destination":  # 216곳 시연: 지역 먼저 묻기(app/prep.py)
                assert voice.say("정해진 곳 없어").pending_question.condition_key == "companions"
            assert voice.say("혼자").pending_question.condition_key == "mood"
            reply = voice.say(text)
            assert reply.template_id in ("prep.set.ask_return_by", "prep.skip.ask_return_by"), (profile, text)
            assert reply.pending_question.condition_key == "return_by"
