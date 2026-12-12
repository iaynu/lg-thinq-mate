"""MetricEvent: t_first_response는 응답이 시작되는 시각이고, source는 실제 STUB_MODE를 따른다."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock, main
from app.main import app
from app.metrics import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean():
    store.clear()


def test_first_response_is_when_response_starts(monkeypatch):
    ticks = {"n": 0}

    def fake_now():
        ticks["n"] += 1
        return datetime(2026, 1, 1) + timedelta(seconds=ticks["n"])

    monkeypatch.setattr(clock, "now", fake_now)
    # 핸들러가 시각을 두 번 읽어 처리 시간이 흐른 것처럼 만든다.
    real_all = store.all

    def slow_all():
        fake_now()
        fake_now()
        return real_all()

    monkeypatch.setattr(store, "all", slow_all)
    arrived = ticks["n"]
    assert client.get("/v1/metrics/events").status_code == 200
    monkeypatch.undo()
    event = real_all()[-1]
    first = (event.t_first_response - datetime(2026, 1, 1)).total_seconds()
    assert first > arrived + 2  # 도착 시각이 아니라 핸들러 뒤의 응답 시작
    assert event.t_result > event.t_first_response


@pytest.mark.parametrize("mode,source", [(None, "mixed"), ("1", "stub"), ("0", "real"), ("m4,m5", "mixed")])
def test_source_follows_stub_mode(monkeypatch, mode, source):
    if mode is None:
        monkeypatch.delenv("STUB_MODE", raising=False)
        client.get("/v1/memory")
    else:
        monkeypatch.setenv("STUB_MODE", mode)
        # 진짜 M5가 아직 없어 시각을 읽는 요청은 실패하지만, 기록 쪽 source만 본다.
        from app.middleware import _source
        assert _source() == source
        return
    assert store.all()[-1].payload["source"] == source
