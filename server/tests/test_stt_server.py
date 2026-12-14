"""서버 STT(docs/iaynu/stt-server-design.md): 가짜 엔진으로 ok·noisy·empty·failed, 키 없음, 한도, 제한 시간, 크기·형식,
없는 세션, 빈 결과 터치 안내, 힌트, 로그, stt_id 턴 잇기, 재전송. 실제 OpenAI는 부르지 않는다(conftest가 연결을 막는다)."""

import logging
import struct

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import schemas as s
from app.events import bus
from app.main import app, core, state, stt_service
from app.metrics import store
from gate_helpers import new_trip
from stt import config, hints, wav as stt_wav

client = TestClient(app)
SECRET = "비밀받아쓰기문장"
HEADERS = {"Content-Type": "audio/wav"}


def make_wav(ms=1000, rate=16000, channels=1, bits=16, fmt=1):
    data = b"\x00" * (rate * channels * bits // 8 * ms // 1000)
    head = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, fmt, channels, rate,
                       rate * channels * bits // 8, channels * bits // 8, bits, b"data", len(data))
    return head + data


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    state.clear()
    bus.clear()
    store.clear()
    stt_service.reset()
    monkeypatch.setenv("STT_ENGINE", "fake")
    monkeypatch.setenv("STT_FAKE_TEXT", SECRET)
    yield
    stt_service.reset()


def known_session(session="s-stt"):
    new_trip(session)
    return session


def upload(session="s-stt", body=None, **kwargs):
    return client.post("/v1/sessions/%s/stt" % session, content=make_wav() if body is None else body,
                       headers=HEADERS, **kwargs)


def result(response):
    assert response.status_code == 200, response.text
    return s.SttResult.model_validate(response.json())


def stt_metrics():
    return [e for e in store.all() if e.type == "stt_completed"]


# --- 결과 네 가지 -------------------------------------------------------------------------


def test_ok_returns_text_and_stt_id():
    got = result(upload(known_session()))
    assert (got.status, got.text, got.error_code, got.say) == ("ok", SECRET, None, None)
    assert got.stt_id.startswith("stt-")
    assert stt_metrics()[0].payload["status"] == "ok"


@pytest.mark.parametrize("fake, status, code", [
    ("noisy", "noisy", "STT_NOISY"), ("empty", "empty", "STT_EMPTY"), ("failed", "failed", "STT_FAILED")])
def test_fake_results(monkeypatch, fake, status, code):
    monkeypatch.setenv("STT_FAKE_RESULT", fake)
    got = result(upload(known_session()))
    assert (got.status, got.error_code, got.text) == (status, code, None)
    assert got.say and "화면" in got.say or status == "empty"


def test_noisy_says_use_touch_from_the_first_time(monkeypatch):
    monkeypatch.setenv("STT_FAKE_RESULT", "noisy")
    assert "시끄러" in result(upload(known_session())).say


def test_second_empty_in_a_row_is_use_touch_and_ok_resets(monkeypatch):
    session = known_session()
    monkeypatch.setenv("STT_FAKE_RESULT", "empty")
    first, second, third = (result(upload(session)) for _ in range(3))
    assert (first.error_code, second.error_code, third.error_code) == ("STT_EMPTY", "STT_USE_TOUCH", "STT_USE_TOUCH")
    assert "다시" in first.say and "화면" in second.say
    monkeypatch.setenv("STT_FAKE_RESULT", "ok")
    assert result(upload(session)).status == "ok"  # 셈을 0으로 되돌린다
    monkeypatch.setenv("STT_FAKE_RESULT", "empty")
    assert result(upload(session)).error_code == "STT_EMPTY"


def test_empty_streak_is_per_session(monkeypatch):
    monkeypatch.setenv("STT_FAKE_RESULT", "empty")
    a, b = known_session("s-a"), known_session("s-b")
    result(upload(a))
    assert result(upload(b)).error_code == "STT_EMPTY"


def test_blank_text_and_short_audio_are_empty(monkeypatch):
    monkeypatch.setenv("STT_FAKE_TEXT", " . ,")
    assert result(upload(known_session())).status == "empty"
    monkeypatch.setenv("STT_FAKE_TEXT", SECRET)
    short = result(upload("s-stt", make_wav(ms=200)))  # 0.3초 미만은 400이 아니라 empty
    assert (short.status, short.error_code) == ("empty", "STT_USE_TOUCH")  # 앞 호출이 첫 empty였다
    assert stt_metrics()[-1].payload["failure"] == "short"


# --- 꺼짐·키·한도·제한 시간 -----------------------------------------------------------------


def test_engine_unset_behaves_like_before(monkeypatch):
    monkeypatch.delenv("STT_ENGINE")
    got = result(client.post("/v1/sessions/nope/stt", content=b"garbage", headers=HEADERS))  # 본문도 세션도 보지 않는다
    assert (got.status, got.error_code) == ("failed", "STT_FAILED") and "화면" in got.say
    assert stt_metrics() == []
    assert core.stt_link is not None and core.stt_link("s", "stt-x") is None


def test_openai_without_key_is_failed_and_does_not_connect(monkeypatch):
    monkeypatch.setenv("STT_ENGINE", "openai")
    got = result(upload(known_session()))  # conftest가 연결 시도를 실패시킨다
    assert (got.status, got.error_code) == ("failed", "STT_FAILED")
    assert stt_metrics()[0].payload["failure"] == "no_key"


def test_daily_calls_limit_blocks_the_next_call(monkeypatch, caplog):
    monkeypatch.setenv("STT_DAILY_CALLS", "2")
    session = known_session()
    caplog.set_level(logging.INFO, logger="travel_mate.stt")
    statuses = [result(upload(session)).status for _ in range(4)]
    assert statuses == ["ok", "ok", "failed", "failed"]
    assert stt_metrics()[-1].payload["failure"] == "calls"
    assert len([r for r in caplog.records if "하루 한도" in r.getMessage()]) == 1  # 로그 한 줄


def test_daily_budget_limit_blocks_even_when_calls_remain(monkeypatch):
    monkeypatch.setenv("STT_DAILY_BUDGET_USD", "0")  # 비용 한도가 호출 횟수(기본 1000)보다 먼저 닿는다
    got = result(upload(known_session()))
    assert (got.status, got.error_code) == ("failed", "STT_FAILED")
    assert stt_metrics()[0].payload["failure"] == "budget"


def test_estimated_cost_counts_toward_budget(monkeypatch):
    monkeypatch.setenv("STT_DAILY_BUDGET_USD", "0.5")
    monkeypatch.setenv("STT_FAKE_DELAY_MS", "0")
    session = known_session()
    stt_service._take_daily(0.6)  # 어제까지가 아니라 오늘 이미 쓴 비용
    assert result(upload(session)).status == "failed"
    assert stt_metrics()[0].payload["failure"] == "budget"


def test_engine_timeout_is_failed(monkeypatch):
    monkeypatch.setenv("STT_FAKE_DELAY_MS", "3000")
    monkeypatch.setenv("STT_TIMEOUT_S", "0.5")
    got = result(upload(known_session()))
    assert (got.status, got.error_code) == ("failed", "STT_FAILED")
    event = stt_metrics()[0]
    assert event.payload["failure"] == "timeout" and event.result == "timeout"


def test_per_minute_limit_is_failed_not_429(monkeypatch):
    session = known_session()
    statuses = [result(upload(session)).status for _ in range(config.PER_MINUTE + 1)]
    assert statuses[:config.PER_MINUTE] == ["ok"] * config.PER_MINUTE and statuses[-1] == "failed"
    assert stt_metrics()[-1].payload["failure"] == "rate"


# --- 본문 검사 ------------------------------------------------------------------------------


def test_too_large_is_422(monkeypatch):
    session = known_session()
    big = make_wav(ms=17000)  # 512KB 넘음
    assert len(big) > config.MAX_BYTES
    response = upload(session, big)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert stt_metrics() == []


def test_too_large_is_refused_before_reading_body():
    import asyncio

    from app.errors import ApiError
    from app.main import _read_wav

    class FakeRequest:
        def __init__(self, length, chunks):
            self.headers = {} if length is None else {"content-length": str(length)}
            self.read = 0
            self._chunks = chunks

        async def stream(self):
            for chunk in self._chunks:
                self.read += len(chunk)
                yield chunk

    chunk = b"\x00" * 65536
    declared = FakeRequest(config.MAX_BYTES + 1, [chunk] * 100)  # Content-Length가 넘으면 하나도 읽지 않는다
    with pytest.raises(ApiError):
        asyncio.run(_read_wav(declared))
    assert declared.read == 0
    undeclared = FakeRequest(None, [chunk] * 100)  # 없으면 읽는 중 누적이 넘는 자리에서 멈춘다
    with pytest.raises(ApiError):
        asyncio.run(_read_wav(undeclared))
    assert config.MAX_BYTES < undeclared.read <= config.MAX_BYTES + len(chunk)


@pytest.mark.parametrize("body", [
    b"", b"not a wav at all", b"RIFF\x00\x00\x00\x00WAVE", make_wav(rate=44100), make_wav(channels=2),
    make_wav(bits=8), make_wav(fmt=3)],
    ids=["empty", "text", "header_only", "44100hz", "stereo", "8bit", "float"])
def test_non_wav_or_wrong_format_is_422(body):
    response = upload(known_session(), body)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert SECRET not in response.text


def test_unknown_session_is_404_and_not_registered():
    response = client.post("/v1/sessions/ghost/stt", content=make_wav(), headers=HEADERS)
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"
    assert not core.session_known("ghost")


def test_wav_duration():
    assert stt_wav.duration_ms(make_wav(ms=1500)) == 1500
    with pytest.raises(stt_wav.WavError):
        stt_wav.duration_ms(b"RIFF")


# --- 힌트 ---------------------------------------------------------------------------------


def test_hints_are_at_most_three_unique_and_clean():
    got = hints.clean(["가", "가", "나\n다", "<b>", "", "라", "마", "바"])
    assert got == ["가", "라", "마"]
    assert len(hints.clean(["x" * 41, "a", "b", "c", "d"])) == 3


def named_session(session="s-hint", names=("성심당", "엑스포다리", "한밭수목원")):
    """stub 후보에는 장소 이름이 없어 이름을 넣은 목록으로 바꾼다."""
    new_trip(session)
    record = core.store.trips_for_session(session)[0]
    record.candidates = [c.model_copy(update={"place": s.PlaceSummary.model_construct(name=names[i % len(names)] + str(i))})
                         for i, c in enumerate(record.candidates)]
    return session, sorted(record.candidates, key=lambda c: c.rank)


def test_hint_places_come_from_the_session_state_at_request_time():
    session, ranked = named_session()
    names = core.stt_hint_places(session)
    assert names[-2:] == [c.place.name for c in ranked[:2]]  # 지금 후보 목록의 위 2곳
    assert len(hints.clean(names)) <= 3
    assert core.stt_hint_places("ghost") == []
    assert not core.session_known("ghost")


def test_hint_count_in_metric_and_not_the_names():
    session, _ = named_session()
    upload(session)
    event = stt_metrics()[0]
    assert 0 < event.payload["hint_count"] <= 3
    assert not any(n in repr(event.payload) for n in core.stt_hint_places(session))


# --- 로그·지표에 글이 없다 ---------------------------------------------------------------------


def test_no_transcript_text_in_logs_or_metrics(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    session = known_session()
    ok = result(upload(session))
    for fake in ("noisy", "empty", "failed"):
        monkeypatch.setenv("STT_FAKE_RESULT", fake)
        upload(session)
    monkeypatch.setenv("STT_FAKE_RESULT", "ok")
    client.post("/v1/turns", json={"id": "t-log", "session_id": session, "request_id": "r-log", "input_mode": "voice",
                                   "text": "응", "barge_in": False, "stt_id": ok.stt_id})
    assert SECRET not in caplog.text
    assert SECRET not in "".join(repr(e.model_dump()) for e in store.all() if e.type != "turn_completed"
                                 and e.type != "turn_created")
    assert all(SECRET not in repr(e.payload) for e in store.all())


# --- stt_id로 턴 잇기 ----------------------------------------------------------------------


def turn(session, ok, tid="t-1", rid_="r-1", text="단말이 들은 글", **extra):
    return client.post("/v1/turns", json={"id": tid, "session_id": session, "request_id": rid_, "input_mode": "voice",
                                          "text": text, "barge_in": False, "stt_id": ok.stt_id, **extra})


def test_stt_id_turn_uses_server_text_and_records_mismatch():
    session = known_session()
    ok = result(upload(session))
    response = turn(session, ok)
    assert response.status_code == 202 and response.json()["text"] == SECRET
    link = [e for e in store.all() if e.type == "stt_link"][0]
    assert link.payload["stt_link"] == "linked" and link.payload["stt_id"] == ok.stt_id
    assert [e for e in store.all() if e.type == "stt_text_mismatch"]
    assert SECRET not in repr(link.payload)


def test_same_text_records_no_mismatch():
    session = known_session()
    ok = result(upload(session))
    turn(session, ok, text=SECRET)
    assert not [e for e in store.all() if e.type == "stt_text_mismatch"]


def test_stt_id_is_used_once_then_device_text(monkeypatch):
    session = known_session()
    ok = result(upload(session))
    assert turn(session, ok, "t-1", "r-1").json()["text"] == SECRET
    second = turn(session, ok, "t-2", "r-2")
    assert second.json()["text"] == "단말이 들은 글"
    assert [e.payload["stt_link"] for e in store.all() if e.type == "stt_link"] == ["linked", "used"]


def test_foreign_missing_and_expired_use_device_text():
    session, other = known_session("s-mine"), known_session("s-other")
    ok = result(upload(session))
    assert turn(other, ok, "t-f", "r-f").json()["text"] == "단말이 들은 글"
    missing = s.SttResult(status="ok", text="x", stt_id="stt-none")
    assert turn(session, missing, "t-m", "r-m").json()["text"] == "단말이 들은 글"
    # 만료: 시계를 앞으로
    now = stt_service._monotonic()
    stt_service._monotonic = lambda: now + config.LINK_TTL_S + 1
    try:
        expired = result(upload(session))
        stt_service._monotonic = lambda: now + 3 * config.LINK_TTL_S + 5
        assert turn(session, expired, "t-e", "r-e").json()["text"] == "단말이 들은 글"
    finally:
        stt_service._monotonic = __import__("time").monotonic
    kinds = sorted(e.payload["stt_link"] for e in store.all() if e.type == "stt_link")
    assert kinds == ["expired", "foreign", "missing"]


def test_retransmitted_turn_returns_previous_result_and_does_not_link_again():
    session = known_session()
    ok = result(upload(session))
    first = turn(session, ok, "t-r", "r-same")
    again = turn(session, ok, "t-r", "r-same")  # 같은 request_id 재전송
    assert again.status_code == 202 and again.json()["id"] == first.json()["id"]
    assert again.json()["text"] == SECRET
    assert len([e for e in store.all() if e.type == "stt_link"]) == 1  # 한 번만 이었다


def test_stt_off_turn_with_stt_id_uses_device_text(monkeypatch):
    session = known_session()
    ok = result(upload(session))
    monkeypatch.delenv("STT_ENGINE")
    assert turn(session, ok).json()["text"] == "단말이 들은 글"
    assert not [e for e in store.all() if e.type == "stt_link"]


# --- SttResult 짝 검사 ---------------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [
    {"status": "ok"}, {"status": "ok", "text": ""}, {"status": "ok", "text": "x", "error_code": "STT_FAILED"},
    {"status": "failed"}])
