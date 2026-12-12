import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def no_stub_reply(monkeypatch):
    """stub 응답이 테스트 도중에 끼어들지 않게 미룬다. 응답을 보는 테스트는 지연을 다시 줄인다."""
    from app import main

    monkeypatch.setattr(main, "STUB_REPLY_DELAY_S", 3600)
