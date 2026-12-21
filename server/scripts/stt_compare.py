"""받아쓰기 비교 실험: 지금 서버 STT(A) vs GPT-Live-Transcribe(B). 주인이 직접 실행하는 실험 도구다(발표용 서버와 무관).

  python -m scripts.stt_compare --audio-dir 녹음 --refs 정답.csv --model-b <모델 id> --dry-run   # 외부 호출 없이 검사만
  python -m scripts.stt_compare --audio-dir 녹음 --refs 정답.csv --model-b <모델 id>            # 비용 확인 뒤 실제 호출

- 서버 코드는 읽기만 한다(stt.engine·stt.config를 재사용). 서버 동작·설정·시연 파일은 바꾸지 않는다.
- 키는 환경 변수 OPENAI_API_KEY에서만 읽는다(인자·파일로 받지 않고, 출력·로그·CSV에 찍지 않는다. 오류 글도 키를 가린다).
- 호출 전에 예상 비용을 보이고 --yes가 없으면 확인을 받는다. --dry-run은 아무것도 보내지 않고 키도 필요 없다.
- A = 서버 STT와 같은 모델·설정(STT_MODEL, STT_PROMPT, languages[]=ko). 서버가 받는 16kHz 모노 PCM16 WAV(512KB 이하)만 부른다.
- B = GPT-Live-Transcribe. [TODO 확인 필요] 정확한 모델 id와 호출 경로를 공식 문서에서 확인하지 못해 --model-b는 반드시 넣어야 하고
  (추측한 기본값 없음), 경로는 --url-b(기본 /v1/audio/transcriptions)로 바꿀 수 있다. 이 모델이 실시간(Realtime) 전용이라 그 경로로
  못 부르면 오류 이유를 결과 표에 그대로 남긴다(조용히 넘어가지 않는다). 실시간 소켓 방식은 이 스크립트에 아직 없다.
- CER(글자 오류율) 규칙: 유니코드 NFKC로 맞추고 소문자로, 공백·구두점·기호를 모두 지운 글자(한글·영문·숫자)만 비교한다.
  CER = 편집 거리(글자 단위) / 정답 글자 수. 정답이 비어 있으면 전사도 비었을 때 0, 아니면 1.
"""

import argparse
import csv
import http.client
import json
import os
import re
import ssl
import statistics
import sys
import time
import unicodedata
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from scripts import keyenv

AUDIO_EXTS = (".wav", ".mp3", ".webm")
KEY_ENV = "OPENAI_API_KEY"
PRICE_A_DEFAULT = 0.006  # 달러/분. stt.config.usd_per_minute 기본값(서버와 같은 추정, 확정 아님)
PRICE_B_DEFAULT = 0.017  # 달러/분 [확인 필요] 조사 메모의 "$0.017"(단위 미확인, 분 기준으로 가정)
_KEY_LIKE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


class EngineError(Exception):
    """엔진 호출 실패. 메시지는 사람이 읽는 이유(키는 가린 뒤)."""


def mask(text: str, key: Optional[str] = None) -> str:
    """출력에 들어가는 글에서 키(그대로 또는 sk-로 시작하는 모양)를 가린다."""
    out = str(text)
    if key:
        out = out.replace(key, "***")
    return _KEY_LIKE.sub("***", out)


# --- CER -------------------------------------------------------------------------------


def normalize(text: str) -> str:
    """NFKC·소문자, 글자·숫자만 남긴다(공백·구두점·기호 제거)."""
    folded = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in folded if unicodedata.category(ch)[0] in ("L", "N"))


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def cer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


# --- 입력 ------------------------------------------------------------------------------


