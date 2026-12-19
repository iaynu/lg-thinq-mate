"""시연 음성 2단계: 턴은 소리를 기다리지 않는다. speech_for는 만들기를 시작만 하고 ID를 바로 주고, GET(audio_wait)이
진행 중인 호출을 최대 3.5초 기다렸다가 낸다. 취소된 턴·재설정·합치기·실패 404·하루 한도·동시 GET·늦게 끝나는 문장의
순서, 턴 지표(template_id·적중·누락). 실제 엔진은 부르지 않는다(가짜 엔진)."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo
from tts import config, engine
from tts.sentences import split_sentences
from tts.service import TtsService

TEXT = "오후 6시까지로 할게요. 가장 잘 맞는 곳은 가상 빵집이에요. 이대로 확정할까요?"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_GET_WAIT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS",
                 "TTS_DAILY_CALLS", "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_PREGEN_DIR",
                 "TTS_PREGEN_TEXTS"):
        monkeypatch.delenv(name, raising=False)
    main.state.clear()
    main.tts_service.reset()
    yield
    main.tts_service.reset()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")


def slow_by_sentence(monkeypatch, delays):
    """문장마다 다른 시간이 걸리는 가짜 엔진(delays: 문장 → 초). 부른 문장과 끝난 순서를 적는다."""
    called, finished = [], []

    async def synthesize(self, text):
        called.append(text)
        await asyncio.sleep(delays.get(text, 0.0))
        finished.append(text)
        return engine.silent_mp3(len(text))

    monkeypatch.setattr(engine.FakeEngine, "synthesize", synthesize)
    return called, finished


# --- 1. 턴은 기다리지 않는다, GET이 기다린다 --------------------------------------------------------


def test_speech_for_returns_at_once_even_when_the_engine_is_slow(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "3000")
    service = TtsService()

    async def scenario():
        started = time.perf_counter()
        speech_id = await service.speech_for(TEXT)
        took = time.perf_counter() - started
        return speech_id, took, service.summary()["inflight"]

    speech_id, took, inflight = asyncio.run(scenario())
    assert speech_id and took < 1.0 and inflight == 3  # 엔진(3초)을 기다리지 않았다. 세 문장 모두 뒤에서 만드는 중


def test_get_waits_for_sentences_that_finish_out_of_order(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    called, finished = slow_by_sentence(monkeypatch, {first: 0.3, second: 0.05, third: 0.15})
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        return await service.audio_wait(speech_id)

    audio = asyncio.run(scenario())
    assert finished == [second, third, first]  # 늦게 끝난 순서와 상관없이
    assert audio == b"".join(engine.silent_mp3(len(s)) for s in (first, second, third))  # 글 순서대로 잇는다
    assert sorted(called) == sorted([first, second, third])


def test_get_for_an_unknown_id_is_404_without_waiting(fake):
    service = TtsService()

    async def scenario():
        started = time.perf_counter()
        audio = await service.audio_wait("sp-" + "0" * 32)
        return audio, time.perf_counter() - started

    audio, took = asyncio.run(scenario())
    assert audio is None and took < 1.0 and service.stats["timeout"] == 0  # GET 기다림(3.5초)까지 가지 않았다


def test_get_wait_env_is_bounded(monkeypatch):
    assert config.get_wait_s() == 3.5
    monkeypatch.setenv("TTS_GET_WAIT_S", "1.2")
    assert config.get_wait_s() == 1.2
    monkeypatch.setenv("TTS_GET_WAIT_S", "3.5")
    assert config.get_wait_s() == 3.5  # 상한(3.5초)은 받는다
    monkeypatch.setenv("TTS_GET_WAIT_S", "3.6")
    assert config.get_wait_s() == 3.5  # 상한을 넘으면 기본값(셸 소리 받기 제한 4초보다 짧아야 한다)
    monkeypatch.setenv("TTS_GET_WAIT_S", "9")
    assert config.get_wait_s() == 3.5  # 범위(0.1~3.5) 밖이면 기본값


def test_old_engine_timeout_setting_no_longer_makes_the_turn_wait(fake, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE_TIMEOUT_S", "0.1")  # 예전 설정이 남아 있어도
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        return speech_id, await service.audio_wait(speech_id)

    speech_id, audio = asyncio.run(scenario())
    assert speech_id and audio is not None and service.stats["timeout"] == 0


# --- 2. 취소·재설정·합치기·실패·한도 ---------------------------------------------------------------


def test_cancelled_turn_keeps_making_its_sound_and_counts_the_quota_once(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "200")
    service = TtsService()

    async def scenario():
        async def turn():
            speech_id = await service.speech_for(TEXT)
            await asyncio.sleep(10)  # 반영을 기다리는 턴
            return speech_id

        task = asyncio.ensure_future(turn())
        await asyncio.sleep(0.02)
        task.cancel()  # 끼어들기로 턴이 버려졌다(반영 전)
        await asyncio.sleep(0.4)
        return service.cached(TEXT)

    assert asyncio.run(scenario()) is not None  # 버려진 턴의 소리도 캐시에 남아 다음 턴이 쓴다
    assert service.stats["made"] == 3 and service.summary()["calls_today"] == 3


def test_two_turns_with_the_same_reply_share_the_calls(fake, monkeypatch):
    called, _ = slow_by_sentence(monkeypatch, {sentence: 0.1 for sentence in split_sentences(TEXT)})
    service = TtsService()

    async def scenario():
        a, b = await asyncio.gather(service.speech_for(TEXT), service.speech_for(TEXT))
        audios = await asyncio.gather(service.audio_wait(a), service.audio_wait(b), service.audio_wait(a))
        return a, b, audios

    a, b, audios = asyncio.run(scenario())
    assert a == b and len(called) == 3 and service.stats["joined"] == 3
    assert audios[0] and audios[0] == audios[1] == audios[2]  # 동시에 온 GET 셋이 같은 소리를 받는다


def test_two_replies_sharing_a_sentence_make_it_once(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    called, _ = slow_by_sentence(monkeypatch, {first: 0.1})
    service = TtsService()

    async def scenario():
        a = await service.speech_for(TEXT)
        b = await service.speech_for(first + " 다른 문장이에요.")
        return await service.audio_wait(a), await service.audio_wait(b)

    a, b = asyncio.run(scenario())
    assert a and b and called.count(first) == 1


def test_reset_during_get_wait_gives_404_and_no_old_sound(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "200")
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        waiting = asyncio.ensure_future(service.audio_wait(speech_id))
        await asyncio.sleep(0.05)
        service.reset()  # 서버 상태 비우기(새 비밀값)
        audio = await waiting
        await asyncio.sleep(0.3)
        return audio

    assert asyncio.run(scenario()) is None
    assert len(service.cache) == 0  # 옛 세대의 호출은 끝나도 캐시에 넣지 않는다


def test_one_failed_sentence_makes_the_whole_reply_404(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)

    async def synthesize(self, text):
        await asyncio.sleep(0.02)
        if text == second:
            raise engine.TtsEngineError("http_500")
        return engine.silent_mp3(1)

    monkeypatch.setattr(engine.FakeEngine, "synthesize", synthesize)
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        return speech_id, await service.audio_wait(speech_id)

    speech_id, audio = asyncio.run(scenario())
    assert speech_id and audio is None and service.stats["failed"] == 1
    assert service.stats["made"] == 2  # 다른 문장은 캐시에 남는다(다음 응답이 쓴다)


def test_daily_limit_is_known_at_the_turn_so_no_id(fake, monkeypatch):
    monkeypatch.setenv("TTS_DAILY_CALLS", "2")
    service = TtsService()

    async def scenario():
        return await service.speech_for(TEXT)  # 문장 셋 중 셋째에서 한도

    assert asyncio.run(scenario()) is None and service.stats["limit"] == 1
    assert service.summary()["calls_today"] == 2


def test_get_gives_up_at_its_wait_but_the_call_finishes(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "400")
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        early = await service.audio_wait(speech_id)
        await asyncio.sleep(0.45)
        return early, await service.audio_wait(speech_id)

    early, late = asyncio.run(scenario())
    assert early is None and late is not None and service.stats["timeout"] == 1


# --- 3. 서버 경로: 턴·준비 질문은 기다리지 않고 GET이 기다린다, 턴 지표 -----------------------------------


@pytest.mark.pipeline
def test_turn_and_ask_do_not_wait_for_a_slow_engine(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "2500")
    with TestClient(main.app) as http:
        demo = Demo(http)
        started = time.perf_counter()
        reply = demo.say("추천해 줘")
        turn_s = time.perf_counter() - started
        started = time.perf_counter()
        body = http.post("/v1/trips/%s/ask" % demo.trip_id, json={"request_id": "ask-nowait-1"}).json()
        ask_s = time.perf_counter() - started
        assert reply.speech_id and body["reply"]["speech_id"]
        assert turn_s < 2.0 and ask_s < 1.0  # 2.5초 걸리는 소리를 기다리지 않았다
        started = time.perf_counter()
        response = http.get("/v1/speech/" + body["reply"]["speech_id"])
        assert response.status_code == 200 and time.perf_counter() - started > 1.0  # GET이 기다렸다


@pytest.mark.pipeline
def test_turn_metric_has_template_id_and_cache_hits(fake):
    with TestClient(main.app) as http:
        demo = Demo(http)
        demo.say("추천해 줘")
        first = [e for e in main.core.metrics.all() if e.type == "turn_completed"][-1].payload["tts"]
        reply = demo.say("추천해 줘")
        http.get("/v1/speech/" + reply.speech_id)
        second = [e for e in main.core.metrics.all() if e.type == "turn_completed"][-1].payload["tts"]
    assert first["template_id"] and first["sentences"] >= 1 and first["miss"] >= 1 and first["speech"] is True
    assert second["template_id"] == first["template_id"]
    assert second["hit"] == second["sentences"] and second["miss"] == 0  # 같은 응답은 모두 캐시에서
    assert set(first) == {"template_id", "sentences", "hit", "miss", "speech"}  # 수와 ID뿐(글 없음)


@pytest.mark.pipeline
def test_turn_metric_has_no_tts_when_off():
    with TestClient(main.app) as http:
        Demo(http).say("추천해 줘")
    assert "tts" not in [e for e in main.core.metrics.all() if e.type == "turn_completed"][-1].payload


def test_a_sentence_call_cancelled_elsewhere_is_404_not_an_error(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        waiting = asyncio.ensure_future(service.audio_wait(speech_id))
        await asyncio.sleep(0.05)
        for _, task in list(service._inflight.values())[:1]:
            task.cancel()  # 서버 종료 등으로 문장 호출 하나가 취소됐다
        return await waiting

    assert asyncio.run(scenario()) is None
