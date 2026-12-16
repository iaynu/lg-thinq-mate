"""청취 샘플 도구(scripts/tts_splice_demo.py)와 pregen_tts --texts-only. 실제 OpenAI는 부르지 않는다(모의 엔진)."""

import json

import pytest

from scripts import pregen_tts, tts_splice_demo
from tts import engine, mp3, pregen
from tts.sentences import split_sentences

SAMPLE = tts_splice_demo.DEFAULT_TEXTS
HEADER = b"\xff\xf3\xc4\xc0"  # MPEG-2 Layer III 24kHz 모노 128kbps: 프레임 384바이트
INFO = HEADER + b"\x00" * 9 + b"Info" + b"\x00" * (384 - 17)


def sound(fill: int) -> bytes:
    """OpenAI 조각 모양: 정보 프레임 + 소리 프레임 둘."""
    return INFO + (HEADER + bytes([fill]) * 380) * 2


class FakeOpenAi:
    def __init__(self):
        self.seen = []

    async def synthesize(self, text):
        self.seen.append(text)
        return sound(len(self.seen) % 250 + 1)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_OPENAI_VOICE", "TTS_OPENAI_INSTRUCTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-splice-not-real")


@pytest.fixture
def made(monkeypatch, tmp_path):
    fake = FakeOpenAi()
    monkeypatch.setattr(engine, "OpenAiTtsEngine", lambda timeout_s=None: fake)
    out = tmp_path / "pregen"
    assert pregen_tts.main(["--run", "--texts-only", "--texts", str(SAMPLE), "--out", str(out)]) == 0
    return fake, out


def test_sample_list_is_ten_multi_sentence_replies():
    lines = pregen.read_texts(SAMPLE)
    assert len(lines) == 10
    assert all(len(split_sentences(line)) >= 2 for line in lines)
    sentences = {piece for line in lines for piece in split_sentences(line)}
    assert 20 <= len(sentences) <= 32
    assert pregen_tts.estimate([("s", text) for text in sentences])["usd"] < 0.05  # 몇 센트


def test_texts_only_makes_just_the_listed_sentences(made):
    fake, out = made
    expected = [sentence for _, sentence in pregen.text_sentences(pregen.read_texts(SAMPLE))]
    assert fake.seen == expected  # 고정 문장(91개)은 만들지 않았다
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert index["conditions"] == engine.conditions("openai")
    assert sorted(path.name for path in out.glob("*.mp3")) == sorted({pregen.file_name(s) for s in expected})


def test_texts_only_dry_run_counts_only_the_list(capsys, tmp_path):
    assert pregen_tts.main(["--texts-only", "--texts", str(SAMPLE), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "대상 %d문장" % len(pregen.text_sentences(pregen.read_texts(SAMPLE))) in out
    assert list(tmp_path.iterdir()) == []


def test_texts_only_needs_texts():
    with pytest.raises(SystemExit):
        pregen_tts.main(["--texts-only"])


def test_splice_writes_ten_samples_joined_like_the_server(made, tmp_path, capsys):
    _, pregen_dir = made
    out = tmp_path / "out"
    assert tts_splice_demo.main(["--pregen", str(pregen_dir), "--out", str(out)]) == 0
    lines = pregen.read_texts(SAMPLE)
    for number, line in enumerate(lines, 1):
        parts = [(pregen_dir / pregen.file_name(piece)).read_bytes() for piece in split_sentences(line)]
        joined = (out / ("sample_%02d.mp3" % number)).read_bytes()
        assert joined == mp3.join(parts)  # 서버와 같은 이어 붙이기
        found, _ = mp3.frames(joined)
        assert len(joined) % 384 == 0 and not any(mp3.is_info_frame(joined, frame) for frame in found)
        info = (out / ("sample_%02d_info.mp3" % number)).read_bytes()
        assert mp3.is_info_frame(info, (0, 384)) and len(info) == len(joined) + 384  # 비교용: 첫 정보 프레임만 남김
    listing = (out / "samples.txt").read_text(encoding="utf-8")
    assert "01. 2문장" in listing and lines[0] in listing
    assert "샘플 10/10개를 썼다." in capsys.readouterr().out


def test_missing_sentence_file_skips_that_sample(made, tmp_path, capsys):
    _, pregen_dir = made
    first_line = pregen.read_texts(SAMPLE)[0]
    (pregen_dir / pregen.file_name(split_sentences(first_line)[-1])).unlink()
    out = tmp_path / "out"
    assert tts_splice_demo.main(["--pregen", str(pregen_dir), "--out", str(out)]) == 1
    assert not (out / "sample_01.mp3").exists() and (out / "sample_02.mp3").exists()
    assert "01. 2문장: 문장 파일 1개 없음" in capsys.readouterr().out


def test_without_index_it_stops(tmp_path, capsys):
    assert tts_splice_demo.main(["--pregen", str(tmp_path), "--out", str(tmp_path / "out")]) == 2
    assert "index.json" in capsys.readouterr().err


def test_keep_first_info_is_a_one_line_switch(monkeypatch):
    parts = [sound(1), sound(2)]
    assert not mp3.is_info_frame(mp3.join(parts), (0, 384))
    monkeypatch.setattr(mp3, "KEEP_FIRST_INFO", True)
    kept = mp3.join(parts)
    assert mp3.is_info_frame(kept, (0, 384)) and len(kept) == 384 * 5  # 둘째 조각의 정보 프레임은 여전히 뺀다
