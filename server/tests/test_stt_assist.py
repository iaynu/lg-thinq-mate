"""STT 오인식 보정(작업 B, 2026-12-21). 실제 소리·OpenAI 호출 없이 본다.

1) 호출어 변형: 받아쓰기가 "하이 메이트"를 "하이메이트·하이 메이드·하이 매이트·헤이 메이트야"로 적어도 맨 앞에서 떼고
   나머지를 읽는다(nlu/wake.py). 가운데의 "메이트"나 비슷한 낱말("메이트리")은 건드리지 않는다.
2) 받아쓰기 prompt: 기본 문구(STT_PROMPT) 뒤에 자주 나오는 말(호출어·화면 보기 이름·여행 용어)과 지금 힌트 장소 이름을 붙여
   요청에 싣는다(stt/hints.py prompt_text). 글자 수 상한 안에서 장소 이름부터 덜어 낸다.
3) 빈 결과 흐름(STT_EMPTY → 두 번째 STT_USE_TOUCH, 성공하면 다시 처음)은 tests/test_stt_server.py가 본다. 여기서는 호출어만
   말한 경우가 되묻기로 끝나는지 본다.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app.main import app, stt_service
from nlu.understand import understand, understand_rules
from nlu.wake import is_only_wake, strip_wake
from stt import config, engine, hints

from test_stt_server import HEADERS, clean, known_session, make_wav, named_session, result  # noqa: F401 (clean: autouse)

client = TestClient(app)

WAKE_VARIANTS = ("하이 메이트", "하이메이트", "하이 메이드", "하이 매이트", "하이매이드", "하이 메잇", "헤이 메이트",
                 "헤이 메이트야", "하이, 메이트", "Hi mate", "hey MATE", "하이 메이트!")


def ctx(mode="daily"):
    return s.UnderstandContext(session_id="s", mode=mode)


# --- 1) 호출어 변형 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("wake", WAKE_VARIANTS)
@pytest.mark.parametrize("text", ["여행 모드", "여행 모드 켜줘"])
def test_wake_variants_are_stripped_and_the_rest_is_read(wake, text):
    plain = understand_rules(text, ctx())
    assert plain is not None and plain.type == s.IntentType.START_TRAVEL
    for joined in (wake + " " + text, wake + ", " + text):
        assert strip_wake(joined) == text
        called = understand_rules(joined, ctx())
        assert called is not None and (called.type, called.slots) == (plain.type, plain.slots)
        spoken = asyncio.run(understand(joined, ctx()))
        assert spoken.type == s.IntentType.START_TRAVEL and spoken.source == "rule"


@pytest.mark.parametrize("text", ["메이트 여행 모드", "여행 모드 하이 메이트", "하이 메이트리", "하이킹 가자", "하이패스 있는 길"])
def test_only_a_leading_wake_phrase_is_stripped(text):
    assert strip_wake(text) == text and not is_only_wake(text)


@pytest.mark.parametrize("wake", WAKE_VARIANTS)
def test_wake_alone_asks_again(wake):
    assert is_only_wake(wake)
    intent = asyncio.run(understand(wake, ctx("travel")))
    assert intent.type == s.IntentType.UNKNOWN


def test_wake_then_a_prep_answer_works_on_the_question():
    from app import prep
    asked = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=prep.question("t", "mood"))
    intent = understand_rules("하이 메이트, 맛집 중심", asked)
    assert intent is not None and (intent.type, intent.slots.get("value")) == (s.IntentType.ANSWER, "food")


# --- 2) 받아쓰기 prompt -------------------------------------------------------------------------------------


def test_prompt_has_the_base_terms_and_places():
    text = hints.prompt_text(config.DEFAULT_PROMPT, ["월정교", "여미온"])
    assert text.startswith(config.DEFAULT_PROMPT)
    for term in ("하이 메이트", "맛집 중심", "느긋한 휴식", "문화와 산책", "바다와 자연", "즉흥 여행", "경유지"):
        assert term in text
    assert text.endswith("장소: 월정교, 여미온.") and len(text) <= hints.PROMPT_MAX_CHARS


def test_prompt_places_are_cleaned_and_trimmed_to_the_limit():
    text = hints.prompt_text("", ["<나쁜>", "줄\n바꿈", "성심당", "성심당", "엑스포다리", "한밭수목원", "넷째"])
    assert "<" not in text and "\n" not in text and text.count("성심당") == 1
    assert text.endswith("장소: 성심당, 엑스포다리, 한밭수목원.")  # clean: 같은 이름 하나, 3개까지
    long_base = "가" * (hints.PROMPT_MAX_CHARS - 60)
    trimmed = hints.prompt_text(long_base, ["가나다라마바사아자차", "카타파하가나다라마바", "사아자차카타파하가나"])
    assert len(trimmed) <= hints.PROMPT_MAX_CHARS and trimmed.startswith(long_base)


def test_prompt_without_places_has_no_place_part():
    assert "장소:" not in hints.prompt_text(config.DEFAULT_PROMPT, [])


def test_the_prompt_goes_into_the_request_fields():
    prompt = hints.prompt_text(config.DEFAULT_PROMPT, ["월정교"])
    fields = dict(engine.request_fields(["월정교"], prompt, "gpt-4o-transcribe"))
    assert fields["prompt"] == prompt


def test_the_service_sends_the_prompt_with_the_session_places(monkeypatch):
    """서버 STT가 엔진에 넘기는 prompt에 기본 문구·자주 나오는 말·그 세션의 힌트 장소가 들어간다(엔진은 목)."""
    seen = {}

    async def fake_openai(wav, hint_names, prompt, key, timeout_s, model):
        seen.update(hints=list(hint_names), prompt=prompt)
        return engine.Transcript(text="하이 메이트, 여행 모드")

    monkeypatch.setattr(engine, "openai_transcribe", fake_openai)
    monkeypatch.setenv("STT_ENGINE", "openai")
    monkeypatch.setenv(config.KEY_ENV, "test-not-a-real-key")
    session, _ranked = named_session()
    got = result(client.post("/v1/sessions/%s/stt" % session, content=make_wav(), headers=HEADERS))
    assert got.status == "ok"
    assert seen["hints"] and seen["prompt"].startswith(config.DEFAULT_PROMPT)
    assert "하이 메이트" in seen["prompt"] and all(name in seen["prompt"] for name in seen["hints"])


def test_a_custom_stt_prompt_is_kept_as_the_base(monkeypatch):
    monkeypatch.setenv("STT_PROMPT", "사용자 지정 문구")
    assert hints.prompt_text(config.prompt(), []).startswith("사용자 지정 문구 자주 나오는 말:")


# --- 3) 빈 결과 흐름은 그대로 --------------------------------------------------------------------------------


def test_empty_then_use_touch_then_ok_resets(monkeypatch):
    session = known_session()
    monkeypatch.setenv("STT_FAKE_RESULT", "empty")
    first = result(client.post("/v1/sessions/%s/stt" % session, content=make_wav(), headers=HEADERS))
    second = result(client.post("/v1/sessions/%s/stt" % session, content=make_wav(), headers=HEADERS))
    assert (first.error_code, second.error_code) == ("STT_EMPTY", "STT_USE_TOUCH")
    monkeypatch.delenv("STT_FAKE_RESULT")
    assert result(client.post("/v1/sessions/%s/stt" % session, content=make_wav(), headers=HEADERS)).status == "ok"
    monkeypatch.setenv("STT_FAKE_RESULT", "empty")
    again = result(client.post("/v1/sessions/%s/stt" % session, content=make_wav(), headers=HEADERS))
    assert again.error_code == "STT_EMPTY"
    assert stt_service is not None


@pytest.mark.pipeline
@pytest.mark.parametrize("wake", ["하이 메이트,", "하이메이트", "하이 매이트"])
def test_a_spoken_turn_with_the_wake_phrase_starts_travel(wake, monkeypatch):
    """말 턴 전체(파이프라인, 진짜 말 이해)에서도 호출어를 떼고 읽는다: 첫 질문(동행)이 걸린다."""
    from test_destination_voice import Voice, waiting
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    with TestClient(app) as http:
        voice = Voice(http)
        reply = voice.say(wake + " 여행 모드")
        assert reply.template_id == "ack.start_travel"
        assert waiting(voice).condition_key == "companions"
