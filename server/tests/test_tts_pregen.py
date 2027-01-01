"""서버 TTS 후속(PR #86, Fable 검토): 시작 때 미리 만든 소리 올리기(조건·이름·크기 검사, 고정 소리는 LRU 밖),
제한 시간을 넘긴 호출을 끝까지 받아 캐시에 넣기, 같은 문장의 진행 중 호출 합치기(하루 한도는 한 번만 셈),
모드 버튼이 안내 소리를 기다리지 않기, metrics.tts, 패키징 파일 목록, 발음 표기와 되읽기 시각 낱말 맞춤,
시연 대본 글 목록 파일. 실제 OpenAI는 부르지 않는다(모의 호출)."""

import asyncio
import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, times
from scripts import pregen_tts, tts_smoke
from test_mvp_demo import Demo
from tts import config, engine, pregen, speak
from tts.sentences import split_sentences
from tts.service import TtsService

SERVER = Path(__file__).resolve().parents[1]
DEMO_TEXTS = SERVER / "tts" / "pregen_texts_demo.txt"
# 모의 OpenAI 소리: 실제와 같은 MPEG-2 Layer III 24kHz 모노 128kbps 프레임(384바이트) 셋. 문장 소리를 이어 붙이려면
# 프레임으로 읽혀야 한다(tts/mp3.py).
MP3 = (b"\xff\xf3\xc4\xc0" + b"\x00" * 380) * 3
FAKE_KEY = "sk-pregen-KEY-VALUE-0123456789"
SECRET = "비밀응답문장입니다"
ENV_NAMES = ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS", "TTS_DAILY_CALLS",
             "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_OPENAI_VOICE", "TTS_OPENAI_INSTRUCTIONS",
             "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    main.state.clear()
    main.tts_service.reset()
    yield
    main.tts_service.reset()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")


