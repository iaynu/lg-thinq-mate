"""OpenAI TTS 엔진: 요청 본문, 키 노출, 제한 시간·실패 대체, 캐시, 발음 표기, 설정, 고정 대사 미리 만들기.

실제 OpenAI는 부르지 않는다. 호출 자리(engine._post_http)를 모의 객체로 바꾼다.
"""

import asyncio
import json
import logging
import time

import pytest

from scripts import pregen_tts
from tts import config, engine, speak
from tts.service import TtsService

FAKE_KEY = "sk-test-KEY-VALUE-0123456789"
DEFAULT_INSTRUCTIONS = "차분하고 또렷한 한국어 차량 내비게이션 안내 톤으로, 천천히 또박또박 읽어 주세요. 장소 이름은 한국어 발음으로 읽으세요."
MP3 = b"ID3" + b"\x00" * 200


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_OPENAI_VOICE", "TTS_OPENAI_INSTRUCTIONS", "OPENAI_API_KEY",
                 "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_CACHE_MB"):
        monkeypatch.delenv(name, raising=False)
    yield


class Recorder:
    """_post_http 대신 쓰는 모의 호출. 본문·키를 기록하고, 정해진 응답이나 오류를 돌려준다."""

    def __init__(self, reply=MP3, error=None, delay=0.0):
        self.calls = []
        self.reply, self.error, self.delay = reply, error, delay

    def __call__(self, body, key, deadline):
        self.calls.append((body, key))
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.reply


