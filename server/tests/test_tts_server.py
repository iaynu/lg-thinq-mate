"""서버 TTS(docs/iaynu/tts-server-design.md): 가짜 엔진으로 만들기·캐시 적중·크기 상한·하루 한도·0.6초 초과·
엔진 실패·꺼짐 404·로그에 문장 없음, 그리고 턴·모드 안내·준비 질문의 speech_id. 실제 엔진은 부르지 않는다."""

import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo
from tts import config, engine
from tts.service import TtsService

SECRET = "비밀응답문장입니다"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_CACHE_MB", "TTS_MAX_CHARS", "TTS_DAILY_CALLS", "TTS_DAILY_CHARS",
                 "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS"):
        monkeypatch.delenv(name, raising=False)
    main.state.clear()
    main.tts_service.reset()
    yield
    main.tts_service.reset()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def make(service, text, left_s=None):
    return asyncio.run(service.speech_for(text, left_s))


# --- 꺼짐: 지금과 같은 동작 ---------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "none", "google", "mystery"])
def test_off_gives_no_speech_id_and_get_is_404(monkeypatch, http, value):
    if value is not None:
        monkeypatch.setenv("TTS_ENGINE", value)
    assert config.engine() is None
    assert make(main.tts_service, SECRET) is None
    assert main.tts_service.cached(SECRET) is None
    response = http.get("/v1/speech/sp-anything")
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"


@pytest.mark.pipeline
def test_off_turn_reply_has_no_speech_id(http):
    reply = Demo(http).say("추천해 줘")
    assert reply.speech_id is None


# --- 만들기·받기 -----------------------------------------------------------------------------


def test_fake_makes_mp3_and_get_returns_it(fake, http):
    speech_id = make(main.tts_service, SECRET)
    assert speech_id and speech_id.startswith("sp-") and SECRET not in speech_id
    response = http.get("/v1/speech/" + speech_id)
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert "contract_version" in response.headers
    assert response.content == engine.silent_mp3(len(SECRET)) and response.content[:2] == b"\xff\xfb"
    assert http.get("/v1/speech/sp-unknown").status_code == 404


def test_get_is_404_again_when_tts_is_turned_off(fake, http, monkeypatch):
    speech_id = make(main.tts_service, SECRET)
    monkeypatch.delenv("TTS_ENGINE")
    assert http.get("/v1/speech/" + speech_id).status_code == 404


def test_same_sentence_hits_the_cache():
    service = TtsService()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TTS_ENGINE", "fake")
        calls = []
        real = engine.FakeEngine.synthesize

        async def counted(self, text):
            calls.append(1)
            return await real(self, text)

        mp.setattr(engine.FakeEngine, "synthesize", counted)
        first = make(service, "여행 모드를 시작할게요.")
        assert service.cached("여행 모드를 시작할게요.") == first  # 동기 경로도 같은 ID
        assert make(service, "여행 모드를 시작할게요.") == first
        assert make(service, "다른 문장이에요.") != first
    assert len(calls) == 2 and service.stats["made"] == 2 and service.stats["hit"] == 2


def test_cached_does_not_make(fake):
    assert main.tts_service.cached(SECRET) is None
    assert len(main.tts_service.cache) == 0


def test_new_process_secret_changes_ids(fake):
    a, b = TtsService(), TtsService()
    assert make(a, SECRET) != make(b, SECRET)


# --- 크기 상한 ---------------------------------------------------------------------------------


def test_cache_drops_least_recently_used_over_the_size_limit(fake, monkeypatch, http):
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")  # 104857바이트. 40자 문장 하나는 84×417=35028바이트
    service = main.tts_service
    first, second = make(service, "가" * 40), make(service, "나" * 40)
    assert service.cache.get(first) is not None  # first를 최근에 쓴 것으로
    third = make(service, "다" * 40)
    assert service.cache.size <= config.cache_bytes()
    assert http.get("/v1/speech/" + second).status_code == 404  # 가장 오래 안 쓴 것부터 버린다
    assert http.get("/v1/speech/" + first).status_code == 200
    assert http.get("/v1/speech/" + third).status_code == 200


def test_sound_larger_than_the_cache_is_not_given(fake, monkeypatch):
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")
    assert make(main.tts_service, "가" * 200) is None  # 404×417바이트 > 상한
    assert len(main.tts_service.cache) == 0


def test_sentence_over_max_chars_is_not_made(fake, monkeypatch):
    monkeypatch.setenv("TTS_MAX_CHARS", "5")
    assert make(main.tts_service, "여섯글자문장") is None
    assert main.tts_service.stats["too_long"] == 1


# --- 하루 한도 ---------------------------------------------------------------------------------


def test_daily_call_limit_stops_new_sentences_but_not_cache_hits(fake, monkeypatch, caplog):
    monkeypatch.setenv("TTS_DAILY_CALLS", "1")
    service = main.tts_service
    first = make(service, "첫 문장")
    with caplog.at_level(logging.WARNING, logger="travel_mate.tts"):
        assert make(service, "둘째 문장") is None
        assert make(service, "셋째 문장") is None
    assert make(service, "첫 문장") == first  # 캐시 적중은 세지 않는다
    assert service.stats["limit"] == 2
    assert [r.getMessage() for r in caplog.records].count("TTS 하루 한도(calls)에 닿아 오늘은 만들지 않는다") == 1


def test_daily_char_limit(fake, monkeypatch):
    monkeypatch.setenv("TTS_DAILY_CHARS", "10")
    service = main.tts_service
    assert make(service, "다섯글자요") is not None
    assert make(service, "여섯글자예요") is None  # 5 + 6 > 10
    assert make(service, "넷글자요") is not None  # 5 + 4 <= 10


