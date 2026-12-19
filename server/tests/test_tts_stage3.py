"""시연 음성 3단계: 미리 데우기는 한 번에 하나씩, 호출 마감은 실제 시작부터, GET은 문장 하나의 실패를 알면 바로 404,
시간 초과가 연달아 나면 30초 동안 캐시에 다 있는 응답에만 speech_id를 주는 쉼. 순서 뒤섞기·늦은 응답·동시 도착을 함께 본다.
실제 OpenAI는 부르지 않는다(가짜 엔진, OpenAI 호출 자리는 모의 함수, 키는 가짜 값)."""

import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo
from tts import config, engine
from tts.sentences import split_sentences
from tts.service import TtsService

TEXT = "오후 6시까지로 할게요. 가장 잘 맞는 곳은 가상 빵집이에요. 이대로 확정할까요?"
WARM = ["여행을 마칠게요.", "알겠어요.", "좋아요.", "안내를 시작할게요.", "잠시만요."]
FAKE_KEY = "sk-test-KEY-VALUE-0123456789"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_GET_WAIT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS",
                 "TTS_DAILY_CALLS", "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_PREGEN_DIR",
                 "TTS_PREGEN_TEXTS", "TTS_TIMEOUT_REST", "OPENAI_API_KEY", "TTS_OPENAI_VOICE",
                 "TTS_OPENAI_INSTRUCTIONS"):
        monkeypatch.delenv(name, raising=False)
    main.state.clear()
    main.tts_service.reset()
    yield
    main.tts_service.reset()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")


