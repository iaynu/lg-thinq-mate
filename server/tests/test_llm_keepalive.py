"""LLM 연결 유지(공용 클라이언트·쉬는 연결 유지·데우기·종료 정리).

실제 Claude API는 부르지 않는다. 두 가지로 확인한다.
- 실제 SDK(anthropic AsyncAnthropic + httpx2 연결 풀)를 이 컴퓨터 안의 가짜 HTTP 서버(127.0.0.1)에 붙여, 서버가 받은
  TCP 연결 수로 "연결을 다시 쓰는가"를 센다(ANTHROPIC_BASE_URL을 그 서버로 돌린다. 키는 가짜).
- 데우기 실패·종료 같은 분기는 가짜 클라이언트로 본다.
"""

import asyncio
import json
import logging
import sys
import time
from datetime import date
from types import SimpleNamespace

import pytest

from nlu import llm as L
from nlu import llm_schema as LS
import schemas as s

I = s.IntentType
SECRET = "비밀발화문장XYZ 어디든 데려가 줘"
FAKE_KEY = "sk-ant-fake-key-never-logged"
MODEL = "claude-haiku-5-5"

anthropic = pytest.importorskip("anthropic")


def ctx():
    return s.UnderstandContext(session_id="s", mode="travel", trip_id="t1")


# --- 이 컴퓨터 안의 가짜 Messages API ---------------------------------------------------------


class LocalApi:
    """HTTP/1.1 keep-alive 서버. 연결마다 몇 번째인지, 받은 요청(메서드·경로·본문 크기), 닫힌 연결 수를 센다."""

    def __init__(self):
        self.connections = 0
        self.closed = 0
        self.requests = []
        self.bodies = []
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
                while True:
                    header = await reader.readline()
                    if header in (b"\r\n", b"\n", b""):
                        break
                    name, _, value = header.decode().partition(":")
                    if name.strip().lower() == "content-length":
                        length = int(value.strip())
                body = await reader.readexactly(length) if length else b""
                self.requests.append((number, method, path.split("?")[0]))
                self.bodies.append(body)
                if method == "POST" and path.startswith("/v1/messages"):
                    out = {"id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
                           "content": [{"type": "text",
                                        "text": json.dumps(LS.to_llm_output(I.RECOMMEND, {}, "clear"),
                                                           ensure_ascii=False)}],
                           "stop_reason": "end_turn", "stop_sequence": None,
                           "usage": {"input_tokens": 1000, "output_tokens": 40}}
                else:
                    out = {"id": MODEL, "type": "model", "display_name": "Haiku",
                           "created_at": "2026-10-01T00:00:00Z"}
                data = json.dumps(out).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: keep-alive\r\n"
                             b"Content-Length: %d\r\n\r\n%s" % (len(data), data))
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.closed += 1
            writer.close()


def start_real(monkeypatch, api, **env):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    st = L.start({"LLM_ENABLED": "true", "ANTHROPIC_API_KEY": FAKE_KEY, "LLM_MODEL": MODEL, **env})
    assert st.enabled and st.keepalive_s is not None  # 실제 SDK에는 DefaultAsyncHttpxClient가 있다
    return st


async def turn():
    got = await L.understand_llm(SECRET, ctx())
    assert got.llm.get("failure") is None, got.llm
    return got


def new_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("LLM 새 연결")]


# --- 1. 공용 클라이언트: 호출 사이에 연결을 다시 쓴다 ------------------------------------------------


def test_one_client_reuses_one_connection_between_calls(monkeypatch, caplog):
    async def main():
        async with LocalApi() as api:
            st = start_real(monkeypatch, api)
            client = st.client
            with caplog.at_level(logging.INFO, logger="nlu.llm"):
                for _ in range(3):
                    await turn()
                    await asyncio.sleep(0.2)
            assert st.client is client  # 호출마다 새 클라이언트를 만들지 않는다(with_options 복사본도 같은 풀)
            await L.stop()
            return api, st
    api, st = asyncio.run(main())
    assert api.connections == 1 and [r[1:] for r in api.requests] == [("POST", "/v1/messages")] * 3
    assert st.new_connections == 1 and st.calls["turn"] == 3
    lines = new_lines(caplog)
    assert len(lines) == 1 and lines[0].startswith("LLM 새 연결: 호출 #1(turn #1), 연결 맺기 ")
    reused = [r.getMessage() for r in caplog.records if r.getMessage().startswith("LLM 연결 재사용")]
    assert reused == ["LLM 연결 재사용: 호출 #2(turn #2)", "LLM 연결 재사용: 호출 #3(turn #3)"]
    text = " ".join(r.getMessage() for r in caplog.records)
    assert SECRET not in text and FAKE_KEY not in text and "127.0.0.1" not in text