def list_audio(audio_dir: Path) -> List[Path]:
    return sorted(p for p in audio_dir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def read_refs(path: Path, files: Sequence[Path]) -> Dict[str, str]:
    """정답 문장. .csv는 file,text 열(머리줄 필수), 그 밖의 글 파일은 줄 번호 = 정렬한 파일 순서."""
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        refs: Dict[str, str] = {}
        for row in rows:
            name = (row.get("file") or "").strip()
            if name:
                refs[name] = (row.get("text") or "").strip()
        return refs
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len(lines) != len(files):
        raise ValueError("정답 줄 수(%d)와 녹음 파일 수(%d)가 달라요. 줄 번호 = 파일 이름 순서예요" % (len(lines), len(files)))
    return {file.name: line for file, line in zip(files, lines)}


def duration_s(path: Path, data: bytes) -> Optional[float]:
    """녹음 길이(초). WAV만 안다. mp3·webm은 None(비용 추정에서 빠진다)."""
    if path.suffix.lower() != ".wav":
        return None
    try:
        with wave.open(str(path), "rb") as reader:
            return reader.getnframes() / float(reader.getframerate())
    except (wave.Error, EOFError):
        return None


def server_wav_ok(data: bytes) -> Optional[str]:
    """서버 STT가 받는 모양(16kHz 모노 PCM16, 512KB 이하)인지. 아니면 이유, 맞으면 None."""
    from stt import config, wav as stt_wav
    if len(data) > config.MAX_BYTES:
        return "서버 상한(%d바이트) 초과" % config.MAX_BYTES
    try:
        stt_wav.duration_ms(data)
    except stt_wav.WavError as error:
        return "16kHz 모노 PCM16 WAV가 아님(%s)" % error
    return None


# --- 엔진 ------------------------------------------------------------------------------


def engine_a(key: str, timeout_s: float = 15.0) -> Callable[[Path, bytes], str]:
    """지금 서버 STT와 같은 호출(stt.engine.openai_transcribe, 같은 모델·prompt·languages[]=ko, 힌트 없음)."""
    import asyncio
    from stt import config, engine

    def run(path: Path, data: bytes) -> str:
        problem = server_wav_ok(data)
        if problem:
            raise EngineError("A는 서버와 같은 입력만 받아요: " + problem)
        try:
            transcript = asyncio.run(engine.openai_transcribe(data, [], config.prompt(), key, timeout_s, config.model()))
        except engine.SttEngineError as error:
            raise EngineError(mask(str(error), key)) from None
        return transcript.text
    return run


def request_b(model: str, language: str) -> List[Tuple[str, str]]:
    return [("model", model), ("response_format", "json"), ("language", language)]


def engine_b(key: str, model: str, url_path: str, language: str, timeout_s: float = 30.0) -> Callable[[Path, bytes], str]:
    """GPT-Live-Transcribe 후보 호출(HTTP multipart). [TODO 확인 필요] 모델이 이 경로를 지원하는지는 문서 확인 전이다.
    실패하면 서버가 준 오류 글(error.message)을 키를 가려 그대로 EngineError로 올린다."""
    ctypes = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".webm": "audio/webm"}

    def run(path: Path, data: bytes) -> str:
        boundary = "cmp-" + uuid.uuid4().hex
        parts = [('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, name, value)).encode("utf-8")
                 for name, value in request_b(model, language)]
        parts.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                      % (boundary, "audio" + path.suffix.lower(), ctypes.get(path.suffix.lower(), "application/octet-stream"))).encode()
                     + data + b"\r\n")
        parts.append(("--%s--\r\n" % boundary).encode())
        connection = http.client.HTTPSConnection("api.openai.com", timeout=timeout_s, context=ssl.create_default_context())
        try:
            connection.request("POST", url_path, body=b"".join(parts), headers={
                "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary})
            response = connection.getresponse()
            raw = response.read(256 * 1024)
        except (OSError, http.client.HTTPException) as error:
            raise EngineError(mask("network: %s" % error.__class__.__name__, key)) from None
        finally:
            connection.close()
        if response.status != 200:
            detail = ""
            try:
                detail = (json.loads(raw).get("error") or {}).get("message") or ""
            except (ValueError, AttributeError):
                pass
            raise EngineError(mask("http_%d %s" % (response.status, detail[:200]), key).strip())
        try:
            text = json.loads(raw)["text"]
        except (ValueError, KeyError, TypeError):
            raise EngineError("bad_response") from None
        return text if isinstance(text, str) else ""
    return run


# --- 실행·집계 -------------------------------------------------------------------------


@dataclass
class Row:
    file: str
    engine: str
    reference: str
    text: str = ""
    cer: Optional[float] = None
    seconds: Optional[float] = None  # 걸린 시간
    audio_s: Optional[float] = None
    error: str = ""


def run_engines(files: Sequence[Path], refs: Dict[str, str], engines: Dict[str, Callable[[Path, bytes], str]],
                key: Optional[str] = None, clock: Callable[[], float] = time.monotonic) -> List[Row]:
    rows: List[Row] = []
    for path in files:
        data = path.read_bytes()
        audio = duration_s(path, data)
        for name, call in engines.items():  # 같은 파일에 A → B 순서
            row = Row(file=path.name, engine=name, reference=refs.get(path.name, ""), audio_s=audio)
            started = clock()
            try:
                row.text = call(path, data)
                row.cer = cer(row.reference, row.text)
            except EngineError as error:
                row.error = mask(str(error), key)
            except Exception as error:  # 예상 밖 오류도 한 줄로 남기고 다음 파일로 간다
                row.error = mask("%s: %s" % (error.__class__.__name__, error), key)
            row.seconds = clock() - started
            rows.append(row)
    return rows


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(p * (len(ordered) - 1)))))
    return ordered[index]


