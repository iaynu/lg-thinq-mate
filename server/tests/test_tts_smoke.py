"""서버 TTS 실제 호출 시험 스크립트(scripts/tts_smoke.py): 기본은 호출 없음, --run 없이는 OpenAI를 부르지 않음,
키 값 미노출, 제한 시간 옵션, 결과 글 형식, 그리고 --run의 서버 경로(모의 OpenAI 호출). 실제 OpenAI는 부르지 않는다."""

import os
import time

import pytest

from scripts import tts_smoke as smoke
from tts import engine

FAKE_KEY = "sk-smoke-KEY-VALUE-0123456789"
# 모의 OpenAI 소리: 실제와 같은 MPEG-2 Layer III 24kHz 모노 128kbps 프레임(384바이트) 셋. 문장 소리를 이어 붙이려면
# 프레임으로 읽혀야 한다(tts/mp3.py).
MP3 = (b"\xff\xf3\xc4\xc0" + b"\x00" * 380) * 3


class Recorder:
    """engine._post_http 대신 쓰는 모의 OpenAI. 본문·키를 기록하고, 호출 때의 환경 변수 상태도 본다."""

    def __init__(self, delay=0.0):
        self.calls = []
        self.delay = delay
        self.llm_key_seen = []

    def __call__(self, body, key, deadline):
        self.calls.append((body, key))
        self.llm_key_seen.append(os.environ.get("ANTHROPIC_API_KEY"))
        if self.delay:
            time.sleep(self.delay)
        return MP3


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "OPENAI_API_KEY", "TTS_OPENAI_VOICE", "TTS_OPENAI_INSTRUCTIONS"):
        monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


