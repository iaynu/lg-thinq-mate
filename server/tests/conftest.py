import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_configure(config):
    config.addinivalue_line("markers", "pipeline: POST /v1/turns가 대화 파이프라인을 실제로 시작한다")


@pytest.fixture(autouse=True)
def no_pipeline(request, monkeypatch):
    """REST로 만든 턴을 파이프라인이 바로 처리하지 않게 한다(턴 상태를 직접 다루는 테스트용).
    파이프라인까지 보는 테스트는 @pytest.mark.pipeline을 붙인다."""
    if request.node.get_closest_marker("pipeline") is None:
        from app import main

        monkeypatch.setattr(main, "start_pipeline", lambda turn_id: None)