def summarize(rows: Sequence[Row]) -> List[Dict[str, object]]:
    out = []
    for name in sorted({r.engine for r in rows}):
        mine = [r for r in rows if r.engine == name]
        ok = [r for r in mine if not r.error]
        times = [r.seconds for r in ok if r.seconds is not None]
        ratios = [r.seconds / r.audio_s for r in ok if r.seconds is not None and r.audio_s]
        out.append({
            "engine": name, "files": len(mine), "errors": len(mine) - len(ok),
            "cer_mean": statistics.mean(r.cer for r in ok) if ok else None,
            "latency_median": statistics.median(times) if times else None,
            "latency_p95": percentile(times, 0.95),
            "rtf_median": statistics.median(ratios) if ratios else None,  # 걸린 시간 / 녹음 길이
        })
    return out


def _fmt(value: Optional[float], digits: int = 3) -> str:
    return "-" if value is None else ("%.*f" % (digits, value))


def summary_table(summary: Sequence[Dict[str, object]]) -> str:
    lines = ["| 엔진 | 파일 수 | 오류 수 | 평균 CER | 지연 중앙값(초) | 지연 p95(초) | 길이 대비 지연(중앙값) |", "|---|---|---|---|---|---|---|"]
    for s in summary:
        lines.append("| %s | %d | %d | %s | %s | %s | %s |" % (
            s["engine"], s["files"], s["errors"], _fmt(s["cer_mean"]), _fmt(s["latency_median"]), _fmt(s["latency_p95"]),
            _fmt(s["rtf_median"], 2)))
    return "\n".join(lines)


def write_csv(path: Path, rows: Sequence[Row]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "engine", "reference", "transcript", "cer", "seconds", "audio_seconds", "error"])
        for r in rows:
            writer.writerow([r.file, r.engine, r.reference, r.text, "" if r.cer is None else "%.4f" % r.cer,
                             "" if r.seconds is None else "%.3f" % r.seconds, "" if r.audio_s is None else "%.2f" % r.audio_s, r.error])


def estimate_cost(durations: Sequence[Optional[float]], price_per_min: float) -> Tuple[float, int]:
    """(달러, 길이를 몰라 뺀 파일 수)."""
    known = [d for d in durations if d is not None]
    return sum(known) / 60.0 * price_per_min, len(durations) - len(known)


