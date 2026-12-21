"""STT 비교 실험 도구(scripts/stt_compare.py): 외부 호출 없이 가짜 엔진으로 CER·CSV·dry-run·키 가리기를 확인한다."""

import csv
import struct
import wave
from pathlib import Path

import pytest

from scripts import stt_compare as sc


def make_wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(struct.pack("<h", 0) * int(rate * seconds))


@pytest.fixture
def folder(tmp_path):
    audio = tmp_path / "audio"
    audio.mkdir()
    for name in ("01.wav", "02.wav"):
        make_wav(audio / name, 2.0)
    refs = tmp_path / "refs.csv"
    refs.write_text("file,text\n01.wav,누구와 함께 가세요?\n02.wav,\"혼자 갈래요, 오후 6시까지\"\n", encoding="utf-8")
    return tmp_path, audio, refs


def test_cer_rules():
    assert sc.normalize("누구와 함께, 가세요?!") == "누구와함께가세요"
    assert sc.cer("누구와 함께 가세요?", "누구와함께가세요") == 0.0  # 공백·구두점은 무시
    assert sc.cer("가나다라", "가나다") == pytest.approx(0.25)  # 글자 하나 빠짐
    assert sc.cer("가나다라", "가마다라") == pytest.approx(0.25)  # 글자 하나 틀림
    assert sc.cer("", "") == 0.0 and sc.cer("", "응") == 1.0
    assert sc.cer("ABC", "abc") == 0.0  # 소문자로 맞춤


def test_refs_csv_and_lines(folder, tmp_path):
    _, audio, refs = folder
    files = sc.list_audio(audio)
    assert sc.read_refs(refs, files) == {"01.wav": "누구와 함께 가세요?", "02.wav": "혼자 갈래요, 오후 6시까지"}
    lines = tmp_path / "refs.txt"
    lines.write_text("첫째\n둘째\n", encoding="utf-8")
    assert sc.read_refs(lines, files) == {"01.wav": "첫째", "02.wav": "둘째"}
    lines.write_text("하나뿐\n", encoding="utf-8")
    with pytest.raises(ValueError):
        sc.read_refs(lines, files)


def run(folder, extra, engines=None, env=None, ask=lambda _p: "y"):
    tmp, audio, refs = folder
    argv = ["--audio-dir", str(audio), "--refs", str(refs), "--out-dir", str(tmp / "out"), "--model-b", "live-x"] + extra
    return sc.main(argv, engines=engines, ask=ask, env=env if env is not None else {})


def test_dry_run_calls_nothing_and_needs_no_key(folder, capsys):
    called = []
    engines = {"A": lambda p, d: called.append("A") or "", "B": lambda p, d: called.append("B") or ""}
    assert run(folder, ["--dry-run"], engines=engines) == 0
    out = capsys.readouterr().out
    assert called == []
    assert "dry-run" in out and "예상 비용 합계" in out and "TODO 확인 필요" in out
    assert not (folder[0] / "out").exists()  # 아무것도 쓰지 않는다


def test_missing_key_and_missing_model_b(folder, capsys):
    assert run(folder, []) == 2  # 키 없음(환경 변수 비어 있음)
    assert "OPENAI_API_KEY" in capsys.readouterr().out
    tmp, audio, refs = folder
    assert sc.main(["--audio-dir", str(audio), "--refs", str(refs), "--dry-run"], env={}) == 2  # --model-b 없음
    assert "--model-b" in capsys.readouterr().out
    assert sc.main(["--audio-dir", str(audio), "--refs", str(refs), "--dry-run", "--only", "A"], env={}) == 0  # A만이면 필요 없다


def test_run_with_fake_engines_writes_csv_and_summary(folder, capsys):
    answers = {"01.wav": "누구와 함께 가세요", "02.wav": "혼자 갈래요 오후 여섯시까지"}

    def engine_a(path, data):
        return answers[path.name]

    def engine_b(path, data):
        if path.name == "02.wav":
            raise sc.EngineError("http_404 model not found")
        return "누구와 함께 가세요"

    assert run(folder, ["--yes"], engines={"A": engine_a, "B": engine_b}) == 0
    out = capsys.readouterr().out
    assert "| A | 2 | 0 |" in out and "| B | 2 | 1 |" in out and "http_404" in out
    rows = list(csv.DictReader((folder[0] / "out" / "results.csv").open(encoding="utf-8-sig")))
    assert [(r["file"], r["engine"]) for r in rows] == [("01.wav", "A"), ("01.wav", "B"), ("02.wav", "A"), ("02.wav", "B")]  # 같은 파일에 A → B 순서
    assert float(rows[0]["cer"]) == 0.0 and rows[3]["error"].startswith("http_404") and rows[3]["cer"] == ""
    assert (folder[0] / "out" / "summary.md").read_text(encoding="utf-8").startswith("| 엔진 |")


def test_confirmation_is_required_without_yes(folder, capsys):
    called = []
    engines = {"A": lambda p, d: called.append(1) or "", "B": lambda p, d: called.append(1) or ""}
    assert run(folder, [], engines=engines, ask=lambda _p: "n") == 1
    assert called == [] and "취소" in capsys.readouterr().out


def test_key_is_masked_everywhere(folder, capsys):
    key = "sk-TESTKEY1234567890abcdef"
    assert sc.mask("fail with " + key + " and sk-ANOTHERKEY99999999", key) == "fail with *** and ***"

    def leaky(path, data):
        raise sc.EngineError("http_401 Incorrect API key provided: " + key)

    assert run(folder, ["--yes", "--only", "A"], engines={"A": leaky}, env={sc.KEY_ENV: key}) == 0
    out = capsys.readouterr().out
    csv_text = (folder[0] / "out" / "results.csv").read_text(encoding="utf-8-sig")
    assert key not in out and key not in csv_text and "***" in csv_text


def test_summary_stats_and_cost():
    rows = [sc.Row("a", "A", "가", "가", 0.0, 1.0, 2.0), sc.Row("b", "A", "가나", "가", 0.5, 3.0, 2.0),
            sc.Row("c", "A", "x", "", None, 0.1, 2.0, "boom")]
    s = sc.summarize(rows)[0]
    assert s["files"] == 3 and s["errors"] == 1 and s["cer_mean"] == pytest.approx(0.25)
    assert s["latency_median"] == pytest.approx(2.0) and s["rtf_median"] == pytest.approx(1.0)
    cost, unknown = sc.estimate_cost([60.0, 30.0, None], 0.017)
    assert cost == pytest.approx(0.0255) and unknown == 1


def test_script_does_not_touch_server_settings_or_save_keys():
    source = Path(sc.__file__).read_text(encoding="utf-8")
    assert "os.environ[" not in source and "putenv" not in source  # 환경 변수를 바꾸지 않는다
    assert "--key" not in source and "add_argument(\"--api" not in source  # 키를 인자로 받지 않는다
