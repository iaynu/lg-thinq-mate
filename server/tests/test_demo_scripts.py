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
    for n in PS_FILES + ["start-demo.bat", "stop-demo.bat", "README.md"]:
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
    assert "key" not in writes[0].lower()


def test_bat_bypass_only_for_that_run():
    for n in ["start-demo.bat", "stop-demo.bat"]:
        assert "-ExecutionPolicy Bypass" in _read(n)


@pytest.mark.skipif(PS is None, reason="powershell 없음")
def test_syntax_and_dry_runs(tmp_path):
    for n in PS_FILES:
        cmd = ("$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e);"
               "exit $e.Count") % (DEMO / n)
        assert subprocess.run([PS, "-NoProfile", "-Command", cmd]).returncode == 0, n
    pid = DEMO / ".demo-pids.json"
    existed = pid.exists()
    for prof in ["spec", "places216", "llm"]:
        r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "start-demo.ps1"),
                            "-Profile", prof, "-DryRun"], capture_output=True, timeout=60)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        assert r.returncode == 0
        assert "dryrun-fake-value" not in out
        for i in range(1, 10):
            assert f"{i}/9" in out
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DEMO / "stop-demo.ps1"), "-DryRun"],
                       capture_output=True, timeout=60)
    assert r.returncode == 0
    assert pid.exists() == existed
