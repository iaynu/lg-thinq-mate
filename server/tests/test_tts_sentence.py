"""서버 TTS 문장 단위 캐시(시연 음성 1단계): 응답을 문장으로 자르기(tts.sentences), 문장 소리 이어 붙이기(tts.mp3),
모든 문장이 캐시에 있으면 기다리지 않기, 일부만 있으면 없는 문장만 만들기. 실제 엔진은 부르지 않는다(가짜 엔진)."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from tts import config, engine, mp3, pregen
from tts.sentences import split_sentences
from tts.service import TtsService

# 실제 OpenAI 조각과 같은 형식: MPEG-2 Layer III, 24kHz, 모노, 128kbps → 프레임 384바이트.
HEADER = b"\xff\xf3\xc4\xc0"
FRAME = 384


def audio_frame(fill: int) -> bytes:
    return HEADER + bytes([fill]) * (FRAME - 4)


def info_frame() -> bytes:
    """LAME 정보 프레임: 머리 4바이트 + 모노 MPEG-2 사이드 정보 9바이트 뒤에 "Info"."""
    body = b"\x00" * 9 + b"Info" + b"\x00\x00\x00\x0f" + b"\x00" * (FRAME - 4 - 9 - 8)
    return HEADER + body


def clip(*fills: int, info: bool = True) -> bytes:
    """OpenAI 조각처럼: 정보 프레임 하나 + 소리 프레임들."""
    return (info_frame() if info else b"") + b"".join(audio_frame(fill) for fill in fills)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS", "TTS_DAILY_CALLS",
                 "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS"):
        monkeypatch.delenv(name, raising=False)
    main.state.clear()
    main.tts_service.reset()
    yield
    main.tts_service.reset()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")


def engine_calls(monkeypatch, audio_for=None):
    """가짜 엔진의 호출을 센다. audio_for(text)를 주면 그 소리를 돌려준다."""
    calls = []
    real = engine.FakeEngine.synthesize

    async def counted(self, text):
        calls.append(text)
        if audio_for is not None:
            return audio_for(text)
        return await real(self, text)

    monkeypatch.setattr(engine.FakeEngine, "synthesize", counted)
    return calls


def run(coro):
    return asyncio.run(coro)


def say(service, text, report=None):
    """턴처럼 speech_id를 받고(만들기만 시작) GET처럼 소리를 기다린다(같은 이벤트 루프). speech_id를 돌려준다."""
    async def turn_then_get():
        speech_id = await service.speech_for(text, report=report)
        if speech_id:
            await service.audio_wait(speech_id)
        return speech_id

    return run(turn_then_get())


# --- 1. 문장 자르기 ------------------------------------------------------------------------------


@pytest.mark.parametrize("text, pieces", [
    ("여행 모드를 시작할게요.", ["여행 모드를 시작할게요."]),
    ("여행 모드를 시작할게요. 누구와 함께 가세요?", ["여행 모드를 시작할게요.", "누구와 함께 가세요?"]),
    ("오후 6시까지로 할게요. 양평, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?",
     ["오후 6시까지로 할게요.", "양평, 목적지로 저장했어요.", "몇 시까지 도착하면 될까요?"]),
    ("정말요?! 좋아요.", ["정말요?!", "좋아요."]),
    ("  앞뒤 공백.   그리고\n줄바꿈!  ", ["앞뒤 공백.", "그리고\n줄바꿈!"]),
    ("6.5km 남았어요.", ["6.5km 남았어요."]),  # 공백 없는 부호에서는 자르지 않는다
    ("가상 소금빵 빵집, 그다음은 가상 전시관이에요", ["가상 소금빵 빵집, 그다음은 가상 전시관이에요"]),
    ("", []),
    ("   ", []),
])
def test_split_sentences(text, pieces):
    assert split_sentences(text) == pieces


def test_split_keeps_every_character():
    text = "{readback}로 할게요. {name}, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"
    assert "".join(split_sentences(text)).replace(" ", "") == text.replace(" ", "")


def test_pregen_units_use_the_same_split():
    assert pregen.units("ack.start_travel", "여행 모드를 시작할게요. 누구와 함께 가세요?") == [
        ("ack.start_travel#1", "여행 모드를 시작할게요."), ("ack.start_travel#2", "누구와 함께 가세요?")]
    assert pregen.units("ack.end_trip", "여행을 마칠게요.") == [("ack.end_trip", "여행을 마칠게요.")]
    texts = [text for _, text in pregen.fixed_sentences()]
    assert len(texts) == len(set(texts))  # 같은 문장은 한 번만
    assert all(split_sentences(text) == [text] for text in texts)  # 목록의 글은 모두 문장 하나


def test_fixed_sentences_keep_placeholder_free_pieces_of_placeholder_templates():
    # 자리표시가 든 템플릿도 먼저 자른 뒤 자리표시 없는 조각은 고정 문장이다(예전에는 템플릿째 건너뛰어 빠졌다)
    texts = [text for _, text in pregen.fixed_sentences()]
    for sentence in ("몇 시까지 도착하면 될까요?",                       # dest.set.ask_arrive의 뒤 문장
                     "장소 이름으로 말씀해 주세요.",                      # dest.which의 뒤 문장
                     "다만 조건에 맞지 않는 점이 있어요.",                 # rec.violated의 뒤 문장
                     "다만 확인이 필요한 조건이 있어요.",                  # rec.unknown의 뒤 문장
                     "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요.",   # *.time.past의 앞 문장
                     "어디로 가세요?"):                                   # 준비 질문(POST /ask, 템플릿 표에 없다)
        assert sentence in texts, sentence
    assert all("{" not in text and "}" not in text for text in texts)
    # 97 + 이름 선택 되묻기 2개(문장 4개) + 확정 시연 대본 06·07 조각 2개("이 코스로 출발할까요?", "코스를 확정했어요.")
    # + 명세 서버 2차 11개(카페·직행·회고·날씨 재확인 문장의 자리표시 없는 조각, app/rest.py)
    # - 대기 주입 안내의 "그래도 들를까요?"(PR #116 후속 A: 주입은 질문을 걸지 않으므로 문장도 묻지 않는다)
    # + 방문지 빼기 3개("코스에서 뺄 곳을 찾지 못했어요.", "코스에 있는 장소 이름으로 다시 말씀해 주세요.",
    #   "남은 방문지가 한 곳이라 뺄 수 없어요.", app/revise.py remove_stop 2026-12-21)
    # + 상태 묻기 코스 답 2개("아직 확정한 코스가 없어요.", "남은 방문지는 없어요.", app/status.py)
    # + 휴게소 없음 안내 2개("현재 경로에서 확인된 휴게소가 없어요.", "안전한 곳에서 쉬어 가세요.")
    # + 말 이해 ④ likely 확인 질문 4개(app/likely.py; "알겠어요. 다시 말씀해 주세요."는 이미 있는 두 조각)
    # + 초안 없이 장소를 말한 빼기·추가 안내 2개("먼저 코스를 확인해 주세요.", "그다음에 빼거나 더할 수 있어요.", 2026-12-22)
    assert len(texts) == len(set(texts)) == 126


# --- 2. MP3 이어 붙이기 ---------------------------------------------------------------------------


def test_frames_of_a_real_shaped_clip_are_384_bytes():
    data = clip(1, 2, 3)
    found, fmt = mp3.frames(data)
    assert [length for _, length in found] == [FRAME] * 4
    assert fmt == (2, 24000, 3)  # MPEG-2, 24kHz, 모노
    assert mp3.is_info_frame(data, found[0]) and not mp3.is_info_frame(data, found[1])


def test_fake_engine_frames_are_read_too():
    found, fmt = mp3.frames(engine.silent_mp3(3))
    assert [length for _, length in found] == [417] * 10 and fmt == (3, 44100, 3)


def test_join_one_part_is_unchanged():
    data = clip(1, 2)
    assert mp3.join([data]) == data


def test_join_drops_every_info_frame_and_keeps_frame_boundaries():
    joined = mp3.join([clip(1, 2), clip(3), clip(4, 5, 6)])
    assert len(joined) == FRAME * 6 and len(joined) % FRAME == 0
    found, _ = mp3.frames(joined)
    assert [start for start, _ in found] == [FRAME * n for n in range(6)]  # 모든 경계가 384바이트 배수
    assert not any(mp3.is_info_frame(joined, frame) for frame in found)
    assert [joined[start + 4] for start, _ in found] == [1, 2, 3, 4, 5, 6]  # 순서 그대로


def test_join_without_info_frames_is_plain_concatenation():
    a, b = clip(1, info=False), clip(2, 3, info=False)
    assert mp3.join([a, b]) == a + b


def test_join_skips_id3_tags():
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x05" + b"x" * 5
    joined = mp3.join([tag + clip(1), clip(2) + b"TAG" + b"\x00" * 125])
    assert joined == audio_frame(1) + audio_frame(2)


@pytest.mark.parametrize("parts, reason", [
    ([clip(1), engine.silent_mp3(1)], "format_differs"),  # 24kHz와 44.1kHz는 잇지 않는다
    ([clip(1), clip(2)[:-10]], "truncated"),
    ([clip(1), b"<html>not audio</html>"], "no_sync"),
    ([clip(1), info_frame()], None),  # 정보 프레임만 있는 조각은 빈 조각(나머지만 잇는다)
])
def test_join_refuses_what_it_cannot_splice(parts, reason):
    if reason is None:
        assert mp3.join(parts) == audio_frame(1)
        return
    with pytest.raises(mp3.Mp3Error) as error:
        mp3.join(parts)
    assert str(error.value) == reason


# --- 3. 서비스: 문장 단위 캐시 ----------------------------------------------------------------------

TEXT = "오후 6시까지로 할게요. 가장 잘 맞는 곳은 가상 빵집이에요. 이대로 확정할까요?"


def pin_all(service, text, audio_for):
    name = config.engine()
    for sentence in split_sentences(text):
        assert service.pin(name, sentence, audio_for(sentence))


def test_all_sentences_cached_gives_an_id_without_waiting_or_calling(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "3000")  # 엔진을 부르면 제한 시간에 걸린다
    calls = engine_calls(monkeypatch)
    service = TtsService()
    sounds = {sentence: clip(n) for n, sentence in enumerate(split_sentences(TEXT), 1)}
    pin_all(service, TEXT, sounds.get)
    report = {}
    started = time.perf_counter()
    speech_id = run(service.speech_for(TEXT, report=report))  # 모두 캐시에 있다: 만들 것이 없다
    assert time.perf_counter() - started < 1.0  # 엔진(3초)을 부르지 않았다
    assert speech_id and calls == []
    assert report == {"sentences": 3, "hit": 3, "miss": 0}
    assert service.audio(speech_id) == audio_frame(1) + audio_frame(2) + audio_frame(3)
    assert service.cached(TEXT) == speech_id  # 동기 경로도 같은 ID
    assert service.stats["hit"] == 2 and service.stats["spliced"] == 1


def test_only_missing_sentences_are_made(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    calls = engine_calls(monkeypatch, audio_for=lambda text: clip(9))
    service = TtsService()
    service.pin("fake", first, clip(1))
    service.pin("fake", third, clip(3))
    report = {}
    speech_id = say(service, TEXT, report=report)
    assert calls == [second]  # 없는 문장만 불렀다
    assert report == {"sentences": 3, "hit": 2, "miss": 1}
    assert service.audio(speech_id) == audio_frame(1) + audio_frame(9) + audio_frame(3)
    assert service.stats["made"] == 1 and service.stats["sentence_hit"] == 2 and service.stats["sentence_miss"] == 1
    # 다른 응답이 같은 문장을 쓰면 캐시에서 찾는다(응답 전체가 달라도)
    other = second + " 다음은 어디로 갈까요?"
    say(service, other)
    assert calls == [second, "다음은 어디로 갈까요?"]


def test_missing_sentences_are_made_in_parallel(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "1000")
    service = TtsService()
    started = time.perf_counter()
    assert say(service, TEXT)  # 셋 다 없어도 한 문장 시간(1초)이면 끝난다(동시에 만든다). 둘씩이면 2초, 하나씩이면 3초
    assert time.perf_counter() - started < 1.8
    assert service.stats["made"] == 3


def test_same_sentence_twice_in_one_reply_is_made_once(fake, monkeypatch):
    calls = engine_calls(monkeypatch)
    service = TtsService()
    speech_id = say(service, "알겠어요. 알겠어요.")
    assert calls == ["알겠어요."] and service.stats["joined"] == 0
    assert service.audio(speech_id) == engine.silent_mp3(5) * 2


def test_single_sentence_reply_uses_the_sentence_id(fake):
    service = TtsService()
    speech_id = say(service, "여행을 마칠게요.")
    assert speech_id == service.speech_id("fake", "여행을 마칠게요.")
    assert service.audio(speech_id) == engine.silent_mp3(len("여행을 마칠게요."))
    assert service.stats["spliced"] == 0


def test_daily_limit_on_a_missing_sentence_gives_no_id(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    monkeypatch.setenv("TTS_DAILY_CALLS", "1")
    service = TtsService()
    service.pin("fake", first, engine.silent_mp3(1))
    assert say(service, TEXT) is None  # 둘째는 만들기 시작했지만 셋째가 한도에 닿았다
    assert service.stats["limit"] == 1


def test_a_failed_sentence_gives_404(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_RESULT", "failed")
    service = TtsService()
    speech_id = say(service, TEXT)  # 턴은 실패를 모른다(만들기만 시작했다)
    assert speech_id and service.audio(speech_id) is None
    assert service.stats["failed"] == 3


def test_get_is_404_when_a_sentence_was_dropped_from_the_cache(fake, monkeypatch):
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")  # 104857바이트
    service = TtsService()
    speech_id = say(service, TEXT)
    assert service.audio(speech_id) is not None
    say(service, "가" * 120 + ".")  # (4+242)×417바이트: 앞 문장들을 밀어낸다
    assert service.audio(speech_id) is None


def test_splice_of_different_formats_is_404_not_a_broken_sound(fake, monkeypatch):
    first, second, third = split_sentences(TEXT)
    service = TtsService()
    service.pin("fake", first, clip(1))
    service.pin("fake", second, clip(2))
    service.pin("fake", third, engine.silent_mp3(1))  # 44.1kHz 조각이 섞였다
    speech_id = run(service.speech_for(TEXT))  # 모두 고정 소리다
    assert speech_id and service.audio(speech_id) is None
    assert service.stats["failed"] == 1


def test_reset_forgets_the_recipes(fake):
    service = TtsService()
    speech_id = say(service, TEXT)
    service.reset()
    assert service.audio(speech_id) is None


def test_recipes_are_bounded(fake, monkeypatch):
    from tts import service as service_module

    monkeypatch.setattr(service_module, "RECIPES_MAX", 2)
    service = TtsService()
    ids = [say(service, "문장 %d이에요. 끝이에요." % n) for n in range(3)]
    assert service.audio(ids[0]) is None and service.audio(ids[2]) is not None


def test_warm_soon_makes_each_sentence_once(fake, monkeypatch):
    calls = engine_calls(monkeypatch)
    service = TtsService()

    async def warm():
        started = service.warm_soon(["여행을 마칠게요. 알겠어요.", "알겠어요. 좋아요."])
        await asyncio.sleep(0.05)
        return started

    assert run(warm()) == 3
    assert sorted(calls) == sorted(["여행을 마칠게요.", "알겠어요.", "좋아요."])


def test_get_route_serves_the_spliced_sound(fake):
    with TestClient(main.app) as http:
        speech_id = say(main.tts_service, TEXT)
        response = http.get("/v1/speech/" + speech_id)
    assert response.status_code == 200 and response.headers["content-type"] == "audio/mpeg"
    expected = b"".join(engine.silent_mp3(len(sentence)) for sentence in split_sentences(TEXT))
    assert response.content == expected


def test_pregen_over_the_cache_limit_warns_with_the_setting(fake, monkeypatch, tmp_path, caplog):
    import json
    import logging

    texts = [text for _, text in pregen.fixed_sentences()][:3]
    for text in texts:
        (tmp_path / pregen.file_name(text)).write_bytes(engine.silent_mp3(60))  # (4+120)×417=51708바이트
    (tmp_path / "index.json").write_text(json.dumps({"conditions": {"engine": "fake"}, "files": []}), encoding="utf-8")
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")
    with caplog.at_level(logging.WARNING, logger="travel_mate.tts"):
        assert pregen.load(TtsService(), tmp_path)["loaded"] == 2
    assert "TTS_CACHE_MB=128" in caplog.text and "1개는" in caplog.text
