"""시연 스크립트(scripts/demo) 문자열 검사 — 키가 파일·화면·명령줄에 남지 않는지 확인한다(실제 서버·API 호출 없음)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
PS_FILES = ["start-demo.ps1", "stop-demo.ps1"]
KEY_NAMES = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY"]
PS = shutil.which("powershell") or shutil.which("pwsh")


def _read(name):
    return (DEMO / name).read_text(encoding="utf-8-sig")


def test_files_exist():
    for n in PS_FILES + ["start-demo.bat", "start-demo-both.bat", "start-demo-places216.bat", "start-demo-unified.bat", "start-demo-llm-unified.bat", "stop-demo.bat", "README.md"]:
        assert (DEMO / n).is_file(), n


def test_keys_only_via_secure_prompt():
    s = _read("start-demo.ps1")
    assert "-AsSecureString" in s
    assert not re.search(r"sk-[A-Za-z0-9]", s)
    for line in s.splitlines():
        if re.search(r"Write-Host|Write-Output|Write-Step|ArgumentList|Add-Content|Out-File|Tee-Object", line):
            for k in KEY_NAMES:
                assert k not in line, line
    for n in PS_FILES:
        t = _read(n)
        assert "Start-Transcript" not in t and "Out-File" not in t and "Add-Content" not in t and "Tee-Object" not in t


def test_only_pid_file_is_written():
    s = _read("start-demo.ps1")
    writes = [l for l in s.splitlines() if "Set-Content" in l]
    assert len(writes) == 1 and "$PidFile" in writes[0]
    assert "'.demo-pids-' + $port + '.json'" in s  # 포트마다 하나
    assert "key" not in writes[0].lower()


def test_bat_bypass_only_for_that_run():
    for n in ["start-demo.bat", "start-demo-both.bat", "start-demo-places216.bat", "stop-demo.bat"]:
        assert "-ExecutionPolicy Bypass" in _read(n)


@pytest.mark.skipif(PS is None, reason="powershell 없음")
def test_syntax_and_dry_runs(tmp_path):
    for n in PS_FILES:
        cmd = ("$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e);"
               "exit $e.Count") % (DEMO / n)
        assert subprocess.run([PS, "-NoProfile", "-Command", cmd]).returncode == 0, n
    pid = DEMO / ".demo-pids.json"
    existed = pid.exists()
    outs = {}
    for prof in ["spec", "places216", "llm", "both", "unified", "llm-unified"]:
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "start-demo.ps1"),
                            "-Profile", prof, "-DryRun"], capture_output=True, timeout=60)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == 0
        assert "dryrun-fake-value" not in out
        for i in range(1, 10):
            assert f"{i}/9" in out
        outs[prof] = out
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "stop-demo.ps1"), "-DryRun"],
                       capture_output=True, timeout=60)
    assert r.returncode == 0
    assert pid.exists() == existed


def _servers(out):
    """건조 실행 글에서 서버마다 (프로필, 포트, 값들)을 읽는다."""
    blocks = re.split(r"\[(spec|places216|llm-unified|llm|unified) \S+, \S+ (\d+)\]", out)
    return {(blocks[i], int(blocks[i + 1])): dict(re.findall(r"^\s+([A-Z_]+) = (\S+)", blocks[i + 2], re.M))
            for i in range(1, len(blocks) - 2, 3)}


@pytest.mark.skipif(PS is None, reason="powershell 없음")
def test_profiles_ports_pages_and_values():
    """spec은 8000·?scenario=spec, 216곳은 8001·?api=, both는 둘 다(키 한 번, 화면 서버 하나)."""
    def dry(prof):
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "start-demo.ps1"),
                            "-Profile", prof, "-DryRun"], capture_output=True, timeout=60)
        assert r.returncode == 0
        return r.stdout.decode("utf-8", "replace")

    spec_page = "http://127.0.0.1:5500/travel.html?scenario=spec"
    p216_page = "http://127.0.0.1:5500/travel.html?api=http://127.0.0.1:8001"
    p216 = {"TRAVEL_DEMO_SCENARIO": "places216", "STUB_MODE": "m3,m7",
            "TTS_PREGEN_TEXTS": "tts/pregen_texts_places216.txt", "PORT": "8001"}
    spec = {"TRAVEL_DEMO_SCENARIO": "spec", "STUB_MODE": "m3,m7", "TTS_PREGEN_TEXTS": "tts/pregen_texts_spec.txt",
            "PORT": "8000"}

    out = dry("both")
    servers = _servers(out)
    assert set(servers) == {("spec", 8000), ("places216", 8001)}
    assert servers[("spec", 8000)].items() >= spec.items()
    assert servers[("places216", 8001)].items() >= p216.items()
    assert "TRAVEL_FIXTURE" not in servers[("places216", 8001)] and "LLM_ENABLED" not in servers[("places216", 8001)]
    assert out.count("web_with_proxy.py --port 5500 --bind") == 1 and spec_page in out and p216_page in out

    # 시연 프로필은 모두 시간 초과 쉼을 끈다(경로 안내 소리 수정 (a): 늦은 소리가 이어져도 다음 안내는 다시 OpenAI를 시도)
    for prof in ("both", "places216", "spec", "llm", "unified", "llm-unified"):
        for values in _servers(dry(prof)).values():
            assert values.get("TTS_TIMEOUT_REST") == "off"

    out = dry("places216")
    assert set(_servers(out)) == {("places216", 8001)} and p216_page in out and "?scenario=spec" not in out
    out = dry("spec")
    assert set(_servers(out)) == {("spec", 8000)} and spec_page in out and "8001" not in out
    out = dry("llm")
    servers = _servers(out)
    assert set(servers) == {("llm", 8000)} and servers[("llm", 8000)]["LLM_ENABLED"] == "true" and spec_page in out


def test_stop_reads_every_port_record():
    s = _read("stop-demo.ps1")
    assert "'.demo-pids*.json'" in s and "server_pid" in s  # 새 이름(포트별)과 예전 이름 모두
    assert "scripts/demo/.demo-pids*.json" in (DEMO.parents[1] / ".gitignore").read_text(encoding="utf-8")


@pytest.mark.skipif(PS is None, reason="powershell 없음")
def test_unified_is_one_server_with_two_pages():
    """통합 시도(unified): 서버 하나(8000, TRAVEL_DEMO_SCENARIO=unified, 통합 소리 목록), 화면 둘(216곳 기본, spec은 /spec)."""
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "start-demo.ps1"),
                        "-Profile", "unified", "-DryRun"], capture_output=True, timeout=60)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0
    servers = _servers(out)
    assert set(servers) == {("unified", 8000)}
    assert servers[("unified", 8000)].items() >= {"TRAVEL_DEMO_SCENARIO": "unified", "STUB_MODE": "m3,m7",
                                                  "TTS_PREGEN_TEXTS": "tts/pregen_texts_all.txt",
                                                  "TTS_CACHE_MB": "384"}.items()
    assert "http://127.0.0.1:5500/travel.html?scenario=spec&api=http://127.0.0.1:8000/spec" in out
    assert "8001" not in out and out.count("web_with_proxy.py --port 5500 --bind") == 1


@pytest.mark.skipif(PS is None, reason="powershell 없음")
def test_llm_unified_is_unified_plus_llm_values():
    """llm-unified: unified와 같은 서버 하나·화면 둘에 llm 값을 더한다. 기존 unified·llm에는 LLM·키 값이 새지 않는다."""
    def dry(prof):
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "start-demo.ps1"),
                            "-Profile", prof, "-DryRun"], capture_output=True, timeout=60)
        assert r.returncode == 0
        return r.stdout.decode("utf-8", "replace")

    out = dry("llm-unified")
    servers = _servers(out)
    assert set(servers) == {("llm-unified", 8000)}
    values = servers[("llm-unified", 8000)]
    assert values.items() >= {"TRAVEL_DEMO_SCENARIO": "unified", "STUB_MODE": "m3,m7", "TTS_TIMEOUT_REST": "off",
                              "TTS_PREGEN_TEXTS": "tts/pregen_texts_all.txt", "TTS_CACHE_MB": "384", "STT_ENGINE": "openai",
                              "LLM_ENABLED": "true", "LLM_MODEL": "claude-haiku-5-5", "LLM_OUTPUT_MODE": "plain",
                              "LLM_DAILY_BUDGET_USD": "5", "LLM_KEEPWARM": "true"}.items()
    assert "http://127.0.0.1:5500/travel.html?scenario=spec&api=http://127.0.0.1:8000/spec" in out
    assert "http://127.0.0.1:5500/travel.html" in out and "8001" not in out and out.count("web_with_proxy.py --port 5500 --bind") == 1
    assert "dryrun-fake-value" not in out  # 키 값은 화면에 나오지 않는다
    # 기존 프로필은 그대로: unified에는 LLM 값이 없고, llm은 spec 화면 하나
    for prof in ("unified", "both"):
        for v in _servers(dry(prof)).values():
            assert "LLM_ENABLED" not in v and "STT_ENGINE" not in v
    llm = _servers(dry("llm"))
    assert set(llm) == {("llm", 8000)} and llm[("llm", 8000)]["TRAVEL_DEMO_SCENARIO"] == "spec"
    # 키 입력 조건: llm과 llm-unified만 Anthropic 키를 묻는다
    assert "if ($Profile -in @('llm', 'llm-unified')) { $NeededKeys += 'ANTHROPIC_API_KEY' }" in _read("start-demo.ps1")
    # 키 순서: 이미 있는 환경 변수 → 저장소 .env(이름만 묻는다) → 직접 입력(-AsSecureString)
    s = _read("start-demo.ps1")
    assert "-m app.envfile --has @NeededKeys" in s and s.index("$PresetKeys.ContainsKey") < s.index("$InDotEnv -contains") < s.index("Read-SecretKey $KeyLabels")


def test_web_with_proxy_answers_road_post_without_501(monkeypatch):
    """화면 서버(5500)가 /road POST를 501이 아니라 처리기로 받는다. 키가 없으면 null(외부 호출 없음), Origin이 다르면 403, 화면 파일은 web/demo 것."""
    import http.client
    import importlib.util
    import threading
    from http.server import ThreadingHTTPServer

    for name in ("KAKAO_REST_API_KEY", "KAKAO_JS_KEY", "KMA_SERVICE_KEY"):
        monkeypatch.delenv(name, raising=False)
    import sys

    # server/travel과 demo_runtime/travel은 패키지 이름이 같다: 시험 중에만 서버 쪽 travel을 치워 두고 끝나면 되돌린다(실제 실행은 서로 다른 프로세스)
    saved_modules = {k: v for k, v in sys.modules.items() if k == "travel" or k.startswith("travel.")}
    saved_path = list(sys.path)
    for k in saved_modules:
        del sys.modules[k]
    try:
        spec = importlib.util.spec_from_file_location("web_with_proxy", DEMO / "web_with_proxy.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        handler = mod.make_handler()
    finally:
        for k in [k for k in sys.modules if k == "travel" or k.startswith("travel.")]:
            del sys.modules[k]
        sys.modules.update(saved_modules)
        sys.path[:] = saved_path
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def call(method, path, body=None, headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, data

        body = "[[127.0,37.5],[127.1,37.6]]"
        origin = {"Origin": "http://127.0.0.1:%d" % port, "Content-Length": str(len(body))}
        status, data = call("POST", "/road", body, origin)
        assert status == 200 and data == b"null"          # 키 없음 → null(화면은 '도로 확인 불가'로 처리), 501 아님
        assert call("POST", "/road", body, {"Content-Length": str(len(body))})[0] == 403   # Origin 없음
        assert call("POST", "/nope", body, origin)[0] == 403
        status, data = call("GET", "/ride.js")
        assert status == 200 and data == (DEMO.parents[1] / "web" / "demo" / "ride.js").read_bytes()  # 팀원 ride가 아니라 우리 파일
    finally:
        server.shutdown()
        server.server_close()
