"""LLM 호출 계측(단계·걸린 시간·캐시·루프 지연)과 시간 제한 환경 변수(docs/iaynu/llm-timeout.md).

실제 Claude API는 부르지 않는다.
- 단계 나누기·끊은 제한·지연 통계·환경 변수는 가짜 값과 가짜 클라이언트로 본다.
- "어느 단계에서 끊겼나"는 실제 SDK(anthropic AsyncAnthropic + httpx2)를 이 컴퓨터 안의 가짜 HTTP 서버(127.0.0.1)에 붙여
  응답 머리를 늦추거나 본문을 천천히 보내서 확인한다(ANTHROPIC_BASE_URL을 그 서버로 돌린다. 키는 가짜).
"""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from nlu import llm as L
from nlu import llm_schema as LS
import schemas as s

I = s.IntentType
SECRET = "비밀발화문장XYZ 어디든 데려가 줘"
FAKE_KEY = "sk-ant-fake-key-never-logged"
MODEL = "claude-haiku-5-5"
SERVER = Path(__file__).resolve().parents[1]


def ctx():
    return s.UnderstandContext(session_id="s", mode="travel", trip_id="t1")


@pytest.fixture(autouse=True)
def fresh_state():
    level, propagate = L.log.level, L.log.propagate
    L.install()
    yield
    L.install()
    L.log.setLevel(level)
    L.log.propagate = propagate


# --- 1. 시간 제한 환경 변수 --------------------------------------------------------------------------


def test_defaults_are_unchanged_without_env():
    st = L.start({})  # 꺼짐(키 없음)이어도 제한 값은 읽는다
    assert (st.sdk_limit_s, st.connect_limit_s, st.call_limit_s) == (1.5, 0.5, None)
    assert L.call_limits(None) == (1.5, 0.5, pytest.approx(1.7))
    assert L.call_limits(2.0) == (1.5, 0.5, pytest.approx(1.7))
    got = L.status()
    assert (got["sdk_timeout_s"], got["connect_timeout_s"]) == (1.5, 0.5)
    assert got["call_timeout_s"] == pytest.approx(1.7)


def test_env_overrides_limits_and_m2_limit_still_caps_them():
    st = L.start({"LLM_SDK_TIMEOUT_S": "3", "LLM_CONNECT_TIMEOUT_S": "1", "LLM_CALL_TIMEOUT_S": "3.3"})
    assert (st.sdk_limit_s, st.connect_limit_s, st.call_limit_s) == (3.0, 1.0, 3.3)
    assert L.call_limits(3.5) == (3.0, 1.0, pytest.approx(3.3))
    # M2 한도(기본 2초)를 넘을 수 없다: SDK는 M2 − 0.1, 호출 전체는 M2 − 0.05까지
    assert L.call_limits(2.0) == (pytest.approx(1.9), 1.0, pytest.approx(1.95))
    assert L.call_limits(None, 10.0) == (10.0, 10.0, pytest.approx(10.2))  # 평가 --timeout-s는 그대로


def test_only_sdk_limit_moves_call_limit_with_it():
    L.start({"LLM_SDK_TIMEOUT_S": "2.5"})
    assert L.call_limits(3.0) == (2.5, 0.5, pytest.approx(2.7))
    assert L.call_limits(None)[2] == pytest.approx(2.7)


def test_call_limit_never_below_sdk_limit():
    L.start({"LLM_SDK_TIMEOUT_S": "2.0", "LLM_CALL_TIMEOUT_S": "1.0"})
    assert L.call_limits(3.0) == (2.0, 0.5, 2.0)


@pytest.mark.parametrize("raw", ["abc", "-1", "0", "nan", "inf", "10", "3.96"])
def test_bad_or_too_large_values_fall_back_to_default_with_warning(raw, caplog):
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        st = L.start({"LLM_SDK_TIMEOUT_S": raw, "LLM_CONNECT_TIMEOUT_S": raw, "LLM_CALL_TIMEOUT_S": raw})
    assert (st.sdk_limit_s, st.connect_limit_s, st.call_limit_s) == (1.5, 0.5, None)
    text = " ".join(r.getMessage() for r in caplog.records)
    for name in ("LLM_SDK_TIMEOUT_S", "LLM_CONNECT_TIMEOUT_S", "LLM_CALL_TIMEOUT_S"):
        assert name in text