def main(argv: Optional[Sequence[str]] = None, engines: Optional[Dict[str, Callable[[Path, bytes], str]]] = None,
         ask: Callable[[str], str] = input, env: Optional[Dict[str, str]] = None) -> int:
    parser = argparse.ArgumentParser(description="지금 STT(A) vs GPT-Live-Transcribe(B) 받아쓰기 비교(실험 전용)")
    parser.add_argument("--audio-dir", required=True, help="녹음 폴더(wav·mp3·webm)")
    parser.add_argument("--refs", required=True, help="정답 문장: CSV(file,text) 또는 줄마다 한 문장(파일 이름 순서)")
    parser.add_argument("--model-b", help="GPT-Live-Transcribe 모델 id(공식 문서에서 확인해 넣는다. 기본값 없음)")
    parser.add_argument("--url-b", default="/v1/audio/transcriptions", help="B 호출 경로(기본 /v1/audio/transcriptions)")
    parser.add_argument("--lang", default="ko", help="B 언어 힌트(기본 ko)")
    parser.add_argument("--price-a", type=float, default=PRICE_A_DEFAULT, help="A 단가 달러/분(추정)")
    parser.add_argument("--price-b", type=float, default=PRICE_B_DEFAULT, help="B 단가 달러/분(추정, 단위 확인 필요)")
    parser.add_argument("--out-dir", default="stt_compare_out", help="결과(results.csv, summary.md) 폴더")
    parser.add_argument("--only", choices=("A", "B"), help="한 엔진만 돌린다")
    parser.add_argument("--dry-run", action="store_true", help="외부 호출 없이 입력 검사와 보낼 요청만 보인다")
    parser.add_argument("--yes", action="store_true", help="비용 확인을 묻지 않고 진행")
    args = parser.parse_args(argv)
    environ = os.environ if env is None else env
    keyenv.load_keys((KEY_ENV,), environ=environ)  # 저장소 루트 .env(이미 있는 값이 먼저, 값은 출력하지 않는다)

    audio_dir, refs_path = Path(args.audio_dir), Path(args.refs)
    if not audio_dir.is_dir() or not refs_path.is_file():
        print("녹음 폴더나 정답 파일을 찾지 못했어요.")
        return 2
    files = list_audio(audio_dir)
    if not files:
        print("녹음 파일(wav·mp3·webm)이 없어요.")
        return 2
    try:
        refs = read_refs(refs_path, files)
    except (ValueError, OSError) as error:
        print("정답 파일 문제: %s" % error)
        return 2
    missing = [f.name for f in files if f.name not in refs]
    extra = sorted(set(refs) - {f.name for f in files})
    if missing:
        print("정답이 없는 녹음 %d개: %s" % (len(missing), ", ".join(missing[:5]) + (" …" if len(missing) > 5 else "")))
        return 2
    if extra:
        print("참고: 녹음이 없는 정답 %d개는 무시해요" % len(extra))

    names = [args.only] if args.only else ["A", "B"]
    if "B" in names and not args.model_b:
        print("B를 돌리려면 --model-b에 GPT-Live-Transcribe 모델 id를 넣어 주세요(공식 문서에서 확인. 추측한 기본값은 없어요).")
        return 2
    durations = [duration_s(f, f.read_bytes()) for f in files]
    print("녹음 %d개, 길이를 아는 것 %d개(합 %.1f초)" % (len(files), sum(d is not None for d in durations), sum(d for d in durations if d is not None)))
    total = 0.0
    for name in names:
        cost, unknown = estimate_cost(durations, args.price_a if name == "A" else args.price_b)
        total += cost
        print("예상 비용 %s: %.4f달러 (단가 %s달러/분, 확정 아님%s)" % (
            name, cost, args.price_a if name == "A" else args.price_b, ", 길이를 모르는 %d개는 빠짐" % unknown if unknown else ""))
    print("예상 비용 합계: %.4f달러" % total)
    if "A" in names:
        from stt import config
        print("요청 A: 모델 %s, 칸 model·response_format·languages[]=ko·prompt, 파일(16kHz 모노 PCM16 WAV만)" % config.model())
    if "B" in names:
        print("요청 B: POST %s, 칸 %s, 파일(%s)  [TODO 확인 필요: 모델·경로]" % (
            args.url_b, ", ".join("%s=%s" % kv for kv in request_b(args.model_b, args.lang)), "/".join(AUDIO_EXTS)))
    if args.dry_run:
        print("dry-run: 아무것도 보내지 않았어요.")
        return 0

    key = (environ.get(KEY_ENV) or "").strip() or None
    if engines is None:
        if key is None:
            print("환경 변수 OPENAI_API_KEY가 없어요(인자·파일로는 받지 않아요). 호출하지 않았어요.")
            return 2
        engines = {}
        if "A" in names:
            engines["A"] = engine_a(key)
        if "B" in names:
            engines["B"] = engine_b(key, args.model_b, args.url_b, args.lang)
    if not args.yes:
        try:
            answer = ask("이 비용으로 실제 호출할까요? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("취소했어요. 아무것도 보내지 않았어요.")
            return 1

    rows = run_engines(files, refs, engines, key)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "results.csv", rows)
    table = summary_table(summarize(rows))
    (out_dir / "summary.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    errors = [r for r in rows if r.error]
    for r in errors[:10]:
        print("오류 %s %s: %s" % (r.engine, r.file, r.error))
    print("저장: %s, %s" % (out_dir / "results.csv", out_dir / "summary.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
