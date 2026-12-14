"""TTS 청취 테스트 키트. 기본은 dry-run(부를 문장·글자 수·예상 호출 수·예상 비용만 출력, 아무것도 부르지 않음).

  python run_kit.py                       # dry-run
  python run_kit.py --fake                # 가짜 응답으로 끝까지(측정·파일 저장·듣기 화면). 키 필요 없음
  python run_kit.py --run                 # 실제 호출(키 필요, 유료). 주인이 직접 한다
  python run_kit.py --score ratings.json  # 듣고 낸 점수를 정답표와 합쳐 엔진·음성별 평균

키는 환경 변수로만 읽는다(OPENAI_API_KEY, GOOGLE_API_KEY 또는 GOOGLE_ACCESS_TOKEN). 출력·로그·파일에 키 값은 남지 않는다.
"""
import argparse
import csv
import json
import os
import statistics
import sys
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
import listen  # noqa: E402
from engines import ENGINES  # noqa: E402

TARGET_FIRST_S = 0.5
DEFAULT_REPEATS = 5


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="run_kit.py", description="TTS 청취 테스트 키트(기본 dry-run)")
    p.add_argument("--run", action="store_true", help="실제로 부른다(유료). 없으면 dry-run")
    p.add_argument("--fake", action="store_true", help="가짜 응답으로 전 과정을 돈다(키·네트워크 없음)")
    p.add_argument("--engines", default="google,openai", help="쉼표로: google, openai")
    p.add_argument("--voices", default=None, help="엔진별 음성 덮어쓰기. 예: google=Kore,Puck;openai=marin,cedar")
    p.add_argument("--lines", default=None, help="이 id들만(쉼표). 기본은 lines.json 전체")
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="문장마다 반복(기본 5, 중앙값)")
    p.add_argument("--out", default=None, help="결과 폴더(기본 tools/tts-test-kit/out, 저장소에 올라가지 않는다)")
    p.add_argument("--seed", type=int, default=0, help="가려 듣기 순서 섞기 씨앗")
    p.add_argument("--score", default=None, metavar="ratings.json", help="내려받은 점수 파일을 정답표와 합친다")
    return p.parse_args(argv)


def parse_voices(spec: Optional[str]) -> Dict[str, List[str]]:
    voices = {name: list(mod.VOICES) for name, mod in ENGINES.items()}
    if spec:
        for part in spec.split(";"):
            if "=" not in part:
                raise SystemExit("--voices 모양이 틀렸다: " + part)
            engine, names = part.split("=", 1)
            if engine.strip() not in ENGINES:
                raise SystemExit("모르는 엔진: " + engine)
            voices[engine.strip()] = [n.strip() for n in names.split(",") if n.strip()]
    return voices


def pick_lines(lines: List[Dict], ids: Optional[str]) -> List[Dict]:
    if not ids:
        return lines
    want = [i.strip() for i in ids.split(",") if i.strip()]
    missing = [i for i in want if i not in {l["id"] for l in lines}]
    if missing:
        raise SystemExit("lines.json에 없는 id: " + ", ".join(missing))
    return [l for l in lines if l["id"] in want]


def plan(lines, engines, voices, repeats) -> Dict:
    """부를 계획: 엔진별 호출 수·글자 수·예상 비용."""
    chars_once = sum(len(common.spoken(l)) for l in lines)
    out = {}
    for engine in engines:
        n_voice = len(voices[engine])
        calls = len(lines) * n_voice * repeats
        chars = chars_once * n_voice * repeats
        out[engine] = {"voices": voices[engine], "calls": calls, "chars": chars,
                       "cost_usd": common.estimate_cost(engine, chars, calls)}
    return out


def print_plan(lines, engines, voices, repeats, log=print) -> Dict:
    p = plan(lines, engines, voices, repeats)
    log("[dry-run] 아무것도 부르지 않았다. 실제로 부르려면 --run (가짜 연습은 --fake)")
    log("읽을 문장 %d개, 문장 글자 합 %d자, 반복 %d번" % (len(lines), sum(len(common.spoken(l)) for l in lines), repeats))
    for l in lines:
        log("  %s [%s] %d자: %s" % (l["id"], l.get("kind", ""), len(common.spoken(l)), common.spoken(l)))
    log("키 상태: " + ", ".join("%s %s" % (k, v) for k, v in common.key_status().items() if k in engines))
    total_calls = total_cost = 0
    for engine in engines:
        e = p[engine]
        log("%s: 음성 %s, 호출 %d번, 보낼 글자 %d자, 예상 비용 약 $%.3f%s" % (
            engine, "·".join(e["voices"]), e["calls"], e["chars"], e["cost_usd"],
            " (월 무료량 안이면 0)" if engine == "google" else ""))
        total_calls += e["calls"]
        total_cost += e["cost_usd"]
    log("합계: 호출 %d번, 예상 비용 약 $%.3f (어림. 가격·계산식은 README)" % (total_calls, total_cost))
    return p