@pytest.mark.parametrize("name, top", [("LLM_SDK_TIMEOUT_S", 3.9), ("LLM_CONNECT_TIMEOUT_S", 3.9),
                                       ("LLM_CALL_TIMEOUT_S", 3.95)])
def test_upper_bounds_are_accepted(name, top):
    st = L.start({name: str(top)})
    assert top in (st.sdk_limit_s, st.connect_limit_s, st.call_limit_s)


def test_limits_text_shows_effective_values():
    L.start({"LLM_SDK_TIMEOUT_S": "3"})
    assert L.limits_text(2.0) == "LLM 제한 시간: SDK 1.90초, 연결 0.50초, 호출 전체 1.95초, M2 한도 2.00초"
    assert L.limits_text(3.5) == "LLM 제한 시간: SDK 3.00초, 연결 0.50초, 호출 전체 3.20초, M2 한도 3.50초"


def _m2_in_fresh_process(value):
    env = {k: v for k, v in os.environ.items() if k != "M2_TIMEOUT_S"}
    if value is not None:
        env["M2_TIMEOUT_S"] = value
    out = subprocess.run([sys.executable, "-c", "import app.pipeline as p; print(p.M2_TIMEOUT_S)"],
                         cwd=SERVER, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return float(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("value, expected", [(None, 2.0), ("3.5", 3.5), ("4.5", 2.0)])
def test_m2_limit_env(value, expected):
    assert _m2_in_fresh_process(value) == expected


# --- 2. 단계 나누기·끊은 제한 -----------------------------------------------------------------------


def marks(**points):
    return {"seen": True, "marks": {k.replace("__", "."): v for k, v in points.items()}}


def test_timing_stuck_waiting_for_response_headers():
    record = marks(send_request_headers__started=1.0, send_request_headers__complete=1.001,
                   send_request_body__started=1.001, send_request_body__complete=1.002,
                   receive_response_headers__started=1.002)
    assert L.call_timing(record, 2.502) == ("wait", {"send": 2, "wait": 1500})


def test_timing_stuck_connecting_then_nothing_else():
    record = marks(connect_tcp__started=1.0)
    assert L.call_timing(record, 1.5) == ("connect", {"connect": 500})


def test_timing_tls_counts_as_connect():
    record = marks(connect_tcp__started=1.0, connect_tcp__complete=1.1, start_tls__started=1.1)
    assert L.call_timing(record, 1.5)[0] == "connect"


def test_timing_all_done_and_body_slow():
    record = marks(send_request_headers__started=0.0, send_request_headers__complete=0.005,
                   send_request_body__started=0.005, send_request_body__complete=0.01,
                   receive_response_headers__started=0.01, receive_response_headers__complete=0.81,
                   receive_response_body__started=0.81)
    assert L.call_timing(record, 1.7) == ("body", {"send": 10, "wait": 800, "body": 890})
    record["marks"]["receive_response_body.complete"] = 0.82
    assert L.call_timing(record, 1.7) == ("done", {"send": 10, "wait": 800, "body": 10})


def test_timing_pool_and_unknown():
    assert L.call_timing({"seen": True}, 1.0) == ("pool", {})
    assert L.call_timing({}, 1.0) == (None, {})


class ReadTimeout(Exception):
    pass


class ConnectTimeout(Exception):
    pass


class APITimeoutError(Exception):
    pass


def chained(inner):
    try:
        try:
            raise inner
        except Exception as error:
            raise APITimeoutError("timeout") from error
    except APITimeoutError as outer:
        return outer


def test_cut_by_names_the_limit():
    assert L.cut_by(asyncio.TimeoutError()) == "호출 전체"
    assert L.cut_by(chained(ReadTimeout())) == "SDK 읽기"
    assert L.cut_by(chained(ConnectTimeout())) == "SDK 연결"
    assert L.cut_by(APITimeoutError()) == "SDK"
    assert L.cut_by(RuntimeError("x")) == ""


# --- 3. 가짜 클라이언트: 로그 한 줄과 지연 통계 --------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class FakeClient:
    """create가 걸린 시간(가짜 시계)과 결과(응답 또는 예외)를 차례로 낸다."""

    def __init__(self, clock, *steps):
        self.clock = clock
        self.steps = list(steps)
        self.messages = self

    def with_options(self, **kw):
        return self

    async def create(self, **kw):
        took, result = self.steps.pop(0)
        self.clock.now += took
        await asyncio.sleep(0)
        if isinstance(result, BaseException):
            raise result
        return result


def ok(cache_read=3000, cache_write=0):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(LS.to_llm_output(I.RECOMMEND, {}, "clear"),
                                                              ensure_ascii=False))],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=120, output_tokens=40, cache_read_input_tokens=cache_read,
                              cache_creation_input_tokens=cache_write))