class Clock:
    """쉼의 길이를 재는 시험용 단조 시계."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def tracked_engine(monkeypatch, delays=None, default=0.0, fail=()):
    """문장마다 걸리는 시간·실패를 정하는 가짜 엔진. 부른 문장, 끝난 순서, 동시에 돈 최대 수를 적는다."""
    delays = delays or {}
    seen = {"called": [], "finished": [], "running": 0, "max_running": 0}

    async def synthesize(self, text):
        seen["called"].append(text)
        seen["running"] += 1
        seen["max_running"] = max(seen["max_running"], seen["running"])
        try:
            await asyncio.sleep(delays.get(text, default))
        finally:
            seen["running"] -= 1
        seen["finished"].append(text)
        if text in fail:
            raise engine.TtsEngineError("http_500")
        return engine.silent_mp3(len(text))

    monkeypatch.setattr(engine.FakeEngine, "synthesize", synthesize)
    return seen


async def settle(service, limit_s=30.0):
    """데우기 줄과 진행 중 호출이 모두 끝날 때까지 기다린다(넉넉히: 끝나면 바로 돌아간다)."""
    until = time.perf_counter() + limit_s
    while time.perf_counter() < until:
        summary = service.summary()
        if not summary["inflight"] and not summary["warm_queue"]:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("데우기가 끝나지 않았다")


# --- 1. 미리 데우기는 한 번에 하나씩 -------------------------------------------------------------------


def test_warm_runs_one_sentence_at_a_time(fake, monkeypatch):
    seen = tracked_engine(monkeypatch, default=0.03)
    service = TtsService()

    async def scenario():
        queued = service.warm_soon(WARM)
        await settle(service)
        return queued

    assert asyncio.run(scenario()) == len(WARM)
    assert seen["max_running"] == 1  # 풀을 하나 넘게 차지하지 않는다
    assert seen["called"] == WARM  # 넣은 순서대로
    assert service.stats["warmed"] == len(WARM) and all(service.cached(text) for text in WARM)


def test_reply_sentences_start_at_once_while_warming(fake, monkeypatch):
    seen = tracked_engine(monkeypatch, default=1.0)  # 줄을 섰다면 데우기(1초) 뒤에 1초 더: 2초
    service = TtsService()

    async def scenario():
        service.warm_soon(WARM)
        await asyncio.sleep(0.01)
        speech_id = await service.speech_for(TEXT)
        inflight = service.summary()["inflight"]
        started = time.perf_counter()
        audio = await service.audio_wait(speech_id)
        return inflight, audio, time.perf_counter() - started

    inflight, audio, took = asyncio.run(scenario())
    assert inflight == 4  # 데우기 하나 + 응답 세 문장(데우기 뒤에 줄 서지 않는다)
    assert audio is not None and took < 1.7
    assert seen["max_running"] == 4


def test_warm_skips_a_sentence_the_reply_already_started(fake, monkeypatch):
    first = split_sentences(TEXT)[0]
    seen = tracked_engine(monkeypatch, default=0.05)
    service = TtsService()

    async def scenario():
        service.warm_soon(["잠시만요.", first])  # 첫째를 만드는 동안 응답이 같은 문장을 먼저 시작한다
        await asyncio.sleep(0.01)
        await service.speech_for(TEXT)
        await settle(service)

    asyncio.run(scenario())
    assert seen["called"].count(first) == 1 and service.stats["joined"] == 0
    assert service.stats["warmed"] == 1


def test_warm_queue_does_not_repeat_and_skips_cached(fake, monkeypatch):
    seen = tracked_engine(monkeypatch, default=0.02)
    service = TtsService()

    async def scenario():
        counts = [service.warm_soon(["알겠어요. 좋아요."]), service.warm_soon(["좋아요. 알겠어요."])]
        await settle(service)
        counts.append(service.warm_soon(["알겠어요."]))  # 이미 캐시에 있다
        return counts

    assert asyncio.run(scenario()) == [2, 0, 0]
    assert sorted(seen["called"]) == ["알겠어요.", "좋아요."]


def test_reset_stops_the_warm_queue(fake, monkeypatch):
    seen = tracked_engine(monkeypatch, default=0.1)
    service = TtsService()

    async def scenario():
        service.warm_soon(WARM)
        await asyncio.sleep(0.03)
        service.reset()
        await asyncio.sleep(0.3)

    asyncio.run(scenario())
    assert seen["called"] == WARM[:1] and len(service.cache) == 0


def test_warm_stops_at_the_daily_limit(fake, monkeypatch):
    monkeypatch.setenv("TTS_DAILY_CALLS", "2")
    seen = tracked_engine(monkeypatch)
    service = TtsService()

    async def scenario():
        service.warm_soon(WARM)
        await settle(service)

    asyncio.run(scenario())
    assert seen["called"] == WARM[:2] and service.summary()["warm_queue"] == 0 and service.stats["limit"] == 1


def test_warm_keeps_going_after_a_failed_sentence(fake, monkeypatch):
    seen = tracked_engine(monkeypatch, fail={WARM[1]})
    service = TtsService()

    async def scenario():
        service.warm_soon(WARM[:3])
        await settle(service)

    asyncio.run(scenario())
    assert seen["called"] == WARM[:3] and seen["max_running"] == 1
    assert service.cached(WARM[0]) and service.cached(WARM[2]) and not service.cached(WARM[1])


# --- 1-2. 호출 마감은 풀에서 실제로 시작한 때부터 ------------------------------------------------------


@pytest.fixture
def openai_on(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


def fill_pool(seconds):
    """엔진 스레드 풀을 모두 seconds 동안 막는다. 모두 시작했을 때 돌아온다."""
    started = threading.Barrier(engine.POOL_SIZE + 1)

    def block():
        started.wait()
        time.sleep(seconds)

    futures = [engine._POOL.submit(block) for _ in range(engine.POOL_SIZE)]
    started.wait()
    return futures


def test_call_deadline_counts_from_the_real_start_not_the_queue(openai_on):
    seen = {}

    def post(body, key, deadline):
        seen["left"] = deadline - time.monotonic()
        return b"ID3" + b"\x00" * 50

    async def scenario():
        blockers = fill_pool(0.3)
        started = time.perf_counter()
        audio = await engine.OpenAiTtsEngine(post=post, timeout_s=0.5).synthesize("안녕하세요.")
        for future in blockers:
            future.result()
        return audio, time.perf_counter() - started

    audio, took = asyncio.run(scenario())
    assert audio.startswith(b"ID3") and took >= 0.25  # 줄을 섰고
    assert seen["left"] > 0.4  # 마감은 줄 선 0.3초를 빼지 않은 0.5초 그대로다


def test_a_call_that_cannot_start_in_time_is_not_made(openai_on):
    calls = []

    def post(body, key, deadline):
        calls.append(1)
        return b"ID3"

    async def scenario():
        blockers = fill_pool(0.4)
        with pytest.raises(engine.TtsEngineError, match="queue_timeout"):
            await engine.OpenAiTtsEngine(post=post, timeout_s=1.0, queue_max_s=0.1).synthesize("안녕하세요.")
        for future in blockers:
            future.result()
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert calls == []  # 줄에서 빠져 부르지 않았다(하루 한도는 이미 셌다: 서비스가 시작할 때 센다)


def test_slow_call_after_a_queue_still_has_its_full_deadline(openai_on):
    """줄 선 뒤 시작한 호출이 0.35초 걸려도 마감 0.5초 안이라 성공한다(예전에는 줄 선 0.3초를 빼서 실패했다)."""

    def post(body, key, deadline):
        time.sleep(0.35)
        if time.monotonic() > deadline:
            raise engine.TtsEngineError("timeout")
        return b"ID3" + b"\x00" * 50

    async def scenario():
        blockers = fill_pool(0.3)
        audio = await engine.OpenAiTtsEngine(post=post, timeout_s=0.5).synthesize("안녕하세요.")
        for future in blockers:
            future.result()
        return audio

    assert asyncio.run(scenario()).startswith(b"ID3")


# --- 2. GET은 문장 하나의 실패를 알면 바로 404 -------------------------------------------------------------


def test_get_is_404_as_soon_as_one_sentence_fails(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    seen = tracked_engine(monkeypatch, delays={first: 3.0, second: 0.05, third: 0.6}, fail={second})
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        started = time.perf_counter()
        audio = await service.audio_wait(speech_id)
        took = time.perf_counter() - started
        await settle(service)
        return audio, took

    audio, took = asyncio.run(scenario())
    assert audio is None and took < 1.5  # 남은 3초를 기다리지 않았다
    assert service.stats["failed_fast"] == 1 and service.stats["timeout"] == 0
    assert seen["finished"][-1] == first and service.stats["made"] == 2  # 남은 호출은 끝까지 받아 캐시에 넣었다


def test_get_still_404_when_the_failing_sentence_finishes_last(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    tracked_engine(monkeypatch, delays={first: 0.02, second: 0.04, third: 0.15}, fail={third})
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        return await service.audio_wait(speech_id)

    assert asyncio.run(scenario()) is None and service.stats["failed_fast"] == 1


def test_concurrent_gets_all_return_404_early(fake, monkeypatch):
    first, second, _ = split_sentences(TEXT)
    tracked_engine(monkeypatch, delays={first: 3.0, second: 0.05}, fail={second})
    service = TtsService()

    async def scenario():
        speech_id = await service.speech_for(TEXT)
        started = time.perf_counter()
        results = await asyncio.gather(*(service.audio_wait(speech_id) for _ in range(3)))
        took = time.perf_counter() - started
        await settle(service)
        return results, took

    results, took = asyncio.run(scenario())
    assert results == [None, None, None] and took < 1.5 and service.stats["failed_fast"] == 3  # 남은 3초를 기다리지 않았다


def test_a_failed_get_does_not_cancel_the_other_calls(fake, monkeypatch):
    """한 응답의 GET이 일찍 404를 내도, 같은 문장을 쓰는 다른 응답은 그 문장을 받는다(합친 호출이 취소되지 않는다)."""
    first, second, _ = split_sentences(TEXT)
    tracked_engine(monkeypatch, delays={first: 0.2, second: 0.02}, fail={second})
    service = TtsService()

    async def scenario():
        failing = await service.speech_for(TEXT)
        lone = await service.speech_for(first)  # 같은 첫 문장만 쓰는 응답
        early = await service.audio_wait(failing)
        return early, await service.audio_wait(lone)

    early, lone = asyncio.run(scenario())
    assert early is None and lone is not None and service.stats["joined"] == 1


# --- 3. 시간 초과 쉼 ---------------------------------------------------------------------------------


def time_out_once(service, text):
    """새 문장 응답 하나의 GET이 시간 초과로 끝나게 한다(같은 이벤트 루프 안에서 부른다)."""
    async def run():
        speech_id = await service.speech_for(text)
        assert speech_id is not None
        assert await service.audio_wait(speech_id) is None
    return run()


@pytest.fixture
def slow(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")


def test_three_timeouts_in_a_row_start_a_30s_rest(slow, caplog):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        for n in range(config.REST_AFTER_TIMEOUTS):
            await time_out_once(service, "새 문장 %d번이에요." % n)
        resting = service.resting()
        report = {}
        speech_id = await service.speech_for("쉬는 동안의 새 문장이에요.", report=report)
        return resting, speech_id, report, service.summary()

    with caplog.at_level("WARNING", logger="travel_mate.tts"):
        resting, speech_id, report, summary = asyncio.run(scenario())
    assert resting and speech_id is None and report.get("rest") is True
    assert summary["calls_today"] == 3  # 쉬는 동안의 새 문장은 만들지 않았다(시간 초과난 호출 셋만)
    assert summary["rests"] == 1 and summary["rested"] == 1 and summary["timeout"] == 3
    assert summary["rest"]["resting"] is True and summary["rest"]["left_s"] == 30.0
    assert summary["rest"]["timeouts_in_row"] == 0  # 쉬기를 시작할 때 0으로
    assert "시간 초과가 연속 3번" in caplog.text and "쉬는 동안" not in caplog.text  # 글은 로그에 없다


def test_rest_still_gives_ids_for_fully_cached_replies_and_ends_by_itself(slow, monkeypatch):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        monkeypatch.setenv("TTS_GET_WAIT_S", "3.5")
        cached_id = await service.speech_for(TEXT)
        assert await service.audio_wait(cached_id) is not None  # 미리 캐시에 넣어 둔다
        monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
        for n in range(3):
            await time_out_once(service, "새 문장 %d번이에요." % n)
        during = await service.speech_for(TEXT), await service.speech_for("새로운 문장이에요.")
        clock.now += config.REST_S - 0.1
        still = await service.speech_for("새로운 문장이에요.")
        clock.now += 0.2
        after = await service.speech_for("새로운 문장이에요.")
        return cached_id, during, still, after

    cached_id, (cached_during, new_during), still, after = asyncio.run(scenario())
    assert cached_during == cached_id and new_during is None and still is None
    assert after is not None and not service.resting()  # 30초가 지나면 저절로 풀린다


def test_a_get_that_gets_its_sound_resets_the_count(slow, monkeypatch):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        await time_out_once(service, "첫째 문장이에요.")
        await time_out_once(service, "둘째 문장이에요.")
        monkeypatch.setenv("TTS_GET_WAIT_S", "3.5")
        speech_id = await service.speech_for("셋째 문장이에요.")
        assert await service.audio_wait(speech_id) is not None  # 기다려서 받았다: 0으로
        monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
        await time_out_once(service, "넷째 문장이에요.")
        return service.summary()["rest"]

    rest = asyncio.run(scenario())
    assert rest["resting"] is False and rest["timeouts_in_row"] == 1 and service.stats["rests"] == 0


def test_cache_hit_gets_do_not_reset_the_count(slow, monkeypatch):
    """캐시에서 바로 낸 GET은 엔진이 빠른지 말해 주지 않으므로 연속 수를 건드리지 않는다."""
    service = TtsService(monotonic=Clock())

    async def scenario():
        monkeypatch.setenv("TTS_GET_WAIT_S", "3.5")
        cached_id = await service.speech_for(TEXT)
        await service.audio_wait(cached_id)
        monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
        for n in range(3):
            await time_out_once(service, "새 문장 %d번이에요." % n)
            assert await service.audio_wait(cached_id) is not None
        return service.resting()

    assert asyncio.run(scenario()) is True


def test_engine_failures_neither_count_nor_reset(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_RESULT", "failed")
    service = TtsService(monotonic=Clock())

    async def scenario():
        for n in range(4):
            speech_id = await service.speech_for("실패 문장 %d번이에요." % n)
            assert await service.audio_wait(speech_id) is None
        return service.summary()["rest"]

    rest = asyncio.run(scenario())
    assert rest["timeouts_in_row"] == 0 and rest["resting"] is False and service.stats["failed_fast"] == 4


def test_concurrent_timeouts_start_one_rest(slow):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        ids = [await service.speech_for("동시 문장 %d번이에요." % n) for n in range(3)]
        results = await asyncio.gather(*(service.audio_wait(speech_id) for speech_id in ids))
        return results

    assert asyncio.run(scenario()) == [None, None, None]
    assert service.stats["rests"] == 1 and service.resting()


def test_late_calls_finishing_during_rest_fill_the_cache(slow):
    """쉬기를 부른 호출들도 마감까지 끝나 캐시에 들어간다. 쉬는 중에도 그 응답에는 speech_id를 준다."""
    service = TtsService(monotonic=Clock())
    texts = ["늦은 문장 %d번이에요." % n for n in range(3)]

    async def scenario():
        for text in texts:
            await time_out_once(service, text)
        await settle(service)
        return [await service.speech_for(text) for text in texts]

    ids = asyncio.run(scenario())
    assert service.resting() and all(ids) and service.stats["rested"] == 0


def test_timeouts_during_rest_start_a_new_rest_from_the_last_one(slow, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")  # GET 여섯 번(0.6초) 동안 어느 호출도 끝나지 않게
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        ids = [await service.speech_for("앞 문장 %d번이에요." % n) for n in range(6)]  # 쉬기 전에 받은 ID들
        for speech_id in ids[:3]:
            assert await service.audio_wait(speech_id) is None
        first_rest = service.summary()["rest"]["left_s"]
        clock.now += 10
        for speech_id in ids[3:]:
            assert await service.audio_wait(speech_id) is None  # 쉬기 전에 받은 ID의 GET이 쉬는 중에 시간 초과
        return first_rest, service.summary()["rest"]["left_s"]

    first_rest, second_rest = asyncio.run(scenario())
    assert first_rest == 30.0 and second_rest == 30.0 and service.stats["rests"] == 2


def test_rest_can_be_turned_off(slow, monkeypatch):
    monkeypatch.setenv("TTS_TIMEOUT_REST", "off")
    service = TtsService(monotonic=Clock())

    async def scenario():
        for n in range(4):
            await time_out_once(service, "꺼진 쉼 문장 %d번이에요." % n)
        return await service.speech_for("다음 새 문장이에요."), service.summary()["rest"]

    speech_id, rest = asyncio.run(scenario())
    assert speech_id is not None and rest == {"on": False, "resting": False, "left_s": 0.0, "timeouts_in_row": 4,
                                              "after": 3, "rest_s": 30.0, "probation": False}
    assert service.stats["rests"] == 0


def test_turning_rest_off_ends_a_running_rest(slow, monkeypatch):
    service = TtsService(monotonic=Clock())

    async def scenario():
        for n in range(3):
            await time_out_once(service, "문장 %d번이에요." % n)
        assert service.resting()
        monkeypatch.setenv("TTS_TIMEOUT_REST", "off")
        return await service.speech_for("다음 새 문장이에요.")

    assert asyncio.run(scenario()) is not None


def test_rest_switch_values(monkeypatch, caplog):
    for raw, expected in (("", True), ("on", True), ("TRUE", True), ("off", False), ("0", False), ("no", False)):
        monkeypatch.setenv("TTS_TIMEOUT_REST", raw)
        assert config.timeout_rest() is expected
    monkeypatch.setenv("TTS_TIMEOUT_REST", "maybe-later")
    with caplog.at_level("WARNING", logger="travel_mate.tts"):
        assert config.timeout_rest() is True
    assert "TTS_TIMEOUT_REST" in caplog.text


def test_warm_does_not_call_during_rest(slow, monkeypatch):
    service = TtsService(monotonic=Clock())

    async def scenario():
        for n in range(3):
            await time_out_once(service, "문장 %d번이에요." % n)
        await settle(service)
        before = service.summary()["calls_today"]
        queued = service.warm_soon(WARM)
        await asyncio.sleep(0.05)
        return queued, service.summary()["calls_today"] - before

    assert asyncio.run(scenario()) == (0, 0)


def test_rest_starting_drops_the_waiting_warm_queue(fake, monkeypatch):
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    seen = tracked_engine(monkeypatch, delays={WARM[0]: 0.6}, default=0.3)
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        service.warm_soon(WARM)  # 첫째가 0.6초 도는 동안(GET 셋이 0.3초에 끝난다) 쉬기가 시작된다
        await asyncio.sleep(0.01)  # 데우기 첫째가 먼저 시작한다(응답 호출이 돌면 데우기는 시작하지 않는다, 4단계)
        for n in range(3):
            await time_out_once(service, "문장 %d번이에요." % n)
        await settle(service)

    asyncio.run(scenario())
    assert [text for text in seen["called"] if text in WARM] == WARM[:1] and service.summary()["warm_queue"] == 0


# --- 4. 서버 경로: 지표와 턴 기록 -----------------------------------------------------------------------


def test_metrics_summary_shows_the_rest(fake):
    with TestClient(main.app) as http:
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert tts["rest"] == {"on": True, "resting": False, "left_s": 0.0, "timeouts_in_row": 0, "after": 3,
                           "rest_s": 30.0, "probation": False}
    assert {"failed_fast", "warmed", "rests", "rested", "warm_queue"} <= set(tts)


@pytest.mark.pipeline
def test_turn_during_rest_has_no_speech_id_and_says_why(fake, monkeypatch):
    with TestClient(main.app) as http:
        demo = Demo(http)
        main.tts_service._rest_until = main.tts_service._monotonic() + 30.0  # 쉬는 중(연속 시간 초과 뒤)
        reply = demo.say("추천해 줘")
        payload = [e for e in main.core.metrics.all() if e.type == "turn_completed"][-1].payload["tts"]
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert reply.speech_id is None and payload["rest"] is True and payload["speech"] is False
    assert tts["rest"]["resting"] is True and tts["rested"] >= 1


def test_mode_change_during_rest_does_not_warm(fake):
    with TestClient(main.app) as http:
        main.tts_service._rest_until = main.tts_service._monotonic() + 30.0
        response = http.put("/v1/sessions/s-rest/mode", json={"request_id": "mode-rest-1", "mode": "care"})
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert response.status_code == 200
    assert tts["warm_queue"] == 0 and tts["warmed"] == 0 and tts["calls_today"] == 0