def test_daily_limit_resets_on_a_new_day(fake, monkeypatch):
    from datetime import date

    days = iter([date(2026, 12, 15), date(2026, 12, 15), date(2026, 12, 16)])
    service = TtsService(today=lambda: next(days))
    monkeypatch.setenv("TTS_DAILY_CALLS", "1")
    assert make(service, "하나") is not None
    assert make(service, "둘") is None
    assert make(service, "셋") is not None


# --- 제한 시간·실패 ------------------------------------------------------------------------------


def test_engine_over_0_6_seconds_gives_no_speech_id(fake, monkeypatch):
    assert config.ENGINE_TIMEOUT_S == 0.6 and config.engine_timeout_s() == 0.6  # 가짜 엔진의 기본값
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "700")
    service = main.tts_service
    assert make(service, SECRET) is None  # 이 턴은 소리 없이 말한다(뒤의 호출은 asyncio.run이 끝나며 함께 끝난다)
    assert service.stats["timeout"] == 1 and len(service.cache) == 0


def test_engine_under_the_limit_is_fine(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "50")
    assert make(main.tts_service, SECRET) is not None


def test_turn_time_left_shortens_the_limit(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "200")
    service = main.tts_service
    assert make(service, SECRET, left_s=0.25) is None  # min(0.6, 0.25 − 0.1) = 0.15초
    assert make(service, SECRET, left_s=0.1) is None  # 남은 시간이 거의 없으면 부르지 않는다
    assert service.stats["timeout"] == 2


def test_engine_failure_gives_no_speech_id(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_RESULT", "failed")
    assert make(main.tts_service, SECRET) is None
    assert main.tts_service.stats["failed"] == 1


@pytest.mark.parametrize("adapter", [engine.GoogleChirpEngine()])
def test_real_adapters_are_not_implemented(adapter):
    with pytest.raises(engine.TtsEngineError, match="not_implemented"):
        asyncio.run(adapter.synthesize("안녕하세요"))


# --- 로그 ------------------------------------------------------------------------------------


def test_logs_never_carry_the_sentence(fake, monkeypatch, caplog, http):
    service = main.tts_service
    with caplog.at_level(logging.DEBUG):
        speech_id = make(service, SECRET)
        http.get("/v1/speech/" + speech_id)
        monkeypatch.setenv("TTS_FAKE_RESULT", "failed")
        make(service, SECRET + "실패")
        monkeypatch.setenv("TTS_FAKE_RESULT", "ok")
        monkeypatch.setenv("TTS_FAKE_DELAY_MS", "700")
        make(service, SECRET + "느림")
        monkeypatch.setenv("TTS_DAILY_CALLS", "0")
        make(service, SECRET + "한도")
    assert caplog.records  # 실패·한도 로그는 남는다
    assert SECRET not in caplog.text
    assert all(SECRET not in repr(r.args) for r in caplog.records)
    assert all(SECRET not in repr(e.model_dump()) for e in main.store.all())


# --- 턴·모드 안내·준비 질문 -----------------------------------------------------------------------


@pytest.mark.pipeline
def test_turn_reply_carries_a_speech_id_that_plays(fake, http):
    demo = Demo(http)
    reply = demo.say("추천해 줘")
    assert reply.speech_id and reply.text
    response = http.get("/v1/speech/" + reply.speech_id)
    assert response.status_code == 200 and response.headers["content-type"] == "audio/mpeg"
    again = demo.say("추천해 줘")
    assert (again.text, again.speech_id) == (reply.text, reply.speech_id)  # 같은 고정 문장은 캐시의 같은 ID
    assert main.tts_service.stats["hit"] >= 1


@pytest.mark.pipeline
def test_slow_engine_turn_still_speaks_without_speech_id(fake, http, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "700")
    reply = Demo(http).say("추천해 줘")
    assert reply.text and reply.speech_id is None


def test_mode_announce_uses_the_fixed_sentence_sound(fake, http):
    import time

    demo = Demo(http)
    response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": "m-tts-1", "mode": "daily"})
    assert response.status_code == 200, response.text
    # 안내 소리는 뒤에서 만든다(PUT은 기다리지 않는다). 다 만든 뒤의 안내에는 speech_id가 붙는다.
    until = time.monotonic() + 3
    while main.tts_service.summary()["inflight"] and time.monotonic() < until:
        time.sleep(0.01)
    assert all(main.tts_service.cached(text) for text in main.core_module.ANNOUNCE_TEXT.values())
    response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": "m-tts-1b", "mode": "travel"})
    assert response.status_code == 200, response.text
    [event] = [e for e in main.core.bus.history(demo.session) if e.type == "mode.changed"][-1:]
    said = event.data.announce
    assert said is not None and said.speech_id and said.speech_id == main.tts_service.cached(said.text)
    assert http.get("/v1/speech/" + said.speech_id).status_code == 200


def test_mode_announce_without_tts_has_no_speech_id(http):
    demo = Demo(http)
    http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": "m-tts-2", "mode": "daily"})
    [event] = [e for e in main.core.bus.history(demo.session) if e.type == "mode.changed"][-1:]
    assert event.data.announce is not None and event.data.announce.speech_id is None


def test_prep_question_reply_has_a_speech_id(fake, http):
    demo = Demo(http)
    body = http.post("/v1/trips/%s/ask" % demo.trip_id, json={"request_id": "ask-tts-1"}).json()
    speech_id = body["reply"]["speech_id"]
    assert speech_id and http.get("/v1/speech/" + speech_id).status_code == 200