def install(client, clock, **kw):
    kw.setdefault("today", lambda: date(2026, 12, 15))
    return L.install(enabled=True, client=client, model=MODEL, monotonic=clock, **kw)


def test_success_line_has_ms_and_cache_tokens(caplog):
    clock = Clock()
    install(FakeClient(clock, (0.8, ok(cache_read=3120))), clock)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        got = asyncio.run(L.understand_llm(SECRET, ctx()))
    assert got.llm.get("failure") is None
    lines = [r for r in caplog.records if r.getMessage().startswith("LLM 호출 성공")]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO
    line = lines[0].getMessage()
    assert line.startswith("LLM 호출 성공: 호출 #1(turn #1), 단계 모름, 걸린 800 ms, 연결 모름, 입력 지시문 ")
    assert "입력 토큰 120·캐시 읽음 3120·캐시 씀 0·출력 40" in line
    assert "제한 SDK 1.50·연결 0.50·전체 1.70초" in line
    assert L.state().last_cache_read == 3120


def test_failure_line_has_cut_limit_and_unknown_cache(caplog):
    clock = Clock()
    install(FakeClient(clock, (0.5, ok(cache_read=2900)), (1.5, chained(ReadTimeout()))), clock)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        asyncio.run(L.understand_llm(SECRET, ctx()))
        got = asyncio.run(L.understand_llm(SECRET, ctx()))
    assert got.llm["failure"] == "llm_timeout"
    lines = [r for r in caplog.records if r.getMessage().startswith("LLM 호출 실패")]
    assert len(lines) == 1 and lines[0].levelno == logging.WARNING
    line = lines[0].getMessage()
    assert line.startswith("LLM 호출 실패: llm_timeout (APITimeoutError), 끊은 제한 SDK 읽기, 호출 #2(turn #2), ")
    assert "걸린 1500 ms" in line and "입력 토큰 모름·캐시 모름(직전 성공 호출 캐시 읽음 2900)" in line


def test_total_limit_cut_is_named(caplog):
    install(SlowClient(1.0), time.monotonic)
    L.state().call_limit_s = 0.2
    L.state().sdk_limit_s = 0.2
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        got = asyncio.run(L.understand_llm(SECRET, ctx()))
    assert got.llm["failure"] == "llm_timeout"
    line = [r.getMessage() for r in caplog.records if r.getMessage().startswith("LLM 호출 실패")][0]
    assert line.startswith("LLM 호출 실패: llm_timeout (TimeoutError), 끊은 제한 호출 전체, ")


class SlowClient:
    def __init__(self, delay):
        self.delay = delay
        self.messages = self

    def with_options(self, **kw):
        return self

    async def create(self, **kw):
        await asyncio.sleep(self.delay)
        return ok()


def test_no_key_utterance_or_address_in_lines(caplog):
    clock = Clock()
    install(FakeClient(clock, (0.3, ok()), (2.0, chained(ReadTimeout()))), clock)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        asyncio.run(L.understand_llm(SECRET, ctx()))
        asyncio.run(L.understand_llm(SECRET, ctx()))
    text = " ".join(r.getMessage() for r in caplog.records)
    assert SECRET not in text and "비밀발화" not in text and FAKE_KEY not in text


def test_status_has_recent_latency_median_and_max():
    clock = Clock()
    install(FakeClient(clock, (0.4, ok()), (1.6, chained(ReadTimeout())), (0.8, ok())), clock)
    assert (L.status()["latency_recent"], L.status()["latency_median_ms"], L.status()["latency_max_ms"]) == \
        (0, None, None)
    for _ in range(3):
        asyncio.run(L.understand_llm(SECRET, ctx()))
    got = L.status()
    assert (got["latency_recent"], got["latency_median_ms"], got["latency_max_ms"]) == (3, 800, 1600)


def test_latency_window_keeps_recent_only():
    clock = Clock()
    steps = [(0.001 * (i + 1), ok()) for i in range(L.LATENCY_WINDOW + 10)]
    install(FakeClient(clock, *steps), clock)
    for _ in steps:
        asyncio.run(L.understand_llm(SECRET, ctx()))
    got = L.status()
    assert got["latency_recent"] == L.LATENCY_WINDOW and got["latency_max_ms"] == L.LATENCY_WINDOW + 10