@pytest.fixture
def mock_openai(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(engine, "_post_http", recorder)
    return recorder


# --- 기본은 호출 없음 ------------------------------------------------------------------------------


def test_default_is_a_dry_run_that_calls_nothing(key, mock_openai, capsys, tmp_path):
    assert smoke.main(["--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert mock_openai.calls == []
    assert "--run" in out and "최대 7번" in out  # 문장 단위: 고정 대사 한 문장 × 5번 + 장소 대사 두 문장
    assert "비용 어림" in out and "지금은 아무 것도 부르지 않았다" in out
    assert FAKE_KEY not in out
    assert not (tmp_path / "summary.txt").exists()


def test_run_without_a_key_stops_and_calls_nothing(mock_openai, capsys, tmp_path):
    assert smoke.main(["--run", "--out", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert mock_openai.calls == []
    assert "OPENAI_API_KEY가 없다" in captured.err
    assert "없음" in captured.out


def test_bad_options_are_refused_before_anything_runs(key, mock_openai, capsys):
    with pytest.raises(SystemExit):
        smoke.main(["--timeout-s", "5"])  # GET 대기는 0.1~3.5초
    with pytest.raises(SystemExit):
        smoke.main(["--timeout-s", "3.8"])  # 상한 3.5초를 넘는다
    with pytest.raises(SystemExit):
        smoke.main(["--repeat", "0"])
    with pytest.raises(SystemExit):
        smoke.main(["--repeat", str(smoke.MAX_REPEAT + 1)])
    assert mock_openai.calls == []


# --- 계획과 비용 어림 ------------------------------------------------------------------------------


def test_plan_shows_the_timeout_you_chose_and_the_call_count(key):
    text = "\n".join(smoke.plan_lines(5, 1.0, smoke.DEFAULT_OUT, True))
    assert "1.0초 (--timeout-s)" in text
    assert "최대 7번" in text and "캐시가 맞으면 3번" in text
    assert "있음(값은 보지도 출력하지도 않는다)" in text


def test_default_timeout_is_the_get_wait_default():
    text = "\n".join(smoke.plan_lines(5, None, smoke.DEFAULT_OUT, False))
    assert "소리 받기(GET)가 기다리는 시간: 3.5초 (기본)" in text and "마감 4초" in text
    assert "턴은 기다리지 않는다" in text
    assert "없음" in text


def test_cost_is_cents_even_at_the_largest_repeat():
    assert smoke.worst_estimate(5)["usd"] < 0.01  # 몇 센트 이하
    assert smoke.worst_estimate(smoke.MAX_REPEAT)["usd"] < smoke.MAX_USD


# --- 결과 글 ------------------------------------------------------------------------------------


def _row(turn_ms, speech=True, made=0, hit=0, timeout=0, reason=None, text="여행 모드를 시작할게요. 어디로 가세요?"):
    row = {"text": text, "state": "speaking", "turn_ms": turn_ms, "made": made, "hit": hit, "timeout": timeout,
           "limit": 0, "failed": 0, "too_long": 0, "speech_id": "sp-x" if speech else None, "reason": reason,
           "get_status": None, "get_ms": None, "content_type": None, "audio": None}
    if speech:
        row.update(get_status=200, get_ms=3.0, content_type="audio/mpeg", audio=MP3)
    return row


def test_summary_lines_have_the_five_parts_and_medians():
    fixed = [_row(1200, made=1), _row(5, hit=1), _row(7, hit=1)]
    place = _row(300, made=1, text="양평, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?")
    text = "\n".join(smoke.summary_lines({"repeat": 3, "timeout_s": 0.6, "fixed": fixed, "place": place}))
    for label in ("① 응답 소리 번호", "② 소리 받기", "③ 턴 접수부터", "④ 소리 받기 대기 시간 초과", "⑤ OpenAI 호출 시간"):
        assert label in text
    assert "3/3번 채워짐" in text
    assert "캐시 적중 2/2번" in text  # 두 번째 이후 두 번은 모두 캐시에서
    assert "중앙값 6 ms, 최댓값 7 ms" in text
    assert "200, audio/mpeg, %s바이트" % format(len(MP3), ",") in text
    assert "판정: 통과" in text


def test_summary_names_the_reason_when_no_sound_comes():
    fixed = [_row(610, speech=False, timeout=1, reason="timeout")]
    place = _row(600, speech=False, timeout=1, reason="timeout", text="양평, 목적지로 저장했어요.")
    text = "\n".join(smoke.summary_lines({"repeat": 1, "timeout_s": 0.6, "fixed": fixed, "place": place}))
    assert "고정 대사: 0/1번 채워짐" in text
    assert "비어 있음(이유: timeout)" in text
    assert "소리 받기 대기 시간 초과: 2번" in text
    assert "판정: 실패" in text


# --- --run의 서버 경로(모의 OpenAI) ----------------------------------------------------------------


@pytest.mark.pipeline
def test_run_walks_the_server_path_with_a_mock_engine(key, mock_openai, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-smoke-not-real")  # 시험 중에는 LLM 키가 보이지 않아야 한다
    rc = smoke.main(["--run", "--repeat", "2", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0, out
    # 소리는 문장 단위다: 고정 대사(한 문장)는 처음 한 번만 실제 호출(나머지는 캐시), 장소 대사(두 문장) 한 번
    assert len(mock_openai.calls) == 3
    assert mock_openai.llm_key_seen == [None] * 3
    assert "캐시 적중 1/1번" in out
    assert "② 소리 받기" in out and "200, audio/mpeg" in out
    assert "판정: 통과" in out
    # 장소 대사 소리는 두 문장 소리를 이어 붙인 것이다(정보 프레임이 없는 조각은 그대로 잇는다)
    assert (tmp_path / "fixed.mp3").read_bytes() == MP3 and (tmp_path / "place.mp3").read_bytes() == MP3 * 2
    summary = (tmp_path / "summary.txt").read_text(encoding="utf-8")
    assert "판정: 통과" in summary
    assert FAKE_KEY not in out and FAKE_KEY not in summary
    # 시험이 끝나면 환경 변수는 원래대로 돌아온다
    assert os.environ.get("ANTHROPIC_API_KEY") == "sk-ant-smoke-not-real"
    assert os.environ.get("TTS_ENGINE") is None and os.environ.get("TTS_ENGINE_TIMEOUT_S") is None


@pytest.mark.pipeline
def test_slow_engine_is_counted_as_a_timeout_and_gives_no_sound(key, monkeypatch, tmp_path, capsys):
    slow = Recorder(delay=0.8)  # GET 대기 0.6초보다 길다(턴은 기다리지 않는다)
    monkeypatch.setattr(engine, "_post_http", slow)
    rc = smoke.main(["--run", "--repeat", "1", "--timeout-s", "0.6", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "(이유: timeout)" in out and "판정: 실패" in out
    # GET은 404로 끝나도 호출은 뒤에서 끝까지 받아 캐시에 넣었다(시험 끝에 기다린다)
    assert "만듦 3, 진행 중 호출에 합침 0, 실패 0" in out  # 고정 한 문장 + 장소 두 문장
    assert not (tmp_path / "fixed.mp3").exists()
    assert FAKE_KEY not in out


@pytest.mark.pipeline
def test_timeout_option_is_used_during_the_run_only(key, mock_openai, tmp_path, capsys):
    rc = smoke.main(["--run", "--repeat", "1", "--timeout-s", "1.0", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "소리 받기 대기 1.0초" in out
    assert os.environ.get("TTS_GET_WAIT_S") is None  # 시험이 끝나면 기본값으로 돌아온다