def test_idle_connection_outlives_httpx_default_five_seconds(monkeypatch, caplog):
    """httpx 기본(keepalive_expiry 5초)이면 5초 넘게 쉰 연결을 닫고 다음 호출이 새로 맺는다. 지금은 KEEPALIVE_S 동안 둔다."""
    async def main():
        async with LocalApi() as api:
            st = start_real(monkeypatch, api)
            assert st.keepalive_s == L.KEEPALIVE_S
            await turn()
            await asyncio.sleep(5.5)
            await turn()
            await L.stop()
            return api, st
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        api, st = asyncio.run(main())
    assert api.connections == 1 and st.new_connections == 1
    assert len(new_lines(caplog)) == 1


@pytest.mark.parametrize("keepalive, connections", [("0.2", 2), ("30", 1)])
def test_keepalive_setting_decides_when_idle_connection_closes(monkeypatch, keepalive, connections):
    async def main():
        async with LocalApi() as api:
            st = start_real(monkeypatch, api, LLM_KEEPALIVE_S=keepalive)
            await turn()
            await asyncio.sleep(0.6)
            await turn()
            await L.stop()
            return api, st
    api, st = asyncio.run(main())
    assert api.connections == connections and st.new_connections == connections


# --- 2. 데우기: 쉬는 동안 같은 연결로 무료 조회를 한다 ------------------------------------------------


def test_keep_warm_pings_on_same_connection_without_cost_or_utterance(monkeypatch, caplog):
    """부하에 흔들리지 않게: 연결 유지(1초)는 데우기 간격(0.2초)의 다섯 배라 루프가 0.8초 늦어도 연결이 살아 있고,
    데우기 루프는 데우기 하나가 끝난 바로 뒤(다음 간격을 쉬는 중)에 멈춘다. 그래서 보낸 도중 끊긴 데우기가 없어
    센 호출 수와 서버가 받은 조회 수가 정확히 같다."""
    monkeypatch.setattr(L, "KEEPWARM_MIN_S", 0.05)
    finished, signal = [], {}
    real_once = L.keep_warm_once

    async def keep_warm_once():
        got = await real_once()
        finished.append(got)
        signal["done"].set()
        return got
    monkeypatch.setattr(L, "keep_warm_once", keep_warm_once)

    async def main():
        signal["done"] = asyncio.Event()
        async with LocalApi() as api:
            st = start_real(monkeypatch, api, LLM_KEEPWARM="1", LLM_KEEPWARM_S="0.2", LLM_KEEPALIVE_S="1")
            assert st.keepwarm_s == pytest.approx(0.2)
            task = L.start_keep_warm()
            assert task is not None
            await turn()
            spent, rested = st.spent_today, time.monotonic()
            # 연결 유지(1초)보다 길게 쉰다: 데우기가 없으면 닫혔을 연결. 느린 컴퓨터에서도 세 번은 데울 때까지 기다린다
            while time.monotonic() - rested < 1.5 or len(finished) < 3:
                assert time.monotonic() - rested < 30, finished
                await asyncio.sleep(0.05)
            signal["done"].clear()
            await signal["done"].wait()  # 데우기 하나가 막 끝났다: 루프는 다음 간격을 쉬는 중이다
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert st.spent_today == spent  # 데우기는 토큰을 쓰지 않아 예산에 더하지 않는다
            await turn()
            await L.stop()
            return api, st
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        api, st = asyncio.run(main())
    pings = [r for r in api.requests if r[1] == "GET"]
    assert len(pings) >= 4 and all(r[2] == "/v1/models/" + MODEL for r in pings)
    assert finished == [None] * len(pings)  # 데우기는 모두 성공했고, 서버가 받은 것만큼 끝났다
    assert all(body == b"" for (_, method, _), body in zip(api.requests, api.bodies) if method == "GET")
    assert api.connections == 1 and st.new_connections == 1  # 두 번째 턴도 처음 연결을 쓴다
    assert st.calls["keepwarm"] == len(pings) and st.calls["turn"] == 2
    assert len(new_lines(caplog)) == 1