def test_stt_result_pair_checks_reject(kwargs):
    with pytest.raises(ValidationError):
        s.SttResult(stt_id="stt-1", **kwargs)


def test_stt_result_pair_checks_allow_valid():
    s.SttResult(status="ok", text="x", stt_id="stt-1")
    s.SttResult(status="failed", error_code="STT_FAILED", stt_id="stt-1")
    s.SttResult(status="noisy", error_code="STT_NOISY", stt_id="stt-1")
    s.SttResult(status="empty", stt_id="stt-1")


# --- 첫 실제 호출 확인 스크립트(dry-run이 기본) ------------------------------------------------


def test_first_call_script_is_dry_run_by_default(tmp_path, capsys):
    from scripts import stt_first_call

    path = tmp_path / "a.wav"
    path.write_bytes(make_wav())
    assert stt_first_call.main(["--wav", str(path), "--hint", "성심당"]) == 0  # 연결은 conftest가 막는다
    out = capsys.readouterr().out
    assert "dry-run" in out and "keywords[]" in out and "languages[]" in out
    path.write_bytes(b"not wav")
    assert stt_first_call.main(["--wav", str(path)]) == 2


def test_first_call_script_run_without_key_does_not_call(tmp_path, capsys):
    from scripts import stt_first_call

    path = tmp_path / "a.wav"
    path.write_bytes(make_wav())
    assert stt_first_call.main(["--wav", str(path), "--run"]) == 2
    assert "OPENAI_API_KEY가 없다" in capsys.readouterr().out