def test_cancelled_call_is_logged_but_not_in_latency(caplog):
    install(SlowClient(1.0), time.monotonic)

    async def main():
        task = asyncio.create_task(L.understand_llm(SECRET, ctx()))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        asyncio.run(main())
    assert any(r.getMessage().startswith("LLM 호출 중단(턴 취소 또는 M2 한도): 호출 #1(turn #1)")
               for r in caplog.records)
    assert L.status()["latency_recent"] == 0


def test_lag_probe_sees_blocked_loop():
    async def main():
        probe = L._LagProbe().start()
        await asyncio.sleep(0.06)
        time.sleep(0.3)  # 루프를 막는 동기 작업
        await asyncio.sleep(0.01)
        return probe.stop()
    assert asyncio.run(main()) >= 200


def test_lag_probe_quiet_loop_is_small():
    async def main():
        probe = L._LagProbe().start()
        await asyncio.sleep(0.3)
        return probe.stop()
    assert asyncio.run(main()) < 100


def test_log_level_info_only_for_this_logger():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    try:
        L._LOG_HANDLER = None
        L.start({"LLM_LOG_LEVEL": "info"})
        assert L.log.level == logging.INFO and L.log.handlers and L.log.propagate is False
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("anthropic").level == logging.WARNING
    finally:
        if L._LOG_HANDLER is not None:
            L.log.removeHandler(L._LOG_HANDLER)
            L._LOG_HANDLER = None
        root.handlers = saved


def test_log_level_unset_changes_nothing():
    level = L.log.level
    L.start({})
    assert L.log.level == level


# --- 4. 실제 SDK + 이 컴퓨터 안의 가짜 API: 어느 단계에서 끊겼나 ----------------------------------------


try:
    import anthropic  # noqa: F401
    HAS_SDK = True
except ImportError:
    HAS_SDK = False
needs_sdk = pytest.mark.skipif(not HAS_SDK, reason="anthropic 패키지가 없다")


class LocalApi:
    """HTTP/1.1 keep-alive 서버. POST /v1/messages는 head_delay 뒤 머리를 보내고 본문을 body_chunks번 나눠
    body_gap 간격으로 보낸다. GET(데우기)은 get_delay 뒤 답한다. 연결 수를 센다."""

    def __init__(self, head_delay=0.0, body_chunks=1, body_gap=0.0, get_delay=0.0, cache_read=0):
        self.head_delay, self.body_chunks, self.body_gap = head_delay, body_chunks, body_gap
        self.get_delay, self.cache_read = get_delay, cache_read
        self.connections = 0
        self.requests = []
        self.headers = []  # 요청마다 {머리 이름(소문자): 값}
        self.server = None

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.server.sockets[0].getsockname()[1]

    async def _serve(self, reader, writer):
        self.connections += 1
        number = self.connections
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                method, path, _ = line.decode().split(" ", 2)
                length = 0
                seen = {}
                while True:
                    header = await reader.readline()
                    if header in (b"\r\n", b"\n", b""):
                        break
                    name, _, value = header.decode().partition(":")
                    seen[name.strip().lower()] = value.strip()
                    if name.strip().lower() == "content-length":
                        length = int(value.strip())
                if length:
                    await reader.readexactly(length)
                self.requests.append((number, method, path.split("?")[0]))
                if method == "POST":
                    self.headers.append(seen)
                    await asyncio.sleep(self.head_delay)
                    out = {"id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
                           "content": [{"type": "text", "text": json.dumps(
                               LS.to_llm_output(I.RECOMMEND, {}, "clear"), ensure_ascii=False)}],
                           "stop_reason": "end_turn", "stop_sequence": None,
                           "usage": {"input_tokens": 100, "output_tokens": 40,
                                     "cache_read_input_tokens": self.cache_read, "cache_creation_input_tokens": 0}}
                else:
                    await asyncio.sleep(self.get_delay)
                    out = {"id": MODEL, "type": "model", "display_name": "Haiku",
                           "created_at": "2026-10-01T00:00:00Z"}
                data = json.dumps(out).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: keep-alive\r\n"
                             b"Content-Length: %d\r\n\r\n" % len(data))
                chunks = self.body_chunks if method == "POST" else 1
                size = -(-len(data) // chunks)
                for i in range(chunks):
                    writer.write(data[i * size:(i + 1) * size])
                    await writer.drain()
                    if i < chunks - 1:
                        await asyncio.sleep(self.body_gap)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


def start_real(monkeypatch, api, **env):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    st = L.start({"LLM_ENABLED": "true", "ANTHROPIC_API_KEY": FAKE_KEY, "LLM_MODEL": MODEL, **env})
    assert st.enabled
    return st


def lines_of(caplog, head):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith(head)]