@pytest.fixture
def openai_on(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


def run_speech(service, text):
    """턴처럼 speech_id를 받고 GET처럼 소리를 기다린다(같은 이벤트 루프). 소리를 못 받으면 None."""
    async def turn_then_get():
        speech_id = await service.speech_for(text)
        return speech_id if speech_id and await service.audio_wait(speech_id) is not None else None

    return asyncio.run(turn_then_get())


# --- 요청 본문과 키 -------------------------------------------------------------------------------


def test_body_has_model_voice_instructions_and_spoken_input(openai_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    original = "GS25 편의점에서 14:30에 만나요"
    speech_id = run_speech(service, original)
    assert speech_id is not None
    body = json.loads(rec.calls[0][0].decode("utf-8"))
    assert body == {
        "model": "gpt-4o-mini-tts",
        "voice": "cedar",
        "response_format": "mp3",
        "instructions": DEFAULT_INSTRUCTIONS,
        "input": "지에스 이십오 편의점에서 오후 두 시 삼십 분에 만나요",
    }


def test_key_goes_only_in_the_header_not_in_the_body(openai_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    run_speech(TtsService(), "안녕하세요")
    body, key = rec.calls[0]
    assert key == FAKE_KEY
    assert FAKE_KEY.encode() not in body


def test_original_text_is_kept_for_the_cache_key(openai_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    original = "GS25에서 14:30에 만나요"
    speech_id = run_speech(service, original)
    assert speech_id == service.speech_id("openai", original)
    assert speech_id in service.cache


def test_empty_instructions_are_not_sent(openai_on, monkeypatch):
    monkeypatch.setenv("TTS_OPENAI_INSTRUCTIONS", "")
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    run_speech(TtsService(), "안녕하세요")
    assert "instructions" not in json.loads(rec.calls[0][0])


def test_voice_and_instructions_come_from_env(openai_on, monkeypatch):
    monkeypatch.setenv("TTS_OPENAI_VOICE", "marin")
    monkeypatch.setenv("TTS_OPENAI_INSTRUCTIONS", "천천히 읽어 주세요.")
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    run_speech(TtsService(), "안녕하세요")
    body = json.loads(rec.calls[0][0])
    assert body["voice"] == "marin" and body["instructions"] == "천천히 읽어 주세요."


def test_unknown_voice_falls_back_to_default(monkeypatch, caplog):
    monkeypatch.setenv("TTS_OPENAI_VOICE", "zzz")
    with caplog.at_level(logging.WARNING, logger="travel_mate.tts"):
        assert config.openai_voice() == "cedar"
    assert "TTS_OPENAI_VOICE" in caplog.text


def test_too_long_instructions_fall_back_to_default(monkeypatch):
    monkeypatch.setenv("TTS_OPENAI_INSTRUCTIONS", "가" * (config.OPENAI_INSTRUCTIONS_MAX + 1))
    assert config.openai_instructions() == DEFAULT_INSTRUCTIONS


def test_openai_is_selectable_and_not_planned(monkeypatch, caplog):
    monkeypatch.setenv("TTS_ENGINE", "openai")
    with caplog.at_level(logging.WARNING, logger="travel_mate.tts"):
        assert config.engine() == "openai"
    assert "구현 전" not in caplog.text


def test_engine_timeout_default_is_per_engine(monkeypatch):
    assert config.engine_timeout_s(engine_name="fake") == 0.6
    assert config.engine_timeout_s(engine_name="openai") == 1.5
    monkeypatch.setenv("TTS_ENGINE", "openai")
    assert config.engine_timeout_s() == 1.5  # 지금 고른 엔진의 기본값
    monkeypatch.setenv("TTS_ENGINE_TIMEOUT_S", "0.4")
    assert config.engine_timeout_s() == 0.4  # 환경 변수가 있으면 그 값이 먼저다


def test_model_name_comes_from_the_defaults_file():
    data = json.loads(config.DEFAULTS_PATH.read_text(encoding="utf-8"))
    assert config.openai_model() == data["openai_model"] == "gpt-4o-mini-tts"
    assert not hasattr(engine, "OPENAI_MODEL")  # 코드 상수는 없다


def test_engine_timeout_from_env_with_range(monkeypatch):
    assert config.engine_timeout_s() == 0.6
    monkeypatch.setenv("TTS_ENGINE_TIMEOUT_S", "0.3")
    assert config.engine_timeout_s() == 0.3
    monkeypatch.setenv("TTS_ENGINE_TIMEOUT_S", "5")  # 범위(0.1~1.5초) 밖: 기본값
    assert config.engine_timeout_s() == 0.6


# --- 실패와 대체 ----------------------------------------------------------------------------------


def test_no_key_makes_no_call_and_gives_no_speech_id(openai_on, monkeypatch, caplog):
    monkeypatch.delenv("OPENAI_API_KEY")
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    with caplog.at_level(logging.INFO, logger="travel_mate.tts"):
        assert run_speech(service, "안녕하세요") is None
    assert rec.calls == []
    assert service.stats["failed"] == 1
    assert "TTS failed: no_key" in caplog.text


def test_http_error_falls_back_and_never_logs_the_key(openai_on, monkeypatch, caplog):
    rec = Recorder(error=engine.TtsEngineError("http_401"))
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    with caplog.at_level(logging.DEBUG):
        assert run_speech(service, "비밀 문장입니다") is None
    assert service.stats["failed"] == 1
    assert "TTS failed: http_401" in caplog.text
    assert FAKE_KEY not in caplog.text and "비밀 문장" not in caplog.text


def test_slow_call_times_out_and_falls_back(openai_on, monkeypatch, caplog):
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")  # GET이 0.1초만 기다린다(턴은 기다리지 않는다)
    rec = Recorder(delay=0.5)
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    with caplog.at_level(logging.INFO, logger="travel_mate.tts"):
        assert run_speech(service, "느린 문장") is None
    assert service.stats["timeout"] == 1
    assert "TTS timeout" in caplog.text


def test_non_audio_reply_is_refused(openai_on, monkeypatch):
    rec = Recorder(reply=b"<html>error</html>")
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    assert run_speech(service, "안녕하세요") is None
    assert service.stats["failed"] == 1


def test_empty_reply_is_refused(openai_on, monkeypatch):
    monkeypatch.setattr(engine, "_post_http", Recorder(reply=b""))
    assert run_speech(TtsService(), "안녕하세요") is None


def test_same_sentence_is_called_once_then_cached(openai_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    first = run_speech(service, "안녕하세요")
    second = run_speech(service, "안녕하세요")
    assert first == second and len(rec.calls) == 1
    assert service.stats["made"] == 1 and service.stats["hit"] == 1


def test_cached_sound_is_served_without_the_key(openai_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()
    run_speech(service, "안녕하세요")
    monkeypatch.delenv("OPENAI_API_KEY")
    assert run_speech(service, "안녕하세요") is not None
    assert len(rec.calls) == 1


def test_check_audio_accepts_mp3_shapes_only():
    assert engine.check_audio(MP3) == MP3
    assert engine.check_audio(b"\xff\xfb\x90\xc4" + b"\x00" * 10)
    with pytest.raises(engine.TtsEngineError, match="bad_response"):
        engine.check_audio(b"{}")


# --- 발음 표기 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("source, spoken", [
    ("GS25", "지에스 이십오"),
    ("GS 매장", "지에스 매장"),
    ("CU 앞에서", "씨유 앞에서"),
    ("CUBE 카페", "CUBE 카페"),
    ("14:30", "오후 두 시 삼십 분"),
    ("09:00", "오전 아홉 시"),
    ("00:05", "밤 열두 시 오 분"),
    ("00:00", "자정"),
    ("12:00", "정오"),
    ("12:30", "낮 열두 시 삼십 분"),
    ("도착은 오후 3시 30분까지", "도착은 오후 세 시 삼십 분까지"),
    ("오전 11시요", "오전 열한 시요"),
    ("3시간 걸려요", "3시간 걸려요"),
    ("23:45", "오후 열한 시 사십오 분"),
    ("7-Eleven", "세븐일레븐"),
    ("안녕하세요", "안녕하세요"),
])
def test_speak_rules(source, spoken):
    assert speak.to_speech_text(source) == spoken


def test_build_body_puts_spoken_text_in_input_only():
    body = json.loads(engine.build_body("지에스 이십오", "cedar", "말투"))
    assert body["input"] == "지에스 이십오" and body["instructions"] == "말투"


# --- 고정 대사 미리 만들기 ------------------------------------------------------------------------


def test_fixed_sentences_have_no_placeholders_and_no_duplicates():
    items = pregen_tts.fixed_sentences()
    texts = [text for _, text in items]
    assert items and all("{" not in text for text in texts)
    assert len(set(texts)) == len(texts)
    assert "여행은 그대로 둘게요." in texts


def test_dry_run_calls_nothing(monkeypatch, capsys, tmp_path):
    async def boom(self, text):
        raise AssertionError("호출하면 안 된다")

    monkeypatch.setattr(engine.OpenAiTtsEngine, "synthesize", boom)
    assert pregen_tts.main(["--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "--run을 주면" in out and FAKE_KEY not in out
    assert list(tmp_path.iterdir()) == []


def test_run_without_key_stops_before_calling(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert pregen_tts.main(["--run", "--out", str(tmp_path)]) == 2
    assert "OPENAI_API_KEY가 없다" in capsys.readouterr().err


class FakeOpenAi:
    def __init__(self, fail_on=None):
        self.fail_on, self.seen = fail_on, []

    async def synthesize(self, text):
        self.seen.append(text)
        if text == self.fail_on:
            raise engine.TtsEngineError("http_429")
        return MP3


def test_pregenerate_writes_files_and_an_index_without_text(tmp_path):
    items = [("ack.trip_kept", "여행은 그대로 둘게요."), ("ask.more", "나머지 후보도 들려 드릴까요?")]
    fake = FakeOpenAi()
    result = asyncio.run(pregen_tts.pregenerate(items, fake, tmp_path))
    assert result["made"] == 2 and result["failed"] == 0
    index_text = (tmp_path / "index.json").read_text(encoding="utf-8")
    assert "여행은 그대로" not in index_text and "들려 드릴까요" not in index_text
    index = json.loads(index_text)["files"]
    assert [entry["template_id"] for entry in index] == ["ack.trip_kept", "ask.more"]
    for entry in index:
        assert (tmp_path / entry["file"]).read_bytes() == MP3


def test_pregenerate_skips_existing_and_reports_failures(tmp_path):
    items = [("a", "하나"), ("b", "둘")]
    asyncio.run(pregen_tts.pregenerate(items, FakeOpenAi(), tmp_path))
    again = asyncio.run(pregen_tts.pregenerate(items, FakeOpenAi(), tmp_path))
    assert again["skipped"] == 2 and again["made"] == 0
    failing = asyncio.run(pregen_tts.pregenerate([("c", "셋")], FakeOpenAi(fail_on="셋"), tmp_path))
    assert failing["failed"] == 1 and failing["reasons"] == {"http_429": 1}