def test_keep_warm_waits_while_turns_keep_coming(monkeypatch):
    """턴이 interval보다 자주 오면 데우지 않는다(턴 호출이 이미 연결을 데운다). 턴이 이어진 시간은 interval의 두 배를
    넘고(턴이 데우기를 미루지 않으면 데웠을 시간), 턴 사이(0.15초)는 interval(1초)보다 훨씬 짧아 부하로 늦어져도 같다."""
    monkeypatch.setattr(L, "KEEPWARM_MIN_S", 0.05)

    async def main():
        async with LocalApi() as api:
            st = start_real(monkeypatch, api, LLM_KEEPWARM="1", LLM_KEEPWARM_S="1")
            assert st.keepwarm_s == pytest.approx(1.0)
            L.start_keep_warm()
            started = time.monotonic()
            while time.monotonic() - started < 2.2:
                await turn()
                await asyncio.sleep(0.15)
            await L.stop()
            return api
    api = asyncio.run(main())
    assert [r for r in api.requests if r[1] == "GET"] == []


# --- 3. 종료 때 정리 -------------------------------------------------------------------------------


def test_stop_closes_connection_and_background_tasks(monkeypatch):
    monkeypatch.setattr(L, "KEEPWARM_MIN_S", 0.05)

    async def main():
        async with LocalApi() as api:
            st = start_real(monkeypatch, api, LLM_KEEPWARM="1", LLM_KEEPWARM_S="0.2")
            tasks = [L.start_warm_up(), L.start_keep_warm()]
            await turn()
            await L.stop()
            until = time.monotonic() + 10
            while time.monotonic() < until:  # 서버 쪽이 닫힘(EOF)을 볼 때까지
                if api.closed == api.connections:
                    break
                await asyncio.sleep(0.02)
            return api, st, tasks
    api, st, tasks = asyncio.run(main())
    assert api.connections >= 1 and api.closed == api.connections
    assert all(task.done() for task in tasks) and st.tasks == []
    assert st.client is None and st.enabled is False
    assert isinstance(asyncio.run(L.understand_llm(SECRET, ctx())), s.Intent)  # 닫은 뒤에는 부르지 않는다(되묻기)


# --- 4. 데우기 실패는 버린다 (가짜 클라이언트) -------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status_code):
        super().__init__("api error %d" % status_code)
        self.status_code = status_code


class APITimeoutError(Exception):
    pass


class FakeModels:
    def __init__(self, owner):
        self.owner = owner

    async def retrieve(self, model_id, **kw):
        self.owner.pings.append(model_id)
        if self.owner.ping_delay:
            await asyncio.sleep(self.owner.ping_delay)
        result = self.owner.ping_results.pop(0) if self.owner.ping_results else None
        if isinstance(result, BaseException):
            raise result
        return SimpleNamespace(id=model_id)


class FakeClient:
    def __init__(self, *ping_results, ping_delay=0.0):
        self.ping_results = list(ping_results)
        self.ping_delay = ping_delay
        self.pings = []
        self.calls = []
        self.options = []
        self.closed = 0
        self.messages = self
        self.models = FakeModels(self)

    def with_options(self, **kw):
        self.options.append(kw)
        return self

    async def create(self, **kw):
        self.calls.append(kw)
        await asyncio.sleep(0.01)
        return SimpleNamespace(content=[SimpleNamespace(
            type="text", text=json.dumps(LS.to_llm_output(I.RECOMMEND, {}, "clear"), ensure_ascii=False))],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1000, output_tokens=40, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))

    async def close(self):
        self.closed += 1


def install(client, **kw):
    kw.setdefault("today", lambda: date(2026, 12, 15))
    return L.install(enabled=True, client=client, model=MODEL, **kw)


