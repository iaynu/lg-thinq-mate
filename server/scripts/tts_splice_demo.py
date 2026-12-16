"""이어 붙인 소리 청취 샘플을 만든다. `python -m scripts.tts_splice_demo` (server/ 에서). 엔진은 부르지 않는다.

- 이미 만든 문장 소리 폴더(pregen_tts --out, 기본 tts_pregen/splice_sample)에서 글 목록 파일(기본
  tts/pregen_texts_splice_sample.txt)의 응답마다 문장 소리를 읽어, 서버와 같은 함수로 잘라(tts.sentences) 같은
  함수로 이어 붙여(tts.mp3.join) --out 폴더(기본 tts_splice_out, .gitignore 대상)에 sample_01.mp3…로 쓴다.
- 비교용으로 첫 조각의 LAME 정보 프레임을 남긴 것(처음 설계)도 sample_01_info.mp3…로 쓴다(첫 조각에 정보 프레임이
  있을 때만). 서버 기본은 sample_NN.mp3 쪽이다(tts/mp3.py KEEP_FIRST_INFO).
- samples.txt에 번호·문장 수·길이(초)·크기와 응답 글을 적는다. 빠진 문장 파일이 있으면 그 샘플은 만들지 않고 적는다.
- 키는 읽지 않는다. 쓰는 법과 청취 기준: docs/iaynu/tts-splice-sample.md
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from tts import mp3
from tts.pregen import INDEX_NAME, conditions_differ, file_name, read_texts
from tts.sentences import split_sentences

SERVER = Path(__file__).resolve().parent.parent
DEFAULT_PREGEN = SERVER / "tts_pregen" / "splice_sample"
DEFAULT_TEXTS = SERVER / "tts" / "pregen_texts_splice_sample.txt"
DEFAULT_OUT = SERVER / "tts_splice_out"


def seconds(audio: bytes) -> float:
    """프레임 수로 계산한 길이(초). 정보 프레임도 한 프레임으로 센다(어림)."""
    found, (version, rate, _) = mp3.frames(audio)
    per_frame = 1152 if version == 3 else 576
    return len(found) * per_frame / float(rate)


def splice_samples(pregen_dir: Path, texts: Sequence[str], out_dir: Path) -> List[Dict[str, object]]:
    """응답마다 sample_NN.mp3(서버 방식)와, 첫 조각에 정보 프레임이 있으면 sample_NN_info.mp3(첫 정보 프레임 남김)를 쓴다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, object]] = []
    for number, text in enumerate(texts, 1):
        pieces = split_sentences(text)
        row: Dict[str, object] = {"number": number, "text": text, "sentences": len(pieces), "missing": 0,
                                  "file": None, "info_file": None, "seconds": None, "bytes": None, "error": None}
        parts: List[bytes] = []
        for piece in pieces:
            path = pregen_dir / file_name(piece)
            if not path.is_file():
                row["missing"] = int(row["missing"]) + 1
                continue
            parts.append(path.read_bytes())
        if row["missing"] or not parts:
            rows.append(row)
            continue
        try:
            joined = mp3.join(parts, keep_first_info=False)
            name = "sample_%02d.mp3" % number
            (out_dir / name).write_bytes(joined)
            row.update(file=name, seconds=round(seconds(joined), 2), bytes=len(joined))
            first_frames, _ = mp3.frames(parts[0])
            if len(parts) > 1 and mp3.is_info_frame(parts[0], first_frames[0]):
                info_name = "sample_%02d_info.mp3" % number
                (out_dir / info_name).write_bytes(mp3.join(parts, keep_first_info=True))
                row["info_file"] = info_name
        except mp3.Mp3Error as error:
            row["error"] = str(error)
        rows.append(row)
    return rows


def describe(rows: Sequence[Dict[str, object]], conditions: Optional[dict]) -> List[str]:
    lines = ["이어 붙인 소리 청취 샘플"]
    if conditions:
        lines.append("만든 조건: 엔진 %s, 모델 %s, 음성 %s" % (
            conditions.get("engine", "-"), conditions.get("model", "-"), conditions.get("voice", "-")))
    for row in rows:
        head = "%02d. %d문장" % (row["number"], row["sentences"])
        if row["missing"]:
            lines.append("%s: 문장 파일 %d개 없음(만들지 않음)" % (head, row["missing"]))
        elif row["error"]:
            lines.append("%s: 이을 수 없음(%s)" % (head, row["error"]))
        else:
            extra = ", 비교용 %s" % row["info_file"] if row["info_file"] else ""
            lines.append("%s, %.2f초, %s바이트: %s%s" % (head, row["seconds"], format(row["bytes"], ","), row["file"], extra))
        lines.append("    " + str(row["text"]))
    return lines


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔(cp949)에서도 한글이 깨지지 않게
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="미리 만든 문장 소리를 서버처럼 이어 붙여 청취 샘플을 쓴다(엔진 호출 없음).")
    parser.add_argument("--pregen", type=Path, default=DEFAULT_PREGEN,
                        help="문장 소리 폴더(pregen_tts --out, 기본 tts_pregen/splice_sample)")
    parser.add_argument("--texts", type=Path, default=DEFAULT_TEXTS,
                        help="응답 목록 파일(한 줄에 응답 하나, 기본 tts/pregen_texts_splice_sample.txt)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="샘플을 쓸 폴더(기본 tts_splice_out)")
    args = parser.parse_args(argv)

    try:
        texts = read_texts(args.texts)
    except (OSError, UnicodeDecodeError):
        print("응답 목록 파일을 읽지 못했다: %s" % args.texts, file=sys.stderr)
        return 2
    conditions = None
    try:
        conditions = json.loads((args.pregen / INDEX_NAME).read_text(encoding="utf-8")).get("conditions")
    except (OSError, ValueError, AttributeError):
        print("문장 소리 폴더에 index.json이 없다: %s (pregen_tts --run을 먼저 한다)" % args.pregen, file=sys.stderr)
        return 2
    differ = conditions_differ(conditions, "openai")
    if differ:
        print("참고: 이 폴더의 만든 조건(%s)이 지금 서버 설정과 다르다. 지금 설정의 소리를 들으려면 다시 만든다."
              % ", ".join(differ))
    rows = splice_samples(args.pregen, texts, args.out)
    lines = describe(rows, conditions)
    (args.out / "samples.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print("저장 폴더:", args.out)
    made = sum(1 for row in rows if row["file"])
    print("샘플 %d/%d개를 썼다." % (made, len(rows)))
    return 0 if made == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
