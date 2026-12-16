"""시연 음성 4단계: 쉼이 풀린 뒤 첫 결과로 다시 쉬기(probation), 같은 speech_id의 시간 초과는 한 번만 세기와 센 ID의
수명(counted_window_s, 그 뒤 같은 ID의 새 호출은 새로 센다), 기다려서 받은 GET 수(waited), 응답 호출이 도는 동안 데우기를
시작하지 않기. 순서 뒤섞기·늦은 응답·동시 도착을 함께 본다.
실제 OpenAI는 부르지 않는다(가짜 엔진만)."""

import asyncio
import random

import pytest
from fastapi.testclient import TestClient

from app import main
from test_tts_stage3 import WARM, Clock, settle, time_out_once, tracked_engine
from tts import config
from tts.service import TIMED_OUT_MAX, TtsService, counted_window_s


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


@pytest.fixture
def slow(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")


async def rest_once(service):
    for n in range(config.REST_AFTER_TIMEOUTS):
        await time_out_once(service, "쉬게 하는 문장 %d번이에요." % n)
    assert service.resting()


async def get_in_time(service, monkeypatch, text):
    """새 문장 응답의 GET이 기다려서 소리를 받게 한다."""
    monkeypatch.setenv("TTS_GET_WAIT_S", "3.5")
    speech_id = await service.speech_for(text)
    audio = await service.audio_wait(speech_id)
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    return audio


# --- 1. 쉼이 풀린 뒤 첫 결과 ----------------------------------------------------------------------------


def test_first_timeout_after_the_rest_rests_again_at_once(slow, caplog):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        await rest_once(service)
        clock.now += config.REST_S + 0.1
        assert not service.resting() and service.summary()["rest"]["probation"] is True
        await time_out_once(service, "풀린 뒤 첫 문장이에요.")
        return service.summary()

    with caplog.at_level("WARNING", logger="travel_mate.tts"):
        summary = asyncio.run(scenario())
    assert summary["rest"]["resting"] is True and summary["rest"]["left_s"] == 30.0
    assert summary["rests"] == 2 and summary["rest"]["timeouts_in_row"] == 0
    assert "풀린 뒤 첫 GET도 시간 초과" in caplog.text and "풀린 뒤 첫 문장" not in caplog.text  # 글은 로그에 없다


def test_a_get_that_waits_and_gets_its_sound_after_the_rest_goes_back_to_three(slow, monkeypatch):
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        await rest_once(service)
        clock.now += config.REST_S + 0.1
        assert await get_in_time(service, monkeypatch, "풀린 뒤 받은 문장이에요.") is not None
        after_ok = service.summary()["rest"]
        await time_out_once(service, "다시 하나째예요.")
        await time_out_once(service, "다시 둘째예요.")
        two = service.resting()
        await time_out_once(service, "다시 셋째예요.")
        return after_ok, two, service.resting()

    after_ok, two, three = asyncio.run(scenario())
    assert after_ok["probation"] is False and after_ok["timeouts_in_row"] == 0
    assert two is False and three is True and service.stats["rests"] == 2


def test_timeouts_during_the_rest_do_not_rest_again_at_once(slow, monkeypatch):
    """probation은 쉼이 풀린 뒤에만 본다. 쉬는 중의 시간 초과(쉬기 전에 받은 ID)는 평소처럼 하나씩 센다."""
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        ids = [await service.speech_for("앞 문장 %d번이에요." % n) for n in range(4)]
        for speech_id in ids[:3]:
            assert await service.audio_wait(speech_id) is None
        left = service.summary()["rest"]["left_s"]
        clock.now += 10
        assert await service.audio_wait(ids[3]) is None
        return left, service.summary()["rest"]

    left, rest = asyncio.run(scenario())
    assert left == 30.0 and rest["left_s"] == 20.0 and rest["timeouts_in_row"] == 1 and service.stats["rests"] == 1


def test_concurrent_gets_after_the_rest_one_late_success_does_not_end_the_new_rest(slow, monkeypatch):
    """풀린 뒤 동시에 온 GET 둘: 빠른 시간 초과가 먼저면 바로 다시 쉬고, 늦게 받은 쪽은 probation만 지운다."""
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        await rest_once(service)
        await settle(service)
        clock.now += config.REST_S + 0.1
        short_id = await service.speech_for("짧게 기다린 문장이에요.")
        long_id = await service.speech_for("길게 기다린 문장이에요.")
        short, late = await asyncio.gather(service.audio_wait(short_id, wait_s=0.05),
                                           service.audio_wait(long_id, wait_s=3.0))
        return short, late, service.summary()

    short, late, summary = asyncio.run(scenario())
    assert short is None and late is not None
    assert summary["rest"]["resting"] is True and summary["rests"] == 2  # 다시 쉰 것은 그대로
    assert summary["rest"]["probation"] is False and summary["waited"] == 1


def test_turned_off_rest_has_no_probation(slow, monkeypatch):
    monkeypatch.setenv("TTS_TIMEOUT_REST", "off")
    service = TtsService(monotonic=Clock())

    async def scenario():
        for n in range(5):
            await time_out_once(service, "꺼진 쉼 문장 %d번이에요." % n)
        return service.summary()["rest"]

    rest = asyncio.run(scenario())
    assert rest["probation"] is False and rest["resting"] is False and rest["timeouts_in_row"] == 5


# --- 2. 같은 speech_id는 한 번 ------------------------------------------------------------------------------


def test_repeated_gets_for_the_same_id_count_once(slow, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")  # 세 번 다시 받는 동안 호출이 끝나지 않게
    service = TtsService(monotonic=Clock())

    async def scenario():
        speech_id = await service.speech_for("다시 받으려는 문장이에요.")
        for _ in range(3):
            assert await service.audio_wait(speech_id) is None
        return service.summary()

    summary = asyncio.run(scenario())
    assert summary["rest"]["timeouts_in_row"] == 1 and summary["rest"]["resting"] is False
    assert summary["timeout"] == 3  # 셈 timeout은 GET마다


def test_concurrent_gets_for_the_same_id_count_once(slow, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")
    service = TtsService(monotonic=Clock())

    async def scenario():
        speech_id = await service.speech_for("두 곳에서 받는 문장이에요. 둘째 문장이에요.")
        return await asyncio.gather(*(service.audio_wait(speech_id) for _ in range(4)))

    assert asyncio.run(scenario()) == [None] * 4
    assert service.summary()["rest"]["timeouts_in_row"] == 1 and service.stats["rests"] == 0


@pytest.mark.parametrize("seed", range(5))
def test_shuffled_repeats_rest_after_three_distinct_ids(slow, monkeypatch, seed):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")
    service = TtsService(monotonic=Clock())
    order = ["a", "a", "b", "a", "b", "b", "c"]
    head = order[:-1]
    random.Random(seed).shuffle(head)
    order = head + ["c"]  # 셋째 새 ID가 마지막에 온다

    async def scenario():
        ids = {key: await service.speech_for("순서 문장 %s예요." % key) for key in "abc"}
        before = []
        for key in order:
            before.append(service.resting())
            assert await service.audio_wait(ids[key]) is None
        return before

    before = asyncio.run(scenario())
    assert not any(before) and service.resting() and service.stats["rests"] == 1
    assert service.stats["timeout"] == len(order)


def test_a_success_forgets_the_counted_ids(slow, monkeypatch):
    """소리를 받으면 새 연속이다: 그 전에 센 ID가 아직 만드는 중이라 다시 시간 초과면 새로 센다."""
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1500")
    service = TtsService(monotonic=Clock())

    async def scenario():
        slow_id = await service.speech_for("오래 걸리는 문장이에요.")
        assert await service.audio_wait(slow_id) is None
        monkeypatch.setenv("TTS_FAKE_DELAY_MS", "10")
        assert await get_in_time(service, monkeypatch, "빨리 끝나는 문장이에요.") is not None
        assert await service.audio_wait(slow_id) is None
        return service.summary()["rest"]["timeouts_in_row"]

    assert asyncio.run(scenario()) == 1


def test_a_new_call_for_the_same_text_after_the_rest_rests_again_at_once(slow, monkeypatch):
    """풀린 뒤 같은 글의 새 호출이 시간 초과면 새 신호다: 쉬기 전에 센 ID여도 바로 다시 쉰다(probation).
    엔진이 마감을 넘겨 실패하면 캐시에 들어가지 않으므로 같은 글의 다음 응답은 같은 ID로 새 호출을 한다."""
    texts = ["앞 문장 %d번이에요." % n for n in range(3)]
    tracked_engine(monkeypatch, default=0.6, fail=texts)  # 세 GET(0.1초씩)보다 늦게 실패한다: 캐시에 못 들어간다
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        ids = [await service.speech_for(text) for text in texts]
        for speech_id in ids:
            assert await service.audio_wait(speech_id) is None
        assert service.resting()
        await settle(service)
        clock.now += config.REST_S + 0.1
        again = await service.speech_for(texts[0])
        assert again == ids[0] and service.summary()["inflight"] == 1  # 같은 ID의 새 호출
        assert await service.audio_wait(again) is None
        return service.summary()["rest"]

    rest = asyncio.run(scenario())
    assert rest["resting"] is True and rest["probation"] is True and service.stats["rests"] == 2


def test_the_same_reply_timing_out_on_every_new_call_still_rests(slow, monkeypatch):
    """같은 응답이 6번 모두 새 호출로 시간 초과다(엔진이 계속 마감을 넘긴다). 셋째에 쉬고, 쉬는 동안은 speech_id를 주지
    않으며, 풀린 뒤 첫 시간 초과에 바로 다시 쉰다. 차례 사이는 센 ID의 수명보다 길다."""
    text = "계속 느린 문장이에요."
    tracked_engine(monkeypatch, default=0.3, fail=[text])
    clock = Clock()
    service = TtsService(monotonic=clock)
    step = config.REST_S / 2 + 1.0
    assert step > counted_window_s()

    async def scenario():
        given = []
        for _ in range(6):
            speech_id = await service.speech_for(text)
            given.append(speech_id is not None)
            if speech_id is not None:
                assert await service.audio_wait(speech_id) is None
            await settle(service)
            clock.now += step
        return given

    given = asyncio.run(scenario())
    # 1·2·3: 시간 초과 셋 → 쉼, 4: 쉬는 중, 5: 풀린 뒤 첫 시간 초과 → 바로 다시 쉼, 6: 쉬는 중
    assert given == [True, True, True, False, True, False]
    assert service.stats["timeout"] == 4 and service.stats["rests"] == 2 and service.stats["rested"] == 2


def test_the_same_id_counts_once_only_within_its_window(slow):
    """센 지 counted_window_s() 안의 같은 ID는 이미 셈, 그보다 늦으면 새로 센다. 지난 항목은 지운다."""
    clock = Clock()
    service = TtsService(monotonic=clock)
    window = counted_window_s()
    service._after_get("sp-a", timed_out=True)
    clock.now += window - 0.1
    service._after_get("sp-a", timed_out=True)  # 같은 호출을 다시 받으려던 GET
    assert service.summary()["rest"]["timeouts_in_row"] == 1
    service._after_get("sp-b", timed_out=True)
    clock.now += 0.2  # sp-a는 센 지 window를 넘었고 sp-b는 아직 안이다
    service._after_get("sp-a", timed_out=True)  # 새 호출
    service._after_get("sp-b", timed_out=True)  # 아직 같은 호출
    assert service.stats["rests"] == 1 and service.resting()
    assert list(service._timed_out) == ["sp-b", "sp-a"]
    clock.now += window + 0.1
    service._after_get("sp-c", timed_out=True)
    assert list(service._timed_out) == ["sp-c"]  # 지난 항목을 지워서 한도에 닿지 않는다


def test_concurrent_gets_of_a_new_call_after_the_window_count_once(slow, monkeypatch):
    """수명이 지난 ID의 새 호출을 두 곳에서 동시에 받다 시간 초과 나도 한 번만 센다."""
    text = "두 곳에서 다시 받는 문장이에요."
    tracked_engine(monkeypatch, default=0.3, fail=[text])
    clock = Clock()
    service = TtsService(monotonic=clock)

    async def scenario():
        first = await service.speech_for(text)
        assert await service.audio_wait(first) is None
        await settle(service)
        clock.now += counted_window_s() + 0.1
        again = await service.speech_for(text)
        results = await asyncio.gather(*(service.audio_wait(again) for _ in range(3)))
        return results

    assert asyncio.run(scenario()) == [None] * 3
    assert service.summary()["rest"]["timeouts_in_row"] == 2 and service.stats["timeout"] == 4


def test_counted_ids_are_bounded(slow):
    service = TtsService(monotonic=Clock())
    for n in range(TIMED_OUT_MAX + 10):
        service._after_get("sp-%d" % n, timed_out=True)
    assert len(service._timed_out) == TIMED_OUT_MAX
    service._after_get("sp-ok", timed_out=False)
    assert len(service._timed_out) == 0


# --- 3. 지표 waited -------------------------------------------------------------------------------------


def test_waited_counts_gets_that_waited_and_got_the_sound(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "50")
    service = TtsService(monotonic=Clock())

    async def scenario():
        speech_id = await service.speech_for("기다려 받는 문장이에요. 둘째 문장이에요.")
        first, second = await asyncio.gather(service.audio_wait(speech_id), service.audio_wait(speech_id))
        cached = await service.audio_wait(speech_id)  # 캐시에서 바로: 세지 않는다
        unknown = await service.audio_wait("sp-unknown")
        return first, second, cached, unknown

    first, second, cached, unknown = asyncio.run(scenario())
    assert first and second and cached and unknown is None
    assert service.stats["waited"] == 2 and service.stats["timeout"] == 0


def test_waited_does_not_count_timeouts_or_failures(fake, monkeypatch):
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    service = TtsService(monotonic=Clock())

    async def scenario():
        await time_out_once(service, "넘는 문장이에요.")
        monkeypatch.setenv("TTS_FAKE_RESULT", "failed")
        monkeypatch.setenv("TTS_FAKE_DELAY_MS", "10")
        failed_id = await service.speech_for("실패 문장이에요.")
        assert await service.audio_wait(failed_id) is None

    asyncio.run(scenario())
    assert service.stats["waited"] == 0 and service.stats["timeout"] == 1 and service.stats["failed_fast"] == 1


def test_metrics_summary_has_waited_and_probation(fake):
    with TestClient(main.app) as http:
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert tts["waited"] == 0 and tts["rest"]["probation"] is False


def test_http_get_that_waits_counts_waited(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "50")
    with TestClient(main.app) as http:
        speech_id = http.portal.call(main.tts_service.speech_for, "화면이 받는 문장이에요.")
        response = http.get("/v1/speech/%s" % speech_id)
        again = http.get("/v1/speech/%s" % speech_id)
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert response.status_code == 200 and again.status_code == 200
    assert tts["waited"] == 1  # 둘째는 캐시에서 바로


# --- 4. 응답 호출이 도는 동안 데우기를 시작하지 않는다 ------------------------------------------------------


def test_warm_waits_for_a_running_reply_call(fake, monkeypatch):
    reply = "먼저 도는 응답 문장이에요."
    seen = tracked_engine(monkeypatch, delays={reply: 0.2}, default=0.02)
    service = TtsService()

    async def scenario():
        await service.speech_for(reply)
        await asyncio.sleep(0.01)
        service.warm_soon(WARM[:2])
        await asyncio.sleep(0.05)
        during = list(seen["called"])
        await settle(service)
        return during

    during = asyncio.run(scenario())
    assert during == [reply]  # 응답 호출이 도는 동안 데우기는 시작하지 않았다
    assert seen["called"] == [reply] + WARM[:2] and seen["finished"].index(reply) < seen["called"].index(WARM[0])
    assert seen["max_running"] == 1 and service.stats["warmed"] == 2


def test_a_reply_during_warming_is_not_held_and_the_next_warm_waits(fake, monkeypatch):
    reply = "데우는 중에 온 응답이에요."
    seen = tracked_engine(monkeypatch, delays={WARM[0]: 0.1, reply: 0.3}, default=0.02)
    service = TtsService()

    async def scenario():
        service.warm_soon(WARM[:2])
        await asyncio.sleep(0.02)
        await service.speech_for(reply)
        await asyncio.sleep(0.01)
        started_reply = reply in seen["called"]
        await settle(service)
        return started_reply

    assert asyncio.run(scenario()) is True  # 응답은 데우기를 기다리지 않는다
    assert seen["called"] == [WARM[0], reply, WARM[1]]
    assert seen["finished"].index(reply) < seen["called"].index(WARM[1])  # 다음 데우기는 응답이 끝난 뒤


def test_warm_resumes_after_a_failed_reply_call(fake, monkeypatch):
    reply = "실패하는 응답이에요."
    seen = tracked_engine(monkeypatch, delays={reply: 0.1}, default=0.02, fail=(reply,))
    service = TtsService()

    async def scenario():
        await service.speech_for(reply)
        service.warm_soon(WARM[:1])
        await settle(service)

    asyncio.run(scenario())
    assert seen["called"] == [reply, WARM[0]] and service.stats["warmed"] == 1


def test_reset_while_warm_waits_for_a_reply_stops_the_queue(fake, monkeypatch):
    reply = "오래 도는 응답이에요."
    seen = tracked_engine(monkeypatch, delays={reply: 0.2}, default=0.02)
    service = TtsService()

    async def scenario():
        await service.speech_for(reply)
        service.warm_soon(WARM)
        await asyncio.sleep(0.05)
        service.reset()
        await asyncio.sleep(0.3)

    asyncio.run(scenario())
    assert seen["called"] == [reply] and service.stats["warmed"] == 0


def test_rest_starting_while_warm_waits_drops_the_queue(fake, monkeypatch):
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    seen = tracked_engine(monkeypatch, default=0.6)
    service = TtsService(monotonic=Clock())

    async def scenario():
        ids = [await service.speech_for("쉬게 하는 응답 %d번이에요." % n) for n in range(3)]
        service.warm_soon(WARM)  # 응답 셋이 도는 동안 기다린다
        for speech_id in ids:
            assert await service.audio_wait(speech_id) is None
        assert service.resting()
        await settle(service)

    asyncio.run(scenario())
    assert not any(text in WARM for text in seen["called"]) and service.summary()["warm_queue"] == 0
