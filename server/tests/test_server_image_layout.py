"""서버 컨테이너(server/Dockerfile)가 소스 트리 그대로 실행하는지: 데이터 파일 위치와 시작 import. 도커 없이 확인한다."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent
DOCKERFILE = (SERVER / "Dockerfile").read_text(encoding="utf-8")


def test_dockerfile_runs_the_source_tree_not_an_installed_wheel():
    # wheel로 설치하면 Path(__file__) 기준 데이터(travel/fixtures/aliases/…)가 빠져 시작 때 FileNotFoundError가 난다.
    assert not re.search(r"pip install[^\n]*/srv/server\s*$", DOCKERFILE, re.M)
    assert "WORKDIR /srv/server" in DOCKERFILE
    assert "COPY server/ /srv/server/" in DOCKERFILE and "COPY fixtures/ /srv/fixtures/" in DOCKERFILE
    assert "python -m scripts.serve" in DOCKERFILE.replace('", "', " ").replace('["', "").replace('"]', "")


def test_dockerignore_keeps_the_data_files_the_server_reads():
    ignore = [l.strip() for l in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if l.strip() and not l.startswith(("#", "!"))]
    for rel in ("server/travel/fixtures/aliases/place_aliases.json", "server/tts/pregen_texts_all.txt",
                "server/tts/tts_defaults.json", "server/tts/speak_rules.json", "fixtures/api/stub_data.json"):
        assert (ROOT / rel).is_file(), rel
        parts = rel.split("/")
        for pat in ignore:
            p = pat.rstrip("/").lstrip("*/")
            assert p not in parts and p not in rel.split("/")[-1:], (pat, rel)


def test_server_imports_from_a_copy_of_server_and_fixtures_only(tmp_path):
    skip = shutil.ignore_patterns(".venv", "tests", "__pycache__", "*.egg-info", ".pytest_cache", "tts_pregen")
    shutil.copytree(SERVER, tmp_path / "srv" / "server", ignore=skip)
    shutil.copytree(ROOT / "fixtures", tmp_path / "srv" / "fixtures")
    code = "import app.main, nlu.place_names as p; assert p.ALIASES_PATH.is_file(); print(p.ALIASES_PATH)"
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "srv" / "server", capture_output=True,
                         text=True, env={k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"})
    assert out.returncode == 0, out.stderr[-800:]
    assert str(tmp_path) in out.stdout
