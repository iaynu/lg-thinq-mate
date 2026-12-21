"""스크립트가 시작 때 저장소 루트 .env를 읽는다(scripts/keyenv.py, 로더는 app/envfile.py). 외부 호출 없음.

- pregen_tts: 파일이 있으면 키를 넣는다, 파일이 없으면 없음으로 알린다, 이미 있는 환경 변수가 먼저다.
- 값은 어디에도 출력하지 않는다. 키마다 "이름: 설정됨/없음" 한 줄만.
- 테스트 중에는 conftest가 envfile.REPO_ENV를 없는 파일로 바꿔 주인의 진짜 .env가 올라오지 않는다.
"""

import os
from pathlib import Path

import pytest

from app import envfile
from scripts import keyenv, pregen_tts, stt_compare

FILE_VALUE = "sk-file-FAKEVALUE-0001"
ENV_VALUE = "sk-env-FAKEVALUE-0002"


@pytest.fixture
def no_openai_key(monkeypatch):
    """OPENAI_API_KEY를 비운다. 테스트가 os.environ에 넣은 값도 끝나면 지운다(setenv가 '없음'을 기억한다)."""
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.delenv("OPENAI_API_KEY")


def repo_env(tmp_path: Path, monkeypatch, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(envfile, "REPO_ENV", path)
    return path


def test_tests_never_see_the_real_repo_env():
    assert not Path(envfile.REPO_ENV).exists()


def test_pregen_tts_loads_the_key_from_the_repo_env(tmp_path, monkeypatch, capsys, no_openai_key):
    repo_env(tmp_path, monkeypatch, "OPENAI_API_KEY=%s\nANTHROPIC_API_KEY=\n" % FILE_VALUE)
    assert pregen_tts.main(["--out", str(tmp_path / "out")]) == 0  # --run 없음: 어림만, 호출 없음
    assert os.environ["OPENAI_API_KEY"] == FILE_VALUE
    out = capsys.readouterr()
    assert "OPENAI_API_KEY: 설정됨" in out.out
    assert FILE_VALUE not in out.out + out.err
    assert not (tmp_path / "out").exists()


def test_pregen_tts_without_repo_env_says_missing_and_calls_nothing(tmp_path, monkeypatch, capsys, no_openai_key):
    monkeypatch.setattr(envfile, "REPO_ENV", tmp_path / "absent.env")

    class NoEngine:
        def __init__(self, *args, **kwargs):
            raise AssertionError("키가 없으면 엔진을 만들지 않는다")

    monkeypatch.setattr(pregen_tts.tts_engine, "OpenAiTtsEngine", NoEngine)
    assert pregen_tts.main(["--run", "--out", str(tmp_path / "out")]) == 2
    assert "OPENAI_API_KEY" not in os.environ
    out = capsys.readouterr()
    assert "OPENAI_API_KEY: 없음" in out.out
    assert ".env" in out.err


def test_pregen_tts_keeps_an_existing_environment_variable(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", ENV_VALUE)
    repo_env(tmp_path, monkeypatch, "OPENAI_API_KEY=%s\n" % FILE_VALUE)
    assert pregen_tts.main(["--out", str(tmp_path / "out")]) == 0
    assert os.environ["OPENAI_API_KEY"] == ENV_VALUE
    out = capsys.readouterr()
    assert "OPENAI_API_KEY: 설정됨" in out.out
    assert ENV_VALUE not in out.out + out.err and FILE_VALUE not in out.out + out.err


def test_load_keys_prints_names_only_and_loads_only_known_names(tmp_path, capsys):
    path = tmp_path / ".env"
    path.write_text("OPENAI_API_KEY=%s\nLLM_ENABLED=true\n" % FILE_VALUE, encoding="utf-8")
    env = {}
    keyenv.load_keys(("OPENAI_API_KEY", "ANTHROPIC_API_KEY"), path, env)
    assert env == {"OPENAI_API_KEY": FILE_VALUE}
    assert capsys.readouterr().out.splitlines() == ["OPENAI_API_KEY: 설정됨", "ANTHROPIC_API_KEY: 없음"]


def test_stt_compare_reads_the_repo_env_into_its_own_environ(tmp_path, monkeypatch, capsys):
    repo_env(tmp_path, monkeypatch, "OPENAI_API_KEY=%s\n" % FILE_VALUE)
    env = {}
    code = stt_compare.main(["--audio-dir", str(tmp_path), "--refs", str(tmp_path / "refs.csv"), "--model-b", "m",
                             "--dry-run"], env=env)
    assert env.get("OPENAI_API_KEY") == FILE_VALUE
    out = capsys.readouterr()
    assert "OPENAI_API_KEY: 설정됨" in out.out and FILE_VALUE not in out.out + out.err
    assert code in (0, 2)  # 입력 검사 결과와 무관하게 호출은 없다(--dry-run)