@needs_sdk
def test_real_sdk_slow_model_is_cut_while_waiting_for_response(monkeypatch, caplog):
    """응답 머리가 늦으면(모델이 답을 만드는 시간) SDK 읽기 제한이 끊고 단계는 응답 대기다. 연결은 다시 썼다."""
    async def main():
        async with LocalApi() as api:
            start_real(monkeypatch, api, LLM_SDK_TIMEOUT_S="0.3", LLM_CALL_TIMEOUT_S="1.0")
            first = await L.understand_llm(SECRET, ctx())
            api.head_delay = 0.8
            second = await L.understand_llm(SECRET, ctx())
            await L.stop()
            return api, first, second
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        api, first, second = asyncio.run(main())
    assert first.llm.get("failure") is None and second.llm["failure"] == "llm_timeout"
    ok_line = lines_of(caplog, "LLM 호출 성공")[0]
    assert ", 단계 응답 받은 뒤, " in ok_line and "새 연결" in ok_line
    line = lines_of(caplog, "LLM 호출 실패")[0]
    assert "끊은 제한 SDK 읽기" in line and ", 단계 응답 대기, " in line and ", 연결 재사용, " in line
    assert "응답 대기 3" in line  # 약 300 ms에서 끊겼다
    text = " ".join(r.getMessage() for r in caplog.records)
    assert SECRET not in text and FAKE_KEY not in text and "127.0.0.1" not in text


@needs_sdk
def test_real_sdk_slow_body_is_cut_by_total_limit(monkeypatch, caplog):
    """본문이 조금씩 계속 오면 SDK 읽기 제한은 끊지 못하고 호출 전체 제한이 끊는다(단계 본문 받기)."""
    async def main():
        async with LocalApi(body_chunks=8, body_gap=0.15) as api:
            start_real(monkeypatch, api, LLM_SDK_TIMEOUT_S="0.3", LLM_CALL_TIMEOUT_S="0.6")
            got = await L.understand_llm(SECRET, ctx())
            await L.stop()
            return got
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        got = asyncio.run(main())
    assert got.llm["failure"] == "llm_timeout"
    line = lines_of(caplog, "LLM 호출 실패")[0]
    assert "끊은 제한 호출 전체" in line and ", 단계 본문 받기, " in line


@needs_sdk
def test_real_sdk_success_reports_cache_read(monkeypatch, caplog):
    async def main():
        async with LocalApi(cache_read=3120) as api:
            start_real(monkeypatch, api)
            got = await L.understand_llm(SECRET, ctx())
            await L.stop()
            return got
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        got = asyncio.run(main())
    assert got.llm.get("failure") is None
    line = lines_of(caplog, "LLM 호출 성공")[0]
    assert "캐시 읽음 3120" in line and "응답 대기 " in line and "제한 SDK 1.50·연결 0.50·전체 1.70초" in line


@needs_sdk
def test_real_sdk_blocked_loop_shows_in_lag(monkeypatch, caplog):
    """API는 제때 답했는데 서버의 이벤트 루프가 다른 동기 작업으로 막히면 루프 지연이 그만큼 찍힌다."""
    async def blocker():
        await asyncio.sleep(0.02)
        time.sleep(0.4)

    async def main():
        async with LocalApi(head_delay=0.05) as api:
            start_real(monkeypatch, api, LLM_SDK_TIMEOUT_S="2", LLM_CALL_TIMEOUT_S="2")
            task = asyncio.create_task(blocker())
            got = await L.understand_llm(SECRET, ctx())
            await task
            await L.stop()
            return got
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        asyncio.run(main())
    line = (lines_of(caplog, "LLM 호출 성공") + lines_of(caplog, "LLM 호출 실패"))[0]
    lag = int(line.split("루프 지연 최대 ")[1].split(" ms")[0])
    assert lag >= 300