@pytest.mark.parametrize("error", [ApiError(500), ApiError(529), ApiError(429), ApiError(400), ApiError(401),
                                   APITimeoutError(), RuntimeError("x")])
def test_keep_warm_failure_is_ignored(error, caplog):
    fake = FakeClient(error, error, None)
    st = install(fake)
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        first = asyncio.run(L.keep_warm_once())
        second = asyncio.run(L.keep_warm_once())
        assert asyncio.run(L.keep_warm_once()) is None
    assert first == second == L.classify_error(error)
    # 연속 실패·연속 400·쉬기·멈춤·예산 어느 것에도 세지 않는다
    assert st.failures_in_row == 0 and st.bad_requests_in_row == 0 and st.paused_until == 0.0
    assert st.stopped is None and st.spent_today == 0.0
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 2 and lines[0].startswith("LLM 데우기 실패: ") and lines[1] == "LLM 데우기 다시 됨"
    got = asyncio.run(L.understand_llm(SECRET, ctx()))  # 턴 호출은 그대로 된다
    assert got.llm.get("failure") is None and len(fake.calls) == 1


def test_keep_warm_skipped_when_blocked():
    fake = FakeClient()
    st = install(fake)
    st.stopped = "llm_auth"
    assert asyncio.run(L.keep_warm_once()) == "llm_auth"
    st.stopped, st.spent_today, st.day = None, 99.0, date(2026, 12, 15)
    assert asyncio.run(L.keep_warm_once()) == "llm_budget"
    assert fake.pings == []
    L.install()
    assert asyncio.run(L.keep_warm_once()) == "llm_disabled"


def test_keep_warm_uses_short_own_limits_and_no_retry():
    fake = FakeClient()
    install(fake, make_timeout=lambda total, connect: (total, connect))
    assert asyncio.run(L.keep_warm_once()) is None
    assert fake.options == [{"timeout": (L.KEEPWARM_TIMEOUT_S, L.KEEPWARM_CONNECT_S), "max_retries": 0}]
    assert fake.pings == [MODEL]


def test_turn_during_slow_ping_is_not_delayed_or_changed():
    """데우기가 걸려 있는 동안 온 턴도 그대로 끝난다(데우기는 턴을 기다리게 하지 않는다). 데우기(3초)와 턴의 한도(1.5초)
    사이를 넓게 둬서 부하로 턴이 늦어져도 같은 결과다: 턴이 데우기를 기다렸다면 3초를 넘는다."""
    fake = FakeClient(ping_delay=3.0)
    install(fake)

    async def main():
        ping = asyncio.create_task(L.keep_warm_once())
        await asyncio.sleep(0.05)
        assert fake.pings == [MODEL]  # 데우기가 나가 있다
        started = time.monotonic()
        got = await L.understand_llm(SECRET, ctx())
        took = time.monotonic() - started
        assert not ping.done()
        await ping
        return got, took
    got, took = asyncio.run(main())
    assert got.llm.get("failure") is None and took < 1.5


def test_keep_warm_loop_survives_failures(monkeypatch):
    monkeypatch.setattr(L, "KEEPWARM_MIN_S", 0.05)
    fake = FakeClient(ApiError(500), APITimeoutError(), RuntimeError("x"))
    install(fake, keepwarm_s=0.05)

    async def main():
        task = L.start_keep_warm()
        until = time.monotonic() + 30
        while len(fake.pings) < 4 and time.monotonic() < until:  # 느린 컴퓨터에서도 네 번 데울 때까지
            await asyncio.sleep(0.05)
        alive = not task.done()
        await L.stop()
        return alive, task
    alive, task = asyncio.run(main())
    assert alive and task.cancelled() and len(fake.pings) >= 4  # 실패 세 번 뒤에도 계속 데운다
    assert fake.closed == 1


def test_keep_warm_off_by_default():
    install(FakeClient())
    assert L.state().keepwarm_s is None

    async def main():
        return L.start_keep_warm()
    assert asyncio.run(main()) is None


# --- 5. start(): 설정 읽기 ------------------------------------------------------------------------


