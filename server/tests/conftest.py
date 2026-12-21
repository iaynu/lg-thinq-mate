import http.client
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_configure(config):
    config.addinivalue_line("markers", "pipeline: POST /v1/turns가 대화 파이프라인을 실제로 시작한다")
    config.addinivalue_line("markers", "default_stub_mode: STUB_MODE를 비운 기본 설정으로 돈다")


@pytest.fixture(autouse=True)
def no_real_llm(monkeypatch):
    """셸에 진짜 OPENAI_API_KEY가 있어도 테스트는 실제 API를 부르지 않는다. 키가 필요한 테스트는 가짜 키를 직접 넣는다.
    그래도 http.client로 HTTPS 연결이 나가면 막고 실패시킨다(M2가 예외를 삼켜 되묻기로 바꾸므로 끝날 때 확인한다)."""
    attempts = []

    def blocked(connection):
        attempts.append(connection.host)
        raise OSError("테스트에서 외부 연결은 막혀 있다")

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("STT_ENGINE", raising=False)  # 서버 STT는 테스트가 직접 켠다(기본은 꺼짐)
    monkeypatch.delenv("TRAVEL_FIXTURE", raising=False)  # 셸에서 고른 지역 파일이 테스트에 섞이지 않게
    monkeypatch.delenv("TTS_PREGEN_DIR", raising=False)  # 셸의 미리 만든 소리 폴더가 테스트에 올라오지 않게
    monkeypatch.delenv("TTS_PREGEN_TEXTS", raising=False)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", blocked)
    from app import envfile  # 스크립트가 읽는 저장소 루트 .env(주인의 진짜 키)가 테스트에 올라오지 않게
    monkeypatch.setattr(envfile, "REPO_ENV", Path(__file__).resolve().parent / "no-such-repo.env")
    yield
    assert attempts == [], "테스트가 실제 API에 연결하려 했다"


@pytest.fixture(autouse=True)
def all_stub_mode(request, monkeypatch):
    """기존 테스트는 stub M2를 전제로 한다. 기본값(진짜 M2)을 보는 테스트는 @pytest.mark.default_stub_mode를
    붙이거나 STUB_MODE를 직접 바꾼다."""
    if request.node.get_closest_marker("default_stub_mode") is None:
        monkeypatch.setenv("STUB_MODE", "1")


@pytest.fixture(autouse=True)
def no_pipeline(request, monkeypatch):
    """REST로 만든 턴을 파이프라인이 바로 처리하지 않게 한다(턴 상태를 직접 다루는 테스트용).
    파이프라인까지 보는 테스트는 @pytest.mark.pipeline을 붙인다."""
    if request.node.get_closest_marker("pipeline") is None:
        from app import main

        monkeypatch.setattr(main, "start_pipeline", lambda turn_id: None)
