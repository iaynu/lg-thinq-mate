"""고정 대사 소리를 파일로 미리 만든다. `python -m scripts.pregen_tts` (server/ 에서).

- 호출하려면 --run을 준다. 없으면 대상 글 수·글자 수·비용 어림만 보여 주고 아무 것도 부르지 않는다.
  실제 OpenAI 호출은 주인이 직접 실행한다(봇은 부르지 않는다). 키는 환경 변수 OPENAI_API_KEY에서만 읽는다.
- 대상: nlu/templates.py의 자리표시({}) 없는 문장 + 모드 안내 고정 문장(app/core.ANNOUNCE_TEXT) + --texts 파일의 글
  (시연 대본의 동적 문장, 예: tts/pregen_texts_demo.txt. 한 줄에 한 문장, #은 설명). 같은 글은 한 번만.
- 결과: --out 폴더(기본 server/tts_pregen, .gitignore에 있음)에 <글의 SHA-256 앞 16자>.mp3와 index.json
  (만든 조건 conditions: 엔진·모델·음성·지시문 해시·발음 규칙 해시, 그리고 template_id·파일 이름·글자 수).
  글 자체는 파일에 쓰지 않는다.
- 서버는 시작 때 TTS_PREGEN_DIR(이 폴더)를 읽어 고정 소리로 올린다(tts/pregen.py). --texts로 만든 글을 올리려면
  서버에도 같은 파일을 TTS_PREGEN_TEXTS로 준다. 조건이 지금 서버 설정과 다르면 서버는 하나도 올리지 않는다.
- 이미 있는 파일은 건너뛴다(--force면 다시 만든다). 옛 index.json의 조건이 지금과 다르거나 없으면 모두 다시 만든다.
- 한 문장이 실패해도 계속하고, 이유 코드만 출력한다. 키 값과 문장 글은 출력하지 않는다.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from scripts import keyenv
from tts import engine as tts_engine
from tts.pregen import INDEX_NAME, file_name, fixed_sentences, read_texts, sentences, text_sentences  # noqa: F401 (스크립트 밖에서도 쓴다)

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "tts_pregen"
# 비용 어림(문서 단가·글자당 초 수는 [확인 필요]: 첫 실제 호출 뒤 청구 화면 숫자로 고친다).
USD_PER_MINUTE = 0.015
SECONDS_PER_CHAR = 0.12


def estimate(items: Sequence[Tuple[str, str]]) -> Dict[str, float]:
    chars = sum(len(text) for _, text in items)
    minutes = chars * SECONDS_PER_CHAR / 60.0
    return {"count": len(items), "chars": chars, "minutes": round(minutes, 2), "usd": round(minutes * USD_PER_MINUTE, 4)}


def old_conditions(out_dir: Path) -> Optional[object]:
    try:
        return json.loads((out_dir / INDEX_NAME).read_text(encoding="utf-8")).get("conditions")
    except (OSError, ValueError, AttributeError):
        return None


async def pregenerate(items: Sequence[Tuple[str, str]], engine, out_dir: Path, force: bool = False,
                      conditions: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    """engine.synthesize로 만들어 out_dir에 쓴다. 반환: 셈과 실패 이유(글 없이), 옛 파일을 다시 만들었는지(stale).
    conditions: index.json에 적을 만든 조건(기본: 지금 설정의 OpenAI 조건). 옛 조건과 다르면 있는 파일도 다시 만든다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    conditions = conditions if conditions is not None else tts_engine.conditions("openai")
    stale = (out_dir / INDEX_NAME).exists() and old_conditions(out_dir) != conditions
    force = force or stale
    index: List[Dict[str, object]] = []
    counts = {"made": 0, "skipped": 0, "failed": 0}
    reasons: Dict[str, int] = {}
    for template_id, text in items:
        name = file_name(text)
        path = out_dir / name
        if path.exists() and not force:
            counts["skipped"] += 1
        else:
            try:
                audio = await engine.synthesize(text)
            except tts_engine.TtsEngineError as error:
                counts["failed"] += 1
                reason = str(error) or "engine"
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            except Exception:  # 예외 메시지에 글이 실릴 수 있어 버린다
                counts["failed"] += 1
                reasons["engine"] = reasons.get("engine", 0) + 1
                continue
            path.write_bytes(audio)
            counts["made"] += 1
        index.append({"template_id": template_id, "file": name, "chars": len(text)})
    (out_dir / INDEX_NAME).write_text(json.dumps({"conditions": conditions, "files": index}, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    return {**counts, "reasons": reasons, "stale": stale}


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔(cp949)에서도 한글이 깨지지 않게
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    keyenv.load_keys((tts_engine.OPENAI_KEY_ENV,))  # 저장소 루트 .env(이미 있는 환경 변수가 먼저, 값은 출력하지 않는다)
    parser = argparse.ArgumentParser(description="고정 대사 소리를 파일로 미리 만든다(기본은 호출 없이 어림만).")
    parser.add_argument("--run", action="store_true", help="실제로 OpenAI를 부른다(없으면 어림만 보여 준다)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="저장 폴더(기본 server/tts_pregen)")
    parser.add_argument("--force", action="store_true", help="이미 있는 파일도 다시 만든다(비용이 든다)")
    parser.add_argument("--timeout", type=float, default=30.0, help="문장 하나의 제한 시간(초, 기본 30)")
    parser.add_argument("--texts", type=Path, default=None,
                        help="더 만들 글 목록 파일(한 줄에 한 문장, #은 설명). 예: tts/pregen_texts_demo.txt")
    parser.add_argument("--texts-only", action="store_true",
                        help="고정 문장은 빼고 --texts 파일의 문장만 만든다(청취 샘플처럼 작은 목록, --out을 따로 준다)")
    args = parser.parse_args(argv)
    if args.texts_only and args.texts is None:
        parser.error("--texts-only는 --texts와 같이 준다")

    texts: List[str] = []
    if args.texts is not None:
        try:
            texts = read_texts(args.texts)
        except (OSError, UnicodeDecodeError, ValueError):
            print("글 목록 파일을 읽지 못했다: %s" % args.texts, file=sys.stderr)
            return 2
    items = text_sentences(texts) if args.texts_only else sentences(texts)
    if args.texts_only:
        print("--texts-only: 고정 문장은 빼고 글 목록 파일의 문장만 만든다")
    if texts:
        print("글 목록 파일에서 %d문장(고정 문장과 겹치지 않는 것만 더한다)" % len(texts))
    est = estimate(items)
    print("대상 %(count)d문장, 글자 %(chars)d자, 소리 약 %(minutes)s분, 비용 어림 약 %(usd)s달러 "
          "(단가 %(usd_min)s달러/분 [확인 필요])" % {**est, "usd_min": USD_PER_MINUTE})
    if not args.run:
        print("--run을 주면 실제로 부른다. 지금은 아무 것도 부르지 않았다.")
        return 0
    if not (os.environ.get(tts_engine.OPENAI_KEY_ENV) or "").strip():
        print("OPENAI_API_KEY가 없다. 저장소 루트 .env(또는 환경 변수)에 넣고 다시 실행한다(값은 출력하지 않는다).", file=sys.stderr)
        return 2
    engine = tts_engine.OpenAiTtsEngine(timeout_s=args.timeout)
    result = asyncio.run(pregenerate(items, engine, args.out, args.force))
    if result["stale"]:
        print("옛 index.json의 만든 조건이 지금과 달라(또는 없어) 있는 파일도 다시 만들었다.")
    print("만듦 %(made)d, 건너뜀 %(skipped)d, 실패 %(failed)d" % result, "이유:", result["reasons"] or "-")
    print("저장 폴더:", args.out)
    print("서버에 올리려면 TTS_PREGEN_DIR에 이 폴더를%s 주고 서버를 다시 시작한다." % (
        ", TTS_PREGEN_TEXTS에 같은 글 목록 파일을" if texts else ""))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