def fake_sdk(made, http):
    class AsyncAnthropic:
        def __init__(self, **kw):
            made.append(kw)

    def default_http(**kw):
        http.append(kw)
        return SimpleNamespace(kind="http", kw=kw)
    return SimpleNamespace(AsyncAnthropic=AsyncAnthropic, DefaultAsyncHttpxClient=default_http,
                           Timeout=lambda total, connect: (total, connect))


@pytest.mark.parametrize("env, keepalive, keepwarm", [
    ({}, 120.0, None),
    ({"LLM_KEEPALIVE_S": "300"}, 300.0, None),
    ({"LLM_KEEPALIVE_S": "abc"}, 120.0, None),
    ({"LLM_KEEPALIVE_S": "-1"}, 120.0, None),
    ({"LLM_KEEPALIVE_S": "inf"}, 120.0, None),
    ({"LLM_KEEPWARM": "0", "LLM_KEEPWARM_S": "10"}, 120.0, None),
    ({"LLM_KEEPWARM": "1"}, 120.0, 20.0),
    ({"LLM_KEEPWARM": "true", "LLM_KEEPWARM_S": "45"}, 120.0, 45.0),
    ({"LLM_KEEPWARM": "1", "LLM_KEEPWARM_S": "100"}, 120.0, 60.0),   # 연결 유지의 절반까지
    ({"LLM_KEEPWARM": "1", "LLM_KEEPWARM_S": "0.01"}, 120.0, 1.0),   # 너무 자주 부르지 않는다
])
def test_start_reads_keepalive_settings(monkeypatch, caplog, env, keepalive, keepwarm):
    made, http = [], []
    monkeypatch.setitem(sys.modules, "anthropic", fake_sdk(made, http))
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        st = L.start({"LLM_ENABLED": "1", "ANTHROPIC_API_KEY": FAKE_KEY, **env})
    assert st.keepalive_s == keepalive and st.keepwarm_s == keepwarm
    assert len(made) == 1 and made[0]["http_client"].kind == "http"  # 클라이언트 하나, 키는 넘기지 않는다
    limits = http[0]["limits"]
    assert limits.keepalive_expiry == keepalive and limits.max_connections == 1000
    assert http[0]["event_hooks"] == {"request": [L._on_request]}
    assert caplog.records[-1].getMessage() == "LLM 연결 유지 %.0f초, 데우기 %s" % (
        keepalive, "꺼짐" if keepwarm is None else "%.0f초마다" % keepwarm)
    assert FAKE_KEY not in " ".join(r.getMessage() for r in caplog.records)


def test_start_off_keeps_no_client():
    st = L.start({"LLM_KEEPWARM": "1"})
    assert st.enabled is False and st.client is None

    async def main():
        return L.start_keep_warm()
    assert asyncio.run(main()) is None


# --- 6. 서버 시작·종료와 상태 ----------------------------------------------------------------------


def test_server_lifespan_starts_keep_warm_and_closes_client(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(L, "KEEPWARM_MIN_S", 0.05)
    fake = FakeClient()
    monkeypatch.setattr(L, "start", lambda env=None: install(fake, keepwarm_s=0.05))
    with TestClient(main.app) as client:
        until = time.monotonic() + 30
        while not (fake.calls and fake.pings) and time.monotonic() < until:  # 예열 한 번과 데우기 한 번까지
            time.sleep(0.05)
        llm = client.get("/v1/metrics/summary").json()["metrics"]["llm"]
        tasks = list(L.state().tasks)
    assert len(fake.calls) == 1 and len(fake.pings) >= 1  # 예열 한 번, 쉬는 동안 데우기
    assert llm["keepwarm"] is True and llm["calls"] >= 2 and llm["new_connections"] == 0
    assert fake.closed == 1 and all(task.done() for task in tasks)
    assert L.state().client is None


def test_status_counts_calls_and_new_connections():
    st = install(FakeClient())
    asyncio.run(L.understand_llm(SECRET, ctx()))
    asyncio.run(L.keep_warm_once())
    got = L.status()
    assert got["calls"] == 2 and got["new_connections"] == 0 and got["keepwarm"] is False
    assert st.calls == {"turn": 1, "warm_up": 0, "keepwarm": 1}
