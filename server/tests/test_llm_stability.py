"""LLM 속도·안정성(작업 D): 시간 초과·예외·연속 실패 뒤 되묻기로 가기, 쉬기, 호출 시간 집계·로그 필드, LLM 꺼짐 불변.

실제 Claude API·키·서버 기동은 없다. 가짜 클라이언트(test_llm_core.FakeClient)와 가짜 시계만 쓴다.
"""

import asyncio
import logging

import pytest

import schemas as s
from nlu import llm as L
from test_llm_core import (APIConnectionError, APITimeoutError, ApiError, Clock, FakeClient, SECRET, call, ctx, install,
                           ok)

I = s.IntentType


@pytest.fixture(autouse=True)
def fresh_state():
    level, propagate = L.log.level, L.log.propagate
    L.install()
    yield
    L.install()
    L.log.setLevel(level)
    L.log.propagate = propagate


class Slow(FakeClient):
    """호출마다 가짜 시계를 정해진 만큼 앞으로 보낸다(걸린 시간 ms를 정한다)."""

    def __init__(self, clock, *steps):
        super().__init__(*[r for _, r in steps])
        self.clock, self.steps = clock, [t for t, _ in steps]

    async def create(self, **kw):
        n = len(self.calls)
        self.clock.now += self.steps[min(n, len(self.steps) - 1)]
        return await super().create(**kw)


def test_timeout_and_exception_fall_back_to_unknown_without_raising():
    clock = Clock()
    install(FakeClient(APITimeoutError(), APIConnectionError(), ApiError(500), ApiError(529), ok(I.END_TRIP)),
            monotonic=clock)
    got = [call().llm["failure"] for _ in range(4)]
    assert got == ["llm_timeout", "llm_connection", "llm_server_error", "llm_overloaded"]
    out = call()
    assert out.intent.type == I.END_TRIP  # 쉬기 전(연속 5번 미만)이라 다음 호출은 정상으로 돈다
    # 실패한 호출은 의도 UNKNOWN(되묻기)이다: 실행할 것이 없다
    clock2 = Clock()
    install(FakeClient(APITimeoutError()), monotonic=clock2)
    assert call().intent.type == I.UNKNOWN


def test_five_timeouts_in_row_pause_then_resume_and_count():
    clock = Clock()
    fake = FakeClient(*[APITimeoutError() for _ in range(5)], ok(I.END_TRIP))
    install(fake, monotonic=clock)
    for _ in range(5):
        assert call().llm["failure"] == "llm_timeout"
    st = L.state()
    assert st.pauses_total == 1 and st.timeouts_total == 5
    paused = call()
    assert paused.llm["failure"] == "llm_paused" and len(fake.calls) == 5  # 쉬는 동안은 부르지 않는다
    assert L.status()["paused"] is True and L.status()["timeouts_total"] == 5
    clock.now += L.PAUSE_S + 1
    assert call().intent.type == I.END_TRIP
    assert L.state().failures_in_row == 0


def test_success_resets_failure_streak():
    clock = Clock()
    install(FakeClient(*([APITimeoutError()] * 4), ok(I.END_TRIP), *([APITimeoutError()] * 4), ok(I.END_TRIP)),
            monotonic=clock)
    for _ in range(10):
        call()
    assert L.state().pauses_total == 0 and L.state().timeouts_total == 8


def test_judge_window_median_and_timeouts():
    clock = Clock()
    steps = [(0.5, ok(I.END_TRIP)) for _ in range(29)] + [(1.9, APITimeoutError())]
    install(Slow(clock, *steps), monotonic=clock)
    for _ in steps:
        call()
    got = L.status()
    assert got["judge_calls"] == 30 and got["judge_median_ms"] == 500 and got["judge_timeouts"] == 1
    assert got["judge_ok"] is True  # 중앙값 1200ms 이하, 시간 초과 1번 이하


def test_judge_fails_on_two_timeouts_or_slow_median():
    clock = Clock()
    steps = [(0.5, ok(I.END_TRIP)) for _ in range(28)] + [(1.9, APITimeoutError()), (1.9, APITimeoutError())]
    install(Slow(clock, *steps), monotonic=clock)
    for _ in steps:
        call()
    assert L.status()["judge_timeouts"] == 2 and L.status()["judge_ok"] is False
    clock2 = Clock()
    slow = [(1.5, ok(I.END_TRIP)) for _ in range(5)]
    install(Slow(clock2, *slow), monotonic=clock2)
    for _ in slow:
        call()
    got = L.status()
    assert got["judge_median_ms"] == 1500 and got["judge_ok"] is False


def test_judge_is_none_before_any_call():
    install(FakeClient(ok(I.END_TRIP)))
    got = L.status()
    assert (got["judge_calls"], got["judge_median_ms"], got["judge_timeouts"], got["judge_ok"]) == (0, None, None, None)
    assert got["turn_calls_total"] == 0 and got["timeouts_total"] == 0 and got["pauses_total"] == 0


def test_summary_line_every_ten_calls_has_numbers_only(caplog):
    clock = Clock()
    install(FakeClient(*([ok(I.END_TRIP)] * 9), APITimeoutError()), monotonic=clock)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        for _ in range(10):
            call(SECRET)
    lines = [r.getMessage() for r in caplog.records if "LLM 집계" in r.getMessage()]
    assert len(lines) == 1
    line = lines[0]
    assert "누적 10번" in line and "시간 초과 1번" in line and "통과" in line
    assert SECRET not in line and "비밀발화" not in line


def test_logs_never_contain_text_or_key(caplog):
    clock = Clock()
    install(FakeClient(APITimeoutError(), ApiError(500), ok(I.END_TRIP)), monotonic=clock)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        for _ in range(3):
            call(SECRET)
    text = " ".join(r.getMessage() for r in caplog.records)
    assert SECRET not in text and "비밀발화" not in text and "sk-" not in text


def test_pause_is_logged_once(caplog):
    clock = Clock()
    install(FakeClient(*[APITimeoutError() for _ in range(6)]), monotonic=clock)
    with caplog.at_level(logging.WARNING, logger="nlu.llm"):
        for _ in range(6):
            call()
    pauses = [r.getMessage() for r in caplog.records if "쉰다" in r.getMessage()]
    assert len(pauses) == 1 and "연속 5번" in pauses[0]


def test_rate_limit_counts_as_pause():
    clock = Clock()
    install(FakeClient(ApiError(429)), monotonic=clock)
    call()
    assert L.state().pauses_total == 1 and L.state().failures_total == 1


def test_disabled_llm_is_unchanged():
    L.install()  # 꺼짐
    out = asyncio.run(L.understand_llm(SECRET, ctx()))
    assert out.type == I.UNKNOWN and out.source == "fallback"  # 예전과 같은 되묻기 의도 그대로
    st = L.state()
    assert st.turn_calls_total == 0 and len(st.latencies) == 0 and len(st.outcomes) == 0
    got = L.status()
    assert got["enabled"] is False and got["judge_ok"] is None