@pytest.fixture
def openai_on(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


class Recorder:
    """engine._post_http 대신 쓰는 모의 OpenAI. 호출마다 본문과 남은 마감(초)을 적는다."""

    def __init__(self, delay=0.0):
        self.calls, self.left = [], []
        self.delay = delay

    def __call__(self, body, key, deadline):
        self.calls.append(body)
        self.left.append(deadline - time.monotonic())
        if self.delay:
            time.sleep(self.delay)
        return MP3


def fixed_texts(count=None):
    texts = [text for _, text in pregen.fixed_sentences()]
    return texts if count is None else texts[:count]


def write_pregen(directory: Path, texts, conditions, audio=MP3, extra_index=None):
    directory.mkdir(parents=True, exist_ok=True)
    for text in texts:
        (directory / pregen.file_name(text)).write_bytes(audio)
    index = {"files": [{"template_id": "t", "file": pregen.file_name(text), "chars": len(text)} for text in texts]
             + list(extra_index or [])}
    if conditions is not None:
        index["conditions"] = conditions
    (directory / "index.json").write_text(json.dumps(index), encoding="utf-8")


def count_fake_calls(monkeypatch):
    calls = []
    real = engine.FakeEngine.synthesize

    async def counted(self, text):
        calls.append(text)
        return await real(self, text)

    monkeypatch.setattr(engine.FakeEngine, "synthesize", counted)
    return calls


# --- 1. 시작 때 미리 만든 소리 올리기 ----------------------------------------------------------------


def test_startup_loads_pregen_files_without_calling_the_engine(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_ENGINE", "openai")  # 키 없음: 엔진을 부르면 no_key로 실패한다
    rec = Recorder()
    monkeypatch.setattr(engine, "_post_http", rec)
    texts = fixed_texts(3)
    write_pregen(tmp_path, texts, engine.conditions("openai"))
    monkeypatch.setenv("TTS_PREGEN_DIR", str(tmp_path))
    with TestClient(main.app) as http:
        service = main.tts_service
        assert service.pregen == {"loaded": 3, "missing": len(fixed_texts()) - 3, "skipped": 0}
        assert service.cache.pinned_count == 3
        for text in texts:
            speech_id = service.cached(text)
            assert speech_id and asyncio.run(service.speech_for(text)) == speech_id
            got = http.get("/v1/speech/" + speech_id)
            assert got.status_code == 200 and got.content == MP3
    assert rec.calls == [] and service.stats["made"] == 0 and service.stats["failed"] == 0


def test_without_pregen_dir_nothing_is_loaded(fake, caplog):
    with caplog.at_level(logging.INFO, logger="travel_mate.tts"):
        with TestClient(main.app):
            pass
    assert main.tts_service.cache.pinned_count == 0 and main.tts_service.pregen == {}
    assert "미리 만든 소리" not in caplog.text


def test_pinned_sounds_are_not_pushed_out_by_new_sentences(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")  # 104857바이트: 41자 문장 하나(86×417바이트)면 둘만 들어간다
    pinned = fixed_texts(1)[0]
    write_pregen(tmp_path, [pinned], {"engine": "fake"}, audio=engine.silent_mp3(60))
    service = TtsService()
    assert pregen.load(service, tmp_path)["loaded"] == 1

    async def churn():
        return [await service.speech_for("가" * 40 + str(n)) for n in range(10)]

    made = asyncio.run(churn())
    assert all(made) and service.stats["made"] == 10
    assert service.cache.size <= config.cache_bytes()
    assert service.cache.get(made[0]) is None  # 동적 문장은 밀려난다
    assert service.cache.get(service.speech_id("fake", pinned)) is not None  # 고정 소리는 남는다


@pytest.mark.parametrize("change", ["voice", "model", "instructions_sha256", "rules_sha256", "engine", "missing"])
def test_index_made_under_other_conditions_is_not_loaded(openai_on, tmp_path, caplog, change):
    conditions = engine.conditions("openai")
    if change == "missing":
        conditions = None  # 조건을 적지 않은 옛 index.json
    else:
        conditions[change] = "other"
    texts = fixed_texts(2)
    write_pregen(tmp_path, texts, conditions)
    service = TtsService()
    with caplog.at_level(logging.INFO, logger="travel_mate.tts"):
        result = pregen.load(service, tmp_path)
    assert result["loaded"] == 0 and service.cache.pinned_count == 0
    assert "달라 올리지 않는다" in caplog.text
    assert all(text not in caplog.text for text in texts)


def test_changed_voice_after_pregen_is_not_loaded_and_changes_the_id(openai_on, monkeypatch, tmp_path):
    texts = fixed_texts(2)
    write_pregen(tmp_path, texts, engine.conditions("openai"))
    service = TtsService()
    before = service.speech_id("openai", texts[0])
    monkeypatch.setenv("TTS_OPENAI_VOICE", "marin")
    assert service.speech_id("openai", texts[0]) != before  # speech_id에도 만든 조건이 들어간다
    assert pregen.load(service, tmp_path)["loaded"] == 0


def test_rules_or_reading_change_changes_the_conditions(openai_on, monkeypatch):
    before = engine.conditions("openai")
    speak.rules_digest.cache_clear()
    monkeypatch.setattr(speak, "READING_VERSION", speak.READING_VERSION + 1)
    try:
        assert engine.conditions("openai")["rules_sha256"] != before["rules_sha256"]
    finally:
        speak.rules_digest.cache_clear()


def test_only_names_the_server_computes_are_read(fake, monkeypatch, tmp_path):
    texts = fixed_texts(2)
    folder = tmp_path / "pregen"
    (tmp_path / "secret.mp3").write_bytes(MP3)  # 폴더 밖 파일
    write_pregen(folder, texts, {"engine": "fake"},
                 extra_index=[{"template_id": "x", "file": "../secret.mp3"}, {"template_id": "y", "file": "stray.mp3"}])
    (folder / "stray.mp3").write_bytes(MP3)  # 아는 글의 이름이 아닌 파일
    read = []
    real = Path.read_bytes

    def recorded(self):
        read.append(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", recorded)
    service = TtsService()
    assert pregen.load(service, folder)["loaded"] == 2
    allowed = {folder / pregen.file_name(text) for text in fixed_texts()}
    assert read and all(path in allowed for path in read)
    assert service.cache.pinned_count == 2


def test_bad_or_oversized_files_are_not_loaded(fake, monkeypatch, tmp_path):
    good, bad, big = fixed_texts(3)
    write_pregen(tmp_path, [good], {"engine": "fake"}, audio=MP3[:384])  # 상한(300바이트 아래로 줄인다)보다 작게
    (tmp_path / pregen.file_name(bad)).write_bytes(b"<html>not audio</html>")
    (tmp_path / pregen.file_name(big)).write_bytes(b"ID3" + b"\x00" * 500)
    monkeypatch.setattr(engine, "MAX_AUDIO_BYTES", 400)
    service = TtsService()
    result = pregen.load(service, tmp_path)
    assert result["loaded"] == 1 and result["missing"] == len(fixed_texts()) - 1
    assert service.cached(good) and service.cached(bad) is None and service.cached(big) is None


def test_pinned_total_stays_under_the_cache_limit(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_CACHE_MB", "0.1")
    texts = fixed_texts(4)
    write_pregen(tmp_path, texts, {"engine": "fake"}, audio=engine.silent_mp3(30))  # 하나 (4+60)×417=26688바이트
    service = TtsService()
    assert pregen.load(service, tmp_path)["loaded"] == 3  # 넷째는 합이 상한을 넘는다
    assert service.cache.pinned_size <= config.cache_bytes()


def test_texts_file_sentences_are_loaded_too(fake, monkeypatch, tmp_path):
    dynamic = "양평, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"
    listing = tmp_path / "texts.txt"
    listing.write_text("# 설명 줄\n\n" + dynamic + "\n", encoding="utf-8")
    pieces = [sentence for _, sentence in pregen.units("text.1", dynamic)]  # 파일은 문장 단위로 만든다
    assert len(pieces) == 2
    write_pregen(tmp_path / "pregen", pieces, {"engine": "fake"})
    monkeypatch.setenv("TTS_PREGEN_DIR", str(tmp_path / "pregen"))
    monkeypatch.setenv("TTS_PREGEN_TEXTS", str(listing))
    with TestClient(main.app):
        assert main.tts_service.cached(dynamic)
        assert main.tts_service.pregen["loaded"] == 2


def test_startup_log_has_counts_only(fake, monkeypatch, tmp_path, caplog):
    texts = fixed_texts(2)
    write_pregen(tmp_path, texts, {"engine": "fake"})
    monkeypatch.setenv("TTS_PREGEN_DIR", str(tmp_path))
    with caplog.at_level(logging.DEBUG):
        with TestClient(main.app):
            pass
    lines = [r.getMessage() for r in caplog.records if r.name == "travel_mate.tts"]
    assert lines == ["TTS 미리 만든 소리: 2개 올림, %d개 없음" % (len(fixed_texts()) - 2)]
    assert all(text not in caplog.text for text in texts)
    assert all(pregen.file_name(text) not in caplog.text for text in texts)


# --- 3. 시간을 넘긴 호출은 끝까지 받아 캐시에, 진행 중 호출 합치기 --------------------------------------


def test_timed_out_call_is_received_to_the_end_and_cached(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    service = TtsService()

    async def scenario():
        first = await service.speech_for(SECRET)
        assert first and await service.audio_wait(first) is None and service.stats["timeout"] == 1
        await asyncio.sleep(0.4)
        assert await service.audio_wait(first) is not None  # GET이 그만둔 호출도 끝까지 받아 캐시에 넣었다
        return await service.speech_for(SECRET)

    speech_id = asyncio.run(scenario())
    assert speech_id and service.stats["made"] == 1 and service.stats["hit"] == 1


def test_openai_call_keeps_its_own_4_second_deadline(openai_on, monkeypatch):
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.1")
    rec = Recorder(delay=0.3)
    monkeypatch.setattr(engine, "_post_http", rec)
    service = TtsService()

    async def scenario():
        first = await service.speech_for("느린 문장")
        assert first and await service.audio_wait(first) is None  # GET은 0.1초만 기다린다
        await asyncio.sleep(0.5)
        return await service.speech_for("느린 문장")

    assert asyncio.run(scenario()) is not None
    assert len(rec.calls) == 1
    assert 3.5 < rec.left[0] <= config.CALL_DEADLINE_S  # 스레드 마감은 4초
    assert service.stats["timeout"] == 1 and service.stats["made"] == 1


def test_cancelled_turn_does_not_cancel_the_call(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "200")
    service = TtsService()

    async def scenario():
        turn = asyncio.ensure_future(service.speech_for(SECRET))
        await asyncio.sleep(0.05)
        turn.cancel()  # 끼어들기 등으로 턴이 버려져도
        await asyncio.sleep(0.3)
        return service.cached(SECRET)

    assert asyncio.run(scenario()) is not None
    assert service.stats["made"] == 1


def test_same_sentence_in_flight_is_called_once(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "100")
    calls = count_fake_calls(monkeypatch)
    service = TtsService()

    async def scenario():  # 같은 문장과 다른 문장이 뒤섞여 동시에 온다
        return await asyncio.gather(*(service.speech_for(text) for text in ["가는 길", "오는 길", "가는 길",
                                                                            "오는 길", "가는 길"]))

    async def and_get():
        ids = await scenario()
        await asyncio.gather(*(service.audio_wait(speech_id) for speech_id in ids))  # GET이 기다린다
        return ids

    ids = asyncio.run(and_get())
    assert all(ids) and ids[0] == ids[2] == ids[4] and ids[1] == ids[3] and ids[0] != ids[1]
    assert sorted(calls) == ["가는 길", "오는 길"]
    assert service.stats["joined"] == 3 and service.stats["made"] == 2
    assert service.summary()["calls_today"] == 2  # 하루 한도는 호출을 시작할 때 한 번만 센다


def test_turn_after_a_timeout_joins_the_running_call(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "300")
    calls = count_fake_calls(monkeypatch)
    service = TtsService()

    async def scenario():
        first = await service.speech_for(SECRET)
        timed_out = await service.audio_wait(first, wait_s=0.1)
        second = await service.speech_for(SECRET)  # 아직 만드는 중: 새로 부르지 않고 그 호출에 합친다
        return timed_out, second, await service.audio_wait(second, wait_s=1.0)

    timed_out, second, audio = asyncio.run(scenario())
    assert timed_out is None and second is not None and audio is not None
    assert len(calls) == 1 and service.stats["joined"] == 1
    assert service.summary()["calls_today"] == 1


def test_daily_limit_is_taken_once_for_merged_calls(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "50")
    monkeypatch.setenv("TTS_DAILY_CALLS", "1")
    service = TtsService()

    async def scenario():
        same = await asyncio.gather(*(service.speech_for("한 문장") for _ in range(3)))
        other = await service.speech_for("다른 문장")
        return same, other

    same, other = asyncio.run(scenario())
    assert all(same) and len(set(same)) == 1
    assert other is None and service.stats["limit"] == 1


def test_reset_while_a_call_runs_does_not_cache_the_old_sound(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "200")
    monkeypatch.setenv("TTS_ENGINE_TIMEOUT_S", "0.1")
    service = TtsService()

    async def scenario():
        old = await service.speech_for(SECRET)
        assert old
        service.reset()  # 새 비밀값: 진행 중이던 호출의 소리는 옛 ID라 넣지 않는다
        assert await service.audio_wait(old) is None  # 재설정 뒤의 GET은 옛 ID를 모른다(404)
        await asyncio.sleep(0.3)

    asyncio.run(scenario())
    assert len(service.cache) == 0 and service.stats["made"] == 0


# --- 5. 모드 버튼은 안내 소리를 기다리지 않는다 ------------------------------------------------------


def test_mode_button_does_not_wait_for_the_announce_sounds(fake, monkeypatch):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "3000")
    with TestClient(main.app) as http:
        demo = Demo(http)
        started = time.monotonic()
        response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": "m-warm-1", "mode": "daily"})
        elapsed = time.monotonic() - started
        assert response.status_code == 200, response.text
        assert elapsed < 2.0  # 안내 소리(3초)를 기다리지 않았다
        [event] = [e for e in main.core.bus.history(demo.session) if e.type == "mode.changed"][-1:]
        # 소리는 아직 없지만 만들기를 시작한 ID가 붙는다(GET이 기다린다. 경로 안내 소리 수정 (a))
        assert event.data.announce is not None and event.data.announce.speech_id
        assert main.tts_service.cached(event.data.announce.text) is None
        assert main.tts_service.summary()["inflight"] >= 1  # 뒤에서 만드는 중


def test_with_pregen_the_first_mode_announce_has_a_sound(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_FAKE_DELAY_MS", "3000")  # 엔진으로는 제때 못 만든다
    announce = [sentence for text in main.core_module.ANNOUNCE_TEXT.values() for _, sentence in pregen.units("a", text)]
    write_pregen(tmp_path, announce, {"engine": "fake"}, audio=engine.silent_mp3(10))  # 파일은 문장 단위
    monkeypatch.setenv("TTS_PREGEN_DIR", str(tmp_path))
    calls = count_fake_calls(monkeypatch)
    with TestClient(main.app) as http:
        demo = Demo(http)
        response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": "m-warm-2", "mode": "daily"})
        assert response.status_code == 200, response.text
        [event] = [e for e in main.core.bus.history(demo.session) if e.type == "mode.changed"][-1:]
        said = event.data.announce
        assert said is not None and said.speech_id
        pieces = len(pregen.units("a", said.text))
        assert http.get("/v1/speech/" + said.speech_id).content == engine.silent_mp3(10) * pieces  # 문장 소리를 이었다
    assert calls == []  # 안내 문장은 모두 올라와 있어 엔진을 부르지 않았다


# --- 5. metrics.tts ----------------------------------------------------------------------------------


def test_metrics_summary_has_tts_counts_without_text_or_key(fake, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    with TestClient(main.app) as http:
        assert asyncio.run(main.tts_service.speech_for(SECRET))
        assert asyncio.run(main.tts_service.speech_for(SECRET))
        response = http.get("/v1/metrics/summary")
    assert response.status_code == 200
    tts = response.json()["metrics"]["tts"]
    assert tts["enabled"] is True and tts["engine"] == "fake"
    assert (tts["made"], tts["hit"], tts["timeout"], tts["failed"], tts["limit"], tts["calls_today"]) == (1, 1, 0, 0, 0, 1)
    dumped = json.dumps(response.json(), ensure_ascii=False)
    assert SECRET not in dumped and FAKE_KEY not in dumped


def test_metrics_summary_tts_when_off():
    with TestClient(main.app) as http:
        tts = http.get("/v1/metrics/summary").json()["metrics"]["tts"]
    assert tts["enabled"] is False and tts["engine"] is None and tts["calls_today"] == 0


# --- 5. 패키징: 서버가 가져오는 패키지와 읽는 파일이 wheel 목록에 있다 -----------------------------------


def test_every_package_and_data_file_is_listed_for_the_wheel():
    import fnmatch
    import tomllib

    data = tomllib.loads((SERVER / "pyproject.toml").read_text(encoding="utf-8"))
    setup = data["tool"]["setuptools"]
    packages, package_data = set(setup["packages"]), setup.get("package-data", {})
    skip = {"tests", ".venv", "build", "__pycache__"}
    found = set()
    for init in SERVER.rglob("__init__.py"):
        parts = init.relative_to(SERVER).parts[:-1]
        if parts and not (set(parts) & skip) and not any(p.endswith(".egg-info") for p in parts):
            found.add(".".join(parts))
    assert {"tts", "stt"} <= found
    assert found <= packages, sorted(found - packages)
    for package in sorted(found):
        folder = SERVER.joinpath(*package.split("."))
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            if path.suffix not in (".json", ".txt") or "__pycache__" in relative.parts:
                continue
            if (folder / relative.parts[0] / "__init__.py").exists() and len(relative.parts) > 1:
                continue  # 하위 패키지의 파일은 그 패키지가 본다
            patterns = package_data.get(package, [])
            assert any(fnmatch.fnmatch(relative.as_posix(), pattern) for pattern in patterns), (package, relative)
    assert {"tts_defaults.json", "speak_rules.json", "pregen_texts_demo.txt"} <= set(package_data["tts"])


# --- 5. 발음 표기와 되읽기(app/times)의 시각 낱말 ----------------------------------------------------


def test_speech_reading_of_hhmm_matches_the_readback_words_for_every_minute():
    for minutes in range(24 * 60):
        hhmm = "%02d:%02d" % divmod(minutes, 60)
        assert speak.to_speech_text(hhmm) == speak.to_speech_text(times.label(hhmm)), hhmm
    assert speak.to_speech_text(times.readback([("arrive_by", "00:00")])).endswith("자정까지")
    assert speak.to_speech_text(times.readback([("arrive_by", "12:00")])).endswith("정오까지")
    assert speak.to_speech_text(times.readback([("arrive_by", "00:30")])).endswith("밤 열두 시 삼십 분까지")
    assert speak.to_speech_text(times.readback([("arrive_by", "12:30")])).endswith("낮 열두 시 삼십 분까지")


# --- 4. 시연 대본의 동적 문장 목록과 pregen --texts ------------------------------------------------------


@pytest.mark.pipeline
def test_demo_texts_file_is_what_the_demo_says(monkeypatch):
    from test_demo_scenario import started
    from test_mvp_demo import MORNING

    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    said = []
    real = main.core.speech_for

    async def recorded(text, left_s=None, report=None):
        said.append(text)
        return await real(text, left_s, report)

    monkeypatch.setattr(main.core, "speech_for", recorded)
    with TestClient(main.app) as http:
        started(http)
    lines = pregen.read_texts(DEMO_TEXTS)
    said = [one for text in said for one in split_sentences(text)]  # 서버 TTS는 문장마다 소리를 찾는다(두 문장 응답, 2026-12-22)
    assert lines and set(lines) <= set(said), sorted(set(lines) - set(said))
    assert not set(lines) & set(fixed_texts())  # 고정 문장은 목록에 넣지 않는다(이미 대상이다)


def test_pregen_dry_run_counts_the_texts_file(monkeypatch, capsys, tmp_path):
    async def boom(self, text):
        raise AssertionError("호출하면 안 된다")

    monkeypatch.setattr(engine.OpenAiTtsEngine, "synthesize", boom)
    assert pregen_tts.main(["--texts", str(DEMO_TEXTS), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    listed = len(pregen.read_texts(DEMO_TEXTS))  # 시연 대본이 바뀌면 줄 수도 바뀐다
    assert "글 목록 파일에서 %d문장" % listed in out and "대상 %d문장" % (len(fixed_texts()) + listed) in out
    assert list(tmp_path.iterdir()) == []


class FakeOpenAi:
    def __init__(self):
        self.seen = []

    async def synthesize(self, text):
        self.seen.append(text)
        return MP3


def test_pregen_run_with_texts_writes_conditions_and_the_server_loads_it(openai_on, monkeypatch, capsys, tmp_path):
    fake_engine = FakeOpenAi()
    monkeypatch.setattr(engine, "OpenAiTtsEngine", lambda timeout_s=None: fake_engine)
    out_dir = tmp_path / "pregen"
    assert pregen_tts.main(["--run", "--texts", str(DEMO_TEXTS), "--out", str(out_dir)]) == 0
    index_text = (out_dir / "index.json").read_text(encoding="utf-8")
    index = json.loads(index_text)
    assert index["conditions"] == engine.conditions("openai")
    assert all(line not in index_text for line in pregen.read_texts(DEMO_TEXTS))
    assert FAKE_KEY not in index_text and FAKE_KEY not in capsys.readouterr().out
    service = TtsService()
    result = pregen.load(service, out_dir, DEMO_TEXTS)
    assert result["loaded"] == len(fake_engine.seen) == len(fixed_texts()) + len(pregen.read_texts(DEMO_TEXTS)) and result["missing"] == 0


def test_pregen_remakes_files_when_the_old_index_has_other_conditions(openai_on, tmp_path):
    items = [("a", "하나"), ("b", "둘")]
    asyncio.run(pregen_tts.pregenerate(items, FakeOpenAi(), tmp_path))
    again = asyncio.run(pregen_tts.pregenerate(items, FakeOpenAi(), tmp_path))
    assert again["skipped"] == 2 and again["stale"] is False
    changed = dict(engine.conditions("openai"), voice="marin")
    remade = asyncio.run(pregen_tts.pregenerate(items, FakeOpenAi(), tmp_path, conditions=changed))
    assert remade["made"] == 2 and remade["skipped"] == 0 and remade["stale"] is True


# --- 5. smoke: 연결 시간과 전체 시간을 따로 ------------------------------------------------------------


def test_post_http_reports_connect_and_total_time_without_text_or_key(monkeypatch):
    class Response:
        status = 200

        def __init__(self):
            self.chunks = [MP3, b""]

        def read1(self, size):
            return self.chunks.pop(0)

    class Connection:
        def __init__(self, host, timeout=None, context=None):
            self.sock = None

        def connect(self):
            time.sleep(0.02)

        def request(self, method, path, body=None, headers=None):
            pass

        def getresponse(self):
            time.sleep(0.01)
            return Response()

        def close(self):
            pass

    seen = []
    monkeypatch.setattr(engine.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(engine, "timing_hook", seen.append)
    assert engine._post_http(b'{"input": "secret"}', FAKE_KEY, time.monotonic() + 4) == MP3
    [timing] = seen
    assert set(timing) == {"connect_ms", "first_byte_ms", "total_ms"}
    assert 15 <= timing["connect_ms"] <= timing["first_byte_ms"] <= timing["total_ms"]


def test_smoke_summary_prints_connect_and_total_per_call():
    lines = tts_smoke.timing_lines([{"connect_ms": 300.0, "first_byte_ms": 700.0, "total_ms": 900.0},
                                    {"connect_ms": 100.0, "first_byte_ms": 400.0, "total_ms": 500.0}])
    text = "\n".join(lines)
    assert "성공한 호출 2번" in text
    assert "1번째: 연결 300 ms, 첫 바이트 700 ms, 전체 900 ms" in text
    assert "중앙값: 연결 200 ms, 전체 700 ms (연결 몫 29%)" in text


# --- 시연 확정 대본 05~07 글 목록(자리표시 펼치기) ----------------------------------------------------

SCRIPT_TEXTS = SERVER / "tts" / "pregen_texts_script.txt"


def test_script_texts_expand_the_confirmed_script_sentences():
    lines = pregen.read_texts(SCRIPT_TEXTS)
    assert lines == [
        "당일치기 여행으로 경주는 어때요?",
        "찜해 두셨던 월정교와 여미온을 넣었어요.",
        "지금 코스로는 오후 3시 37분에 돌아와요.",
        "찜해 두신 대왕암공원에 들를 수 있어요.",
        "그러면 오후 5시 21분에 돌아올 예정이에요.",
        "첫 번째 추천인 대왕암공원을 경유지로 추가했어요.",
        "예상 귀가 시각은 오후 5시 21분이에요.",
        "첫 목적지인 월정교로 안내할게요.",
    ]
    assert all(len(split_sentences(line)) == 1 for line in lines)  # 한 줄이 문장 하나
    assert not set(lines) & set(fixed_texts())
    assert {"오늘은 어떤 여행이 끌리세요?", "이 코스로 출발할까요?", "코스를 확정했어요."} <= set(fixed_texts())  # 대본 문장이 템플릿 고정 문장(PR #104)


def test_script_time_sentences_read_as_the_script_says():
    said = speak.to_speech_text("지금 코스로는 오후 1시 34분에 돌아와요. 오후 2시 45분이에요.")
    assert "오후 한 시 삼십사 분" in said and "오후 두 시 사십오 분" in said


def test_texts_file_placeholder_expands_all_combinations_and_rejects_unknown(tmp_path):
    path = tmp_path / "t.txt"
    path.write_text("@a = 13:34 | 14:45\n@b = 가 | 나\n{a} {b}\n", encoding="utf-8")
    assert pregen.read_texts(path) == ["오후 1시 34분 가", "오후 1시 34분 나", "오후 2시 45분 가", "오후 2시 45분 나"]
    path.write_text("{c}에 가요.\n", encoding="utf-8")
    with pytest.raises(ValueError):
        pregen.read_texts(path)
    assert pregen_tts.main(["--texts", str(path), "--out", str(tmp_path / "o")]) == 2


def test_script_texts_dry_run_texts_only_counts_without_calling(monkeypatch, capsys, tmp_path):
    async def boom(self, text):
        raise AssertionError("호출하면 안 된다")

    monkeypatch.setattr(engine.OpenAiTtsEngine, "synthesize", boom)
    assert pregen_tts.main(["--texts-only", "--texts", str(SCRIPT_TEXTS), "--out", str(tmp_path)]) == 0
    assert "대상 8문장" in capsys.readouterr().out