def run_all(lines, engines, voices, repeats, transport, keys: Dict[str, str], out_dir: Path, seed: int, log=print) -> Dict:
    """측정 + 소리 저장 + 듣기 화면. keys는 엔진별 키(가짜 때는 빈 값)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    audio_dir = out_dir / "audio"
    audio_dir.mkdir(exist_ok=True)
    raw_rows: List[Dict] = []
    summary_rows: List[Dict] = []
    clips: List[Dict] = []
    secrets = list(keys.values())
    for engine in engines:
        mod = ENGINES[engine]
        for voice in voices[engine]:
            for line in lines:
                text = common.spoken(line)
                firsts, totals = [], []
                saved: Optional[str] = None
                errors: List[str] = []
                for run in range(1, repeats + 1):
                    try:
                        first, total, audio = mod.synth(transport, text, voice, keys.get(engine, ""))
                    except common.TransportError as error:
                        msg = common.redact(str(error), secrets)
                        errors.append(msg)
                        raw_rows.append({"line_id": line["id"], "engine": engine, "voice": voice, "run": run,
                                         "first_s": "", "total_s": "", "audio_bytes": "", "status": "error: " + msg[:120]})
                        continue
                    firsts.append(first)
                    totals.append(total)
                    raw_rows.append({"line_id": line["id"], "engine": engine, "voice": voice, "run": run,
                                     "first_s": "%.3f" % first, "total_s": "%.3f" % total, "audio_bytes": len(audio), "status": "ok"})
                    if saved is None:
                        ext, _mime = common.sniff_audio(audio)
                        saved = "audio/%s_%s_%s.%s" % (line["id"], engine, voice, ext)
                        (out_dir / saved).write_bytes(audio)
                med_first = statistics.median(firsts) if firsts else None
                summary_rows.append({
                    "line_id": line["id"], "kind": line.get("kind", ""), "chars": len(text), "engine": engine, "voice": voice,
                    "first_kind": mod.FIRST_KIND, "ok_runs": "%d/%d" % (len(firsts), repeats),
                    "first_median_s": "" if med_first is None else "%.3f" % med_first,
                    "total_median_s": "" if not totals else "%.3f" % statistics.median(totals),
                    "meets_%.1fs" % TARGET_FIRST_S: "" if med_first is None else ("O" if med_first <= TARGET_FIRST_S else "X"),
                    "error": (errors[0][:120] if errors else "")})
                if saved:
                    clips.append({"line_id": line["id"], "text": line["text"], "engine": engine, "voice": voice, "file": saved})
                log("%s %s/%s: 첫 소리 %s초, 전체 %s초 (%d/%d번 성공)" % (
                    line["id"], engine, voice, summary_rows[-1]["first_median_s"] or "-",
                    summary_rows[-1]["total_median_s"] or "-", len(firsts), repeats))
    _write_csv(out_dir / "results.csv", summary_rows)
    _write_csv(out_dir / "results_raw.csv", raw_rows)
    key = listen.build(clips, out_dir, seed) if clips else {}
    return {"summary": summary_rows, "raw": raw_rows, "clips": len(clips), "key": key}


def _write_csv(path: Path, rows: List[Dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:  # 엑셀에서 한글이 깨지지 않게 BOM
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def engine_keys(engines: List[str]) -> Dict[str, str]:
    keys = {}
    for engine in engines:
        for name in common.KEY_ENV[engine]:
            if os.environ.get(name):
                keys[engine] = os.environ[name]
                break
    return keys


def main(argv: Optional[List[str]] = None, transport=None, log=print) -> int:
    args = parse_args(argv)
    out_dir = Path(args.out) if args.out else common.DEFAULT_OUT
    if args.score:
        key = json.loads((out_dir / "answer_key.json").read_text(encoding="utf-8"))
        rows = listen.score(json.loads(Path(args.score).read_text(encoding="utf-8")), key)
        log("엔진/음성별 자연스러움 평균(높은 순):")
        for r in rows:
            log("  %-18s 평균 %.2f (%d개)" % (r["voice"], r["mean"], r["n"]))
        return 0
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    for e in engines:
        if e not in ENGINES:
            log("모르는 엔진: %s (google, openai)" % e)
            return 2
    voices = parse_voices(args.voices)
    lines = pick_lines(common.load_lines(), args.lines)
    if args.repeats < 1:
        log("--repeats는 1 이상")
        return 2
    if not args.run and not args.fake:
        print_plan(lines, engines, voices, args.repeats, log)
        return 0
    if args.fake:
        use = transport or common.FakeTransport()
        keys = {e: "fake-key" for e in engines}
        log("[가짜 모드] 키·네트워크 없이 돈다. 지연 숫자는 의미 없다.")
    else:
        keys = engine_keys(engines)
        missing = [e for e in engines if e not in keys]
        if missing:
            log("키 없음: %s. 환경 변수 이름은 README 참고. (연습은 --fake, 계획 보기는 --run 없이)" % ", ".join(missing))
            return 2
        use = transport or common.UrlTransport()
        print_plan(lines, engines, voices, args.repeats, log)
        log("--run: 지금부터 실제로 부른다(유료).")
    result = run_all(lines, engines, voices, args.repeats, use, keys, out_dir, args.seed, log)
    log("결과: %s (results.csv, results_raw.csv, listen.html, answer_key.json, audio/)" % out_dir)
    log("들은 뒤: listen.html에서 [점수 내려받기] → python run_kit.py --score ratings.json")
    failures = sum(1 for r in result["raw"] if r["status"] != "ok")
    if failures:
        log("실패 %d번 (results_raw.csv의 status 칸)" % failures)
    return 0


if __name__ == "__main__":
    sys.exit(main())
