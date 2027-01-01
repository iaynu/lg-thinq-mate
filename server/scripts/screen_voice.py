"""화면이 직접 말하는 문장(주행 시연 반응, web/demo/ride.js)의 미리 만든 소리를 web/demo/voice/로 옮긴다.

화면 문장은 서버 응답이 아니라 speech_id가 없다. 그래서 미리 만든 mp3를 화면이 직접 재생한다(주인 결정 2026-12-21,
방식 (나)). 파일 이름은 글 전체의 SHA-256 앞 16자(tts.pregen.file_name)라, 글을 바꾸면 이름이 달라져 목록(manifest)에
없게 되고 화면은 기기 목소리로 읽는다.

    python -m scripts.screen_voice --check                         # 목록·ride.js·manifest·파일이 서로 맞는지(기본)
    python -m scripts.screen_voice --copy --from tts_pregen_screen # 문장별 소리를 글 하나로 이어 붙여 옮기고 manifest를 쓴다

소리 만들기는 주인이 직접(비용 발생, 키 필요):
    python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_screen.txt --out tts_pregen_screen

외부 호출·키 없음. 소리 파일을 읽고 쓰기만 한다.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))
ROOT = SERVER.parent

TEXTS = SERVER / "tts" / "pregen_texts_screen.txt"
RIDE_JS = ROOT / "web" / "demo" / "ride.js"
VOICE = ROOT / "web" / "demo" / "voice"
MANIFEST = VOICE / "manifest.js"
MANIFEST_HEAD = ("// 화면 문장 → 미리 만든 소리 파일(web/demo/voice/). server/scripts/screen_voice.py가 만든다. 손으로 고치지 않는다.\n"
                 "// 파일이 있는 글만 실린다. 없는 글은 화면이 기기 목소리로 읽는다.\n")
_LINES = re.compile(r"const lines=\{(.*?)\};", re.S)
_ENTRY = re.compile(r"(\w+):\"([^\"]+)\"")


def screen_texts(path: Path = TEXTS) -> List[str]:
    from tts import pregen

    return pregen.read_texts(path)


def ride_texts(path: Path = RIDE_JS) -> Dict[str, str]:
    """ride.js react()의 lines(종류 → 글)."""
    match = _LINES.search(path.read_text(encoding="utf-8"))
    return dict(_ENTRY.findall(match.group(1))) if match else {}


def present(texts: Sequence[str], voice: Path = VOICE) -> Dict[str, str]:
    """글 → 파일 이름, voice 폴더에 파일이 있는 글만."""
    from tts.pregen import file_name

    return {t: file_name(t) for t in texts if (voice / file_name(t)).is_file()}


def render_manifest(entries: Dict[str, str]) -> str:
    return MANIFEST_HEAD + "(typeof window !== \"undefined\" ? window : globalThis).MateScreenVoice = " + \
        json.dumps(entries, ensure_ascii=False, indent=2, sort_keys=True) + ";\n"


def read_manifest(path: Path = MANIFEST) -> Optional[Dict[str, str]]:
    if not path.is_file():
        return None
    body = path.read_text(encoding="utf-8").split("MateScreenVoice = ", 1)
    return json.loads(body[1].rstrip().rstrip(";")) if len(body) == 2 else None


def copy(source: Path, texts: Sequence[str], voice: Path = VOICE) -> Dict[str, List[str]]:
    """문장별 소리(source/<문장 해시>.mp3)를 글 하나로 이어 붙여 voice/<글 해시>.mp3로 쓴다. 문장이 하나라도 없으면 그 글은 건너뛴다."""
    from tts.pregen import file_name
    from tts.sentences import split_sentences

    voice.mkdir(parents=True, exist_ok=True)
    made, missing = [], []
    for text in texts:
        parts = [source / file_name(s) for s in split_sentences(text)]
        if not parts or not all(p.is_file() for p in parts):
            missing.append(text)
            continue
        (voice / file_name(text)).write_bytes(b"".join(p.read_bytes() for p in parts))
        made.append(text)
    return {"made": made, "missing": missing}


# ride.js 반응 문장 말고 화면이 직접 읽는 글: 도착 카드("<장소>에 도착했어요.", travel.js announceArrival)와 고정 안내.
# 즉시 맞장구(talk.js FILLERS와 같은 글. 응답이 늦을 때 먼저 튼다. "네"로 시작하지 않는다)
FILLER_TEXTS = ("잠시만요.", "확인해 볼게요.", "한번 볼게요.", "금방 알아볼게요.")
FIXED_TEXTS = ("지금은 버튼으로만 쓰고 있어요.", "지금 보신 게 마지막 추천이에요. 조건을 바꿔 볼까요?") + FILLER_TEXTS
_ARRIVAL = re.compile(r"^\S.*에 도착했어요\.$")

# 값(분)이 정해진 몇 가지뿐인 화면 문장(ride.js). 값이 열린 문장(귀가 시각·장소 이름이 들어가는 것)은 목록으로 못 덮는다 →
# 미리 만든 소리가 없으면 기기 음성 대신 자막만 나온다(laptop-bridge.js caption_only).
ESTIMATE_SAY = "실시간 도로 정보를 못 받아 예상 시간으로 안내할게요."
JAM_MINUTES = (5, 10, 15, 30, 40, 60)          # react("delay"): 20분은 ride.js lines.delay에 이미 있다
REPORT_MINUTES = (5, 10, 15, 20, 25, 30, 40, 60)  # report(): "<N>분 늦어졌어요."


def generated_texts() -> List[str]:
    jam = "앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요."
    out = [ESTIMATE_SAY] + [jam.replace("20분", "%d분" % n) for n in JAM_MINUTES]
    for n in REPORT_MINUTES:
        for lead in ("%d분 늦어졌어요." % n, "비 예보도 있고 %d분 늦어졌어요." % n):
            out.append(lead + " 귀가 시각을 다시 계산했어요.")
            out.append(lead + " 일정을 바꾸면 좋겠어요. 변경안을 확인해 주세요.")
    out += ["비 예보가 있어요. 그래도 일정은 그대로 괜찮아요.", "비 예보가 있어요. 일정을 바꾸면 좋겠어요. 변경안을 확인해 주세요."]
    return out


def extra_ok(text: str) -> bool:
    return text in FIXED_TEXTS or text in generated_texts() or bool(_ARRIVAL.match(text))


def problems(texts: Sequence[str], ride: Dict[str, str], voice: Path = VOICE, manifest: Path = MANIFEST) -> List[str]:
    out = []
    rides = set(ride.values())
    if not rides <= set(texts) or [t for t in texts if t not in rides and not extra_ok(t)]:
        out.append("목록(tts/pregen_texts_screen.txt)과 화면 문장(ride.js 반응·도착 안내·고정 안내)이 다르다")
    listed = read_manifest(manifest)
    if listed is None:
        out.append("manifest.js가 없거나 읽지 못했다")
    elif listed != present(texts, voice):
        out.append("manifest.js가 voice 폴더의 파일과 다르다(--copy로 다시 쓴다)")
    known = set(present(texts, voice).values())
    extra = sorted(p.name for p in voice.glob("*.mp3") if p.name not in known) if voice.is_dir() else []
    if extra:
        out.append("목록에 없는 글의 소리 파일: %d개(글이 바뀌었으면 지운다)" % len(extra))
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="화면 문장 소리를 web/demo/voice/로 옮기고 확인한다(외부 호출 없음)")
    parser.add_argument("--copy", action="store_true", help="--from 폴더의 문장 소리를 이어 붙여 옮기고 manifest.js를 쓴다")
    parser.add_argument("--from", dest="source", type=Path, default=SERVER / "tts_pregen_screen")
    parser.add_argument("--check", action="store_true", help="목록·ride.js·manifest·파일이 맞는지만 본다(기본)")
    args = parser.parse_args(argv)
    texts = screen_texts()
    if args.copy:
        result = copy(args.source, texts)
        with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
            f.write(render_manifest(present(texts)))
        print("옮김 %d, 문장 소리가 없어 건너뜀 %d" % (len(result["made"]), len(result["missing"])))
    found = problems(texts, ride_texts())
    for line in found:
        print("다름:", line)
    if not found:
        print("같음(소리 파일 %d/%d)" % (len(present(texts)), len(texts)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
