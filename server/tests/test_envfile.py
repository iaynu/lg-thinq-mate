"""저장소 루트 .env 키 로더(app/envfile.py): 줄 규칙, 우선순위(이미 있는 환경 변수가 먼저), 빈 값, 키 이름만 넣기,
값을 내지 않기, 파일 없음. 가짜 값만 쓴다(실제 .env는 읽지 않는다)."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import envfile

FAKE = "fake-value-123"   # 시험용 가짜 값(키 아님)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_handles_quotes_comments_export_and_blank_lines():
    values, bad = envfile.parse(
        "# 주석\n\n"
        "OPENAI_API_KEY=plain\n"
        "export ANTHROPIC_API_KEY = 'single quoted # not a comment'\n"
        'KAKAO_JS_KEY="double quoted"  # 뒤 주석\n'
        "KMA_SERVICE_KEY=value # 주석\n"
        "TOURAPI_SERVICE_KEY=a%2Bb==\n"
        "EMPTY=\n"
    )
    assert bad == []
    assert values == {"OPENAI_API_KEY": "plain", "ANTHROPIC_API_KEY": "single quoted # not a comment",
                      "KAKAO_JS_KEY": "double quoted", "KMA_SERVICE_KEY": "value", "TOURAPI_SERVICE_KEY": "a%2Bb==",
                      "EMPTY": ""}


def test_odd_lines_are_skipped_and_only_their_numbers_are_reported():
    values, bad = envfile.parse("OK=1\nno equals sign\n1BAD=2\nQ=\"not closed\nR='x' tail\nOK2=2\n")
    assert values == {"OK": "1", "OK2": "2"} and bad == [2, 3, 4, 5]


def test_bom_and_crlf_are_read(tmp_path):
    path = tmp_path / ".env"
    path.write_bytes(b"\xef\xbb\xbf" + "OPENAI_API_KEY=x1\r\nANTHROPIC_API_KEY=x2\r\n".encode("utf-8"))
    env = {}
    assert envfile.load(path, env)["loaded"] == ["OPENAI_API_KEY", "ANTHROPIC_API_KEY"]
    assert env == {"OPENAI_API_KEY": "x1", "ANTHROPIC_API_KEY": "x2"}


def test_existing_environment_wins_and_empty_counts_as_unset(tmp_path):
    path = write(tmp_path, "OPENAI_API_KEY=from-file\nANTHROPIC_API_KEY=from-file\n")
    env = {"OPENAI_API_KEY": "from-shell", "ANTHROPIC_API_KEY": ""}
    report = envfile.load(path, env)
    assert env == {"OPENAI_API_KEY": "from-shell", "ANTHROPIC_API_KEY": "from-file"}
    assert report["kept"] == ["OPENAI_API_KEY"] and report["loaded"] == ["ANTHROPIC_API_KEY"]


def test_empty_values_are_not_set(tmp_path):
    env = {}
    report = envfile.load(write(tmp_path, "OPENAI_API_KEY=\nANTHROPIC_API_KEY=''\n"), env)
    assert env == {} and report["loaded"] == []


def test_only_key_names_are_loaded_other_settings_are_left_alone(tmp_path):
    env = {}
    envfile.load(write(tmp_path, "OPENAI_API_KEY=k\nLLM_ENABLED=true\nSTUB_MODE=\nPATH=/evil\n"), env)
    assert env == {"OPENAI_API_KEY": "k"}  # 시연 프로필이 비운 LLM_ENABLED 등을 .env가 되살리지 않는다


def test_missing_file_changes_nothing(tmp_path):
    env = {"OPENAI_API_KEY": "kept"}
    report = envfile.load(tmp_path / "nope.env", env)
    assert report == {"found": False, "loaded": [], "kept": [], "bad_lines": []} and env == {"OPENAI_API_KEY": "kept"}
    assert envfile.has(tmp_path / "nope.env") == []
    assert ".env 없음" in envfile.report_lines(report, tmp_path / "nope.env")[0]


def test_nothing_printed_or_returned_contains_a_value(tmp_path):
    path = write(tmp_path, "OPENAI_API_KEY=%s\nANTHROPIC_API_KEY='%s'\nbroken line %s\n" % (FAKE, FAKE, FAKE))
    env = {}
    report = envfile.load(path, env)
    texts = [repr(report), envfile.status(environ=env), envfile.status(envfile.KEY_NAMES, env)]
    texts += envfile.report_lines(report, path) + envfile.has(path)
    assert all(FAKE not in t for t in texts)
    assert envfile.status(environ=env) == "키 상태: OPENAI_API_KEY 설정됨, ANTHROPIC_API_KEY 설정됨"
    assert envfile.status(environ={}) == "키 상태: OPENAI_API_KEY 없음, ANTHROPIC_API_KEY 없음"
    assert any("3" in line for line in envfile.report_lines(report, path))  # 건너뛴 줄 번호만


def test_has_lists_names_with_values_only(tmp_path):
    path = write(tmp_path, "OPENAI_API_KEY=x\nANTHROPIC_API_KEY=\nKAKAO_JS_KEY=y\n")
    assert envfile.has(path) == ["OPENAI_API_KEY", "KAKAO_JS_KEY"]
    assert envfile.has(path, ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]) == ["OPENAI_API_KEY"]


def test_cli_has_prints_names_only(tmp_path, monkeypatch):
    path = write(tmp_path, "OPENAI_API_KEY=%s\n" % FAKE)
    code = ("import sys; from pathlib import Path; from app import envfile; envfile.REPO_ENV = Path(sys.argv[1]); "
            "sys.exit(envfile.main(['--has', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY']))")
    out = subprocess.run([sys.executable, "-c", code, str(path)], capture_output=True, text=True,
                         cwd=Path(envfile.__file__).resolve().parents[1])
    assert out.returncode == 0 and out.stdout.split() == ["OPENAI_API_KEY"] and FAKE not in out.stdout + out.stderr


def test_key_table_covers_every_key_the_code_reads():
    """서버와 demo_runtime이 읽는 키 이름이 표(KEYS)에 모두 있다."""
    root = Path(envfile.__file__).resolve().parents[2]
    found = set()
    for base in (root / "server", root / "demo_runtime"):
        for path in base.rglob("*.py"):
            if ".venv" in path.parts or "tests" in path.parts:
                continue
            found |= set(re.findall(r"\"([A-Z][A-Z0-9_]*_(?:API_KEY|SERVICE_KEY|JS_KEY))\"", path.read_text(encoding="utf-8")))
    assert found and found <= set(envfile.KEY_NAMES), found - set(envfile.KEY_NAMES)


@pytest.mark.parametrize("name", envfile.KEY_NAMES)
def test_every_key_is_in_env_example(name):
    example = (Path(envfile.__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^%s=$" % name, example, re.M), name

