"""고정 대사 소리를 파일로 미리 만든다. `python -m scripts.pregen_tts` (server/ 에서).

- 호출하려면 --run을 준다. 없으면 대상 글 수·글자 수·비용 어림만 보여 주고 아무 것도 부르지 않는다.
  실제 OpenAI 호출은 주인이 직접 실행한다(봇은 부르지 않는다). 키는 환경 변수 OPENAI_API_KEY에서만 읽는다.
- 대상: nlu/templates.py의 자리표시({}) 없는 문장 + 모드 안내 고정 문장(app/core.ANNOUNCE_TEXT). 같은 글은 한 번만.
- 결과: --out 폴더(기본 server/tts_pregen, .gitignore에 있음)에 <글의 SHA-256 앞 16자>.mp3와 index.json
  (template_id·파일 이름·글자 수). 글 자체는 파일에 쓰지 않는다.
- 이미 있는 파일은 건너뛴다(--force면 다시 만든다). 서버 캐시에는 넣지 않는다(적재·speech_id 고정은 후속 작업).
- 한 문장이 실패해도 계속하고, 이유 코드만 출력한다. 키 값과 문장 글은 출력하지 않는다.
"""

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from tts import engine as tts_engine

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "tts_pregen"
# 비용 어림(문서 단가·글자당 초 수는 [확인 필요]: 첫 실제 호출 뒤 청구 화면 숫자로 고친다).
USD_PER_MINUTE = 0.015
SECONDS_PER_CHAR = 0.12


def fixed_sentences() -> List[Tuple[str, str]]:
    """(template_id, 글). 자리표시가 없는 문장만, 글이 같으면 처음 것만."""
    from nlu import templates  # 지연 가져오기: 시험 모듈이 필요 없을 때 무거운 가져오기를 피한다
    from app import core

    found: Dict[str, Tuple[str, str]] = {}
    for template_id, text in templates._TEMPLATES.items():  # TEMPLATE_IDS는 글을 주지 않아 내부 사전을 읽기만 한다
        if "{" not in text:
            found.setdefault(text, (template_id, text))
    for key, text in core.ANNOUNCE_TEXT.items():
        found.setdefault(text, ("announce." + str(key), text))
    return list(found.values())


def file_name(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] + ".mp3"


def estimate(items: Sequence[Tuple[str, str]]) -> Dict[str, float]:
    chars = sum(len(text) for _, text in items)
    minutes = chars * SECONDS_PER_CHAR / 60.0
    return {"count": len(items), "chars": chars, "minutes": round(minutes, 2), "usd": round(minutes * USD_PER_MINUTE, 4)}


async def pregenerate(items: Sequence[Tuple[str, str]], engine, out_dir: Path, force: bool = False) -> Dict[str, object]:
    """engine.synthesize로 만들어 out_dir에 쓴다. 반환: 셈과 실패 이유(글 없이)."""
    out_dir.mkdir(parents=True, exist_ok=True)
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
    (out_dir / "index.json").write_text(json.dumps({"files": index}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**counts, "reasons": reasons}


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔(cp949)에서도 한글이 깨지지 않게
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="고정 대사 소리를 파일로 미리 만든다(기본은 호출 없이 어림만).")
    parser.add_argument("--run", action="store_true", help="실제로 OpenAI를 부른다(없으면 어림만 보여 준다)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="저장 폴더(기본 server/tts_pregen)")
    parser.add_argument("--force", action="store_true", help="이미 있는 파일도 다시 만든다(비용이 든다)")
    parser.add_argument("--timeout", type=float, default=30.0, help="문장 하나의 제한 시간(초, 기본 30)")
    args = parser.parse_args(argv)

    items = fixed_sentences()
    est = estimate(items)
    print("대상 %(count)d문장, 글자 %(chars)d자, 소리 약 %(minutes)s분, 비용 어림 약 %(usd)s달러 "
          "(단가 %(usd_min)s달러/분 [확인 필요])" % {**est, "usd_min": USD_PER_MINUTE})
    if not args.run:
        print("--run을 주면 실제로 부른다. 지금은 아무 것도 부르지 않았다.")
        return 0
    if not (os.environ.get(tts_engine.OPENAI_KEY_ENV) or "").strip():
        print("OPENAI_API_KEY가 없다. 서버 환경 변수에 넣고 다시 실행한다(값은 출력하지 않는다).", file=sys.stderr)
        return 2
    engine = tts_engine.OpenAiTtsEngine(timeout_s=args.timeout)
    result = asyncio.run(pregenerate(items, engine, args.out, args.force))
    print("만듦 %(made)d, 건너뜀 %(skipped)d, 실패 %(failed)d" % result, "이유:", result["reasons"] or "-")
    print("저장 폴더:", args.out)
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