@needs_sdk
def test_real_sdk_turn_during_keepwarm_ping_opens_another_connection(monkeypatch, caplog):
    """데우기(GET /v1/models)가 연결을 쓰는 동안 온 턴은 그 연결을 기다리지 않고 새 연결을 맺는다(연결 풀 공유)."""
    async def main():
        async with LocalApi(get_delay=3.0) as api:
            start_real(monkeypatch, api)
            await L.understand_llm(SECRET, ctx())  # 연결 1개를 만든다
            ping = asyncio.create_task(L.keep_warm_once())
            until = time.monotonic() + 30
            while not any(r[1] == "GET" for r in api.requests):  # 데우기가 그 연결을 쓰는 중(서버가 받았다)
                assert time.monotonic() < until
                await asyncio.sleep(0.01)
            started = time.monotonic()
            got = await L.understand_llm(SECRET, ctx())
            took = time.monotonic() - started
            await ping
            await L.stop()
            return api, got, took
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        api, got, took = asyncio.run(main())
    assert got.llm.get("failure") is None and took < 1.5  # 데우기(3초)를 기다리지 않았다
    assert api.connections == 2
    assert [m for m in lines_of(caplog, "LLM 새 연결") if "turn #2" in m]


@needs_sdk
def test_real_sdk_concurrent_turns_each_open_a_connection(monkeypatch, caplog):
    """동시에 온 턴 n개는 쉬는 연결이 1개뿐이면 n−1개가 새 연결을 맺는다(HTTP/1.1은 연결 하나에 요청 하나)."""
    async def main():
        async with LocalApi(head_delay=0.1) as api:
            start_real(monkeypatch, api)
            await L.understand_llm(SECRET, ctx())
            results = await asyncio.gather(*[L.understand_llm(SECRET, ctx()) for _ in range(4)])
            await L.stop()
            return api, results
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        api, results = asyncio.run(main())
    assert all(r.llm.get("failure") is None for r in results)
    assert api.connections == 4 and L.state().new_connections == 4


@needs_sdk
@pytest.mark.parametrize("setting, sent", [(None, True), ("omit", False), ("send", True)])
def test_real_sdk_timeout_headers_switch(monkeypatch, caplog, setting, sent):
    """SDK는 제한 시간을 x-stainless-timeout·x-stainless-read-timeout 머리로 API에 알린다(서버 1.5, 평가 10).
    LLM_TIMEOUT_HEADERS=omit이면 턴·예열 호출에서 이 두 머리를 빼고 보낸다(실험 스위치, 기본은 보냄)."""
    env = {} if setting is None else {"LLM_TIMEOUT_HEADERS": setting}

    async def main():
        async with LocalApi() as api:
            start_real(monkeypatch, api, **env)
            await L.warm_up()
            got = await L.understand_llm(SECRET, ctx())
            await L.stop()
            return api, got
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        api, got = asyncio.run(main())
    assert got.llm.get("failure") is None and len(api.headers) == 2
    for seen in api.headers:
        assert ("x-stainless-timeout" in seen) is sent and ("x-stainless-read-timeout" in seen) is sent
        assert "anthropic-version" in seen  # 다른 머리는 그대로
    if sent:
        # with_options(timeout=...)로 준 제한은 x-stainless-read-timeout에 실린다(x-stainless-timeout은 요청 단위 값이라 비어 있다)
        assert api.headers[1]["x-stainless-read-timeout"] == "1.5"
    assert any("요청 머리의 제한 시간" in r.getMessage() for r in caplog.records) is (not sent)


def test_warm_up_and_turn_share_the_cache_prefix():
    """예열과 턴의 지시문(system 블록, 캐시 표시 포함)과 출력 스키마가 같다: 예열이 만든 캐시를 턴이 읽을 수 있다.
    요청마다 다른 값은 user 메시지(문맥)에만 있다."""
    from nlu.llm_prompt import build_prompt
    from nlu.llm_schema import llm_schema
    for mode in ("structured", "plain"):
        warm = build_prompt(L.WARMUP_TEXT, s.UnderstandContext(session_id="warm-up", mode="daily"), mode)
        turn = build_prompt(SECRET, s.UnderstandContext(session_id="x", mode="travel", trip_id="t"), mode)
        assert warm[0] == turn[0] and warm[0][-1]["cache_control"] == {"type": "ephemeral"}
        assert SECRET not in json.dumps(turn[0], ensure_ascii=False)
    assert json.dumps(llm_schema(), sort_keys=True) == json.dumps(llm_schema(), sort_keys=True)
