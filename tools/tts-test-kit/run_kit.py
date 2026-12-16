"""TTS 청취 테스트 키트. 기본은 dry-run(부를 문장·글자 수·예상 호출 수·예상 비용만 출력, 아무것도 부르지 않음).

  python run_kit.py                       # dry-run
  python run_kit.py --fake                # 가짜 응답으로 끝까지(측정·파일 저장·듣기 화면). 키 필요 없음
  python run_kit.py --run                 # 실제 호출(키 필요, 유료). 주인이 직접 한다
  python run_kit.py --score ratings.json  # 듣고 낸 점수를 정답표와 합쳐 엔진·음성별 평균
  python run_kit.py --import-audio 폴더   # 폰으로 녹음한 L01.* ~ L12.*를 듣기 화면에 더한다(호출 없음)

듣기 화면에는 기본으로 "내장 음성"(열린 기기의 speechSynthesis)도 섞인다. 빼려면 --no-device.

키는 환경 변수로만 읽는다(OPENAI_API_KEY, GOOGLE_API_KEY 또는 GOOGLE_ACCESS_TOKEN, AZURE_SPEECH_KEY+AZURE_SPEECH_REGION,
ELEVENLABS_API_KEY). 출력·로그·파일에 키 값은 남지 않는다.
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
    p.add_argument("--engines", default=None,
                   help="쉼표로: google, openai, azure, elevenlabs. 안 주면 google,openai + 키가 있는 azure·elevenlabs. 키 없는 엔진은 건너뜀")
    p.add_argument("--voices", default=None, help="엔진별 음성 덮어쓰기. 예: google=Kore,Puck;openai=marin,cedar;azure=ko-KR-SunHiNeural;elevenlabs=<id>,<id>")
    p.add_argument("--variants", default=None,
                   help="OpenAI 말투·표기 변형(variants.json의 id, 쉼표). 예: v0,v1,v2,v3. 안 주면 변형 없이 기존 동작. openai 엔진에만 적용")
    p.add_argument("--variants-file", default=None, help="변형 파일(기본 variants.json)")
    p.add_argument("--lines", default=None, help="이 id들만(쉼표). 기본은 lines.json 전체")
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="문장마다 반복(기본 5, 중앙값)")
    p.add_argument("--out", default=None, help="결과 폴더(기본 tools/tts-test-kit/out, 저장소에 올라가지 않는다)")
    p.add_argument("--seed", type=int, default=0, help="가려 듣기 순서 섞기 씨앗")
    p.add_argument("--no-device", action="store_true", help="듣기 화면에 기기 내장 음성(speechSynthesis) 샘플을 넣지 않는다")
    p.add_argument("--import-audio", default=None, metavar="폴더",
                   help="폰으로 녹음한 L01.* ~ L12.* 파일을 engine=device_rec로 듣기 화면에 더한다. --run/--fake 없이 쓰면 out/의 기존 결과에 더해 화면만 다시 만든다")
    p.add_argument("--score", default=None, metavar="ratings.json", help="내려받은 점수 파일을 정답표와 합친다")
    return p.parse_args(argv)


def parse_voices(spec: Optional[str]) -> Dict[str, List[str]]:
    voices = {name: (list(mod.default_voices()) if hasattr(mod, "default_voices") else list(mod.VOICES))
              for name, mod in ENGINES.items()}
    if spec:
        for part in spec.split(";"):
            if "=" not in part:
                raise SystemExit("--voices 모양이 틀렸다: " + part)
            engine, names = part.split("=", 1)
            if engine.strip() not in ENGINES:
                raise SystemExit("모르는 엔진: " + engine)
            voices[engine.strip()] = [n.strip() for n in names.split(",") if n.strip()]
    return voices


def default_engines() -> List[str]:
    """기본 엔진: google·openai(키 없으면 건너뜀) + 키가 이미 설정된 새 엔진(azure·elevenlabs)."""
    have = common.engines_with_keys()
    return list(common.DEFAULT_ENGINES) + [e for e in common.NEW_ENGINES if e in have]


def pick_lines(lines: List[Dict], ids: Optional[str]) -> List[Dict]:
    if not ids:
        return lines
    want = [i.strip() for i in ids.split(",") if i.strip()]
    missing = [i for i in want if i not in {l["id"] for l in lines}]
    if missing:
        raise SystemExit("lines.json에 없는 id: " + ", ".join(missing))
    return [l for l in lines if l["id"] in want]


def pick_variants(spec: Optional[str], path: Optional[str] = None) -> Optional[List[Dict]]:
    """--variants 값을 변형 목록으로. 안 주면 None(변형 없음 = 기존 동작)."""
    if not spec:
        return None
    available = common.load_variants(Path(path) if path else None)
    want = [i.strip() for i in spec.split(",") if i.strip()]
    missing = [i for i in want if i not in {v["id"] for v in available}]
    if missing:
        raise SystemExit("variants.json에 없는 변형: %s (있는 것: %s)" % (", ".join(missing), ", ".join(v["id"] for v in available)))
    by_id = {v["id"]: v for v in available}
    return [by_id[i] for i in dict.fromkeys(want)]


def _variants_for(engine: str, variants: Optional[List[Dict]]) -> List[Optional[Dict]]:
    """엔진이 돌릴 변형들: 변형은 openai에만 적용, 나머지 엔진은 변형 없이 한 번(None)."""
    return list(variants) if variants and engine == "openai" else [None]


def plan(lines, engines, voices, repeats, variants: Optional[List[Dict]] = None) -> Dict:
    """부를 계획: 엔진별 호출 수·글자 수·예상 비용. 변형이 있으면 openai는 변형 수만큼 곱해진다(지시문 글자도 보내는 글에 든다)."""
    out = {}
    for engine in engines:
        n_voice = len(voices[engine])
        calls = chars = 0
        for variant in _variants_for(engine, variants):
            chars_once = sum(len(common.text_for(l, variant)) for l in lines)
            instr_once = len(variant["instructions"]) * len(lines) if variant else 0
            calls += len(lines) * n_voice * repeats
            chars += (chars_once + instr_once) * n_voice * repeats
        out[engine] = {"voices": voices[engine], "calls": calls, "chars": chars,
                       "cost_usd": common.estimate_cost(engine, chars, calls),
                       "variants": [v["id"] for v in variants] if variants and engine == "openai" else []}
    return out


def print_plan(lines, engines, voices, repeats, log=print, device: bool = True, variants: Optional[List[Dict]] = None) -> Dict:
    p = plan(lines, engines, voices, repeats, variants)
    log("[dry-run] 아무것도 부르지 않았다. 실제로 부르려면 --run (가짜 연습은 --fake)")
    log("읽을 문장 %d개, 문장 글자 합 %d자, 반복 %d번" % (len(lines), sum(len(common.spoken(l)) for l in lines), repeats))
    for l in lines:
        log("  %s [%s] %d자: %s" % (l["id"], l.get("kind", ""), len(common.spoken(l)), common.spoken(l)))
    if variants:
        log("변형(openai만): " + ", ".join("%s=%s%s" % (v["id"], v["label"], "" if v["instructions"] else "") for v in variants))
        for v in variants:
            log("  %s: 지시문 %s, 표기 %s" % (v["id"], ("%d자" % len(v["instructions"])) if v["instructions"] else "없음",
                                           "speak 사용" if v["use_speak"] else "text 그대로"))
    log("키 상태: " + ", ".join("%s %s" % (k, v) for k, v in common.key_status().items() if k in engines))
    total_calls = total_cost = 0
    for engine in engines:
        e = p[engine]
        if not e["voices"]:
            log("%s: 음성 없음, 호출 0번. %s" % (engine, getattr(ENGINES[engine], "NO_VOICE_HELP", "음성을 --voices로 넣으세요")))
            continue
        note = {"google": " (월 무료량 안이면 0)",
                "azure": " (월 무료 %d자 안이면 약 $0)" % common.PRICE["azure_free_chars_per_month"]}.get(engine, "")
        if engine == "elevenlabs":
            note = " (어림: 크레딧 약 %d개 사용, 요금제별 크레딧 단가를 가정한 값이라 실제와 다를 수 있음)" % round(
                common.elevenlabs_credits(e["chars"]))
        if e["variants"]:
            note += " (변형 %d개 × 문장 %d × 음성 %d × 반복 %d, 지시문 글자 포함)" % (
                len(e["variants"]), len(lines), len(e["voices"]), repeats)
        log("%s: 음성 %s, 호출 %d번, 보낼 글자 %d자, 예상 비용 약 $%.3f%s" % (
            engine, "·".join(e["voices"]), e["calls"], e["chars"], e["cost_usd"], note))
        total_calls += e["calls"]
        total_cost += e["cost_usd"]
    if device:
        log("내장 음성: 듣기 화면에 %d문장을 기기(speechSynthesis)가 직접 읽는 샘플로 넣는다(호출·비용 없음, --no-device로 뺀다)" % len(lines))
    log("합계: 호출 %d번, 예상 비용 약 $%.3f (어림. 가격·계산식은 README)" % (total_calls, total_cost))
    return p


def device_clips(lines: List[Dict]) -> List[Dict]:
    """기기 내장 음성 조각: 소리 파일 없이, 듣기 화면이 열린 기기가 spoken(line)을 직접 읽는다."""
    return [{"line_id": l["id"], "text": l["text"], "speak": common.spoken(l), "engine": listen.DEVICE_ENGINE,
             "voice": listen.DEVICE_VOICE, "file": ""} for l in lines]


def run_all(lines, engines, voices, repeats, transport, keys: Dict[str, str], out_dir: Path, seed: int, log=print,
            device: bool = True, import_dir: Optional[Path] = None, variants: Optional[List[Dict]] = None) -> Dict:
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
          for variant in _variants_for(engine, variants):
            vid = variant["id"] if variant else ""
            extra = {"instructions": variant["instructions"]} if variant else {}
            for line in lines:
                text = common.text_for(line, variant)
                firsts, totals = [], []
                saved: Optional[str] = None
                errors: List[str] = []
                for run in range(1, repeats + 1):
                    try:
                        first, total, audio = mod.synth(transport, text, voice, keys.get(engine, ""), **extra)
                    except common.TransportError as error:
                        msg = common.redact(str(error), secrets)
                        errors.append(msg)
                        raw_rows.append(_vrow({"line_id": line["id"], "engine": engine, "voice": voice, "run": run,
                                               "first_s": "", "total_s": "", "audio_bytes": "", "status": "error: " + msg[:120]},
                                              vid, variants))
                        continue
                    firsts.append(first)
                    totals.append(total)
                    raw_rows.append(_vrow({"line_id": line["id"], "engine": engine, "voice": voice, "run": run,
                                           "first_s": "%.3f" % first, "total_s": "%.3f" % total, "audio_bytes": len(audio), "status": "ok"},
                                          vid, variants))
                    if saved is None:
                        ext, _mime = common.sniff_audio(audio)
                        saved = "audio/%s_%s_%s%s.%s" % (line["id"], engine, voice, ("_" + vid) if vid else "", ext)
                        (out_dir / saved).write_bytes(audio)
                med_first = statistics.median(firsts) if firsts else None
                summary_rows.append(_vrow({
                    "line_id": line["id"], "kind": line.get("kind", ""), "chars": len(text), "engine": engine, "voice": voice,
                    "first_kind": mod.FIRST_KIND, "ok_runs": "%d/%d" % (len(firsts), repeats),
                    "first_median_s": "" if med_first is None else "%.3f" % med_first,
                    "total_median_s": "" if not totals else "%.3f" % statistics.median(totals),
                    "meets_%.1fs" % TARGET_FIRST_S: "" if med_first is None else ("O" if med_first <= TARGET_FIRST_S else "X"),
                    "error": (errors[0][:120] if errors else "")}, vid, variants))
                if saved:
                    clip = {"line_id": line["id"], "text": line["text"], "engine": engine, "voice": voice, "file": saved}
                    if vid:
                        clip["variant"] = vid
                    clips.append(clip)
                log("%s %s/%s%s: 첫 소리 %s초, 전체 %s초 (%d/%d번 성공)" % (
                    line["id"], engine, voice, (" [%s]" % vid) if vid else "", summary_rows[-1]["first_median_s"] or "-",
                    summary_rows[-1]["total_median_s"] or "-", len(firsts), repeats))
    _write_csv(out_dir / "results.csv", summary_rows)
    _write_csv(out_dir / "results_raw.csv", raw_rows)
    if device:
        clips.extend(device_clips(lines))
    if import_dir:
        recorded, warnings = common.import_recordings(import_dir, lines, out_dir)
        clips.extend(recorded)
        for w in warnings:
            log("[녹음 가져오기] " + w)
        log("[녹음 가져오기] %d개 (engine=device_rec)" % len(recorded))
    key = listen.build(clips, out_dir, seed) if clips else {}
    return {"summary": summary_rows, "raw": raw_rows, "clips": len(clips), "key": key}


def _vrow(row: Dict, vid: str, variants: Optional[List[Dict]]) -> Dict:
    """변형을 쓰는 실행에서만 variant 칸을 맨 뒤에 더한다(안 쓰면 기존 CSV 모양 그대로)."""
    if variants:
        row["variant"] = vid
    return row


def _write_csv(path: Path, rows: List[Dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:  # 엑셀에서 한글이 깨지지 않게 BOM
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def rebuild_listening(lines, out_dir: Path, seed: int, device: bool, import_dir: Optional[Path], log=print) -> Dict:
    """호출 없이: out/answer_key.json의 기존 소리에 내장 음성·녹음을 더해 listen.html과 정답표를 다시 만든다.

    샘플 이름(S01가 …)이 바뀔 수 있으니 점수를 매기기 전에 하세요(브라우저에 저장된 점수와 어긋남).
    """
    key_path = out_dir / "answer_key.json"
    old = json.loads(key_path.read_text(encoding="utf-8")) if key_path.exists() else {}
    wanted = {l["id"]: l for l in lines}
    clips: List[Dict] = []
    for entry in old.values():
        if entry["engine"] in (listen.DEVICE_ENGINE, listen.RECORDED_ENGINE) or not entry.get("file"):
            continue
        if entry["line_id"] in wanted and (out_dir / entry["file"]).exists():
            old_clip = {"line_id": entry["line_id"], "text": wanted[entry["line_id"]]["text"], "engine": entry["engine"],
                        "voice": entry["voice"], "file": entry["file"]}
            if entry.get("variant"):
                old_clip["variant"] = entry["variant"]
            clips.append(old_clip)
    if device:
        clips.extend(device_clips(lines))
    recorded, warnings = common.import_recordings(import_dir, lines, out_dir) if import_dir else ([], [])
    clips.extend(recorded)
    for w in warnings:
        log("[녹음 가져오기] " + w)
    log("[녹음 가져오기] %d개 (engine=device_rec), 기존 소리 %d개 유지" % (len(recorded), len(clips) - len(recorded) - (len(lines) if device else 0)))
    return listen.build(clips, out_dir, seed) if clips else {}


def engine_keys(engines: List[str]) -> Dict[str, str]:
    keys = {}
    for engine in engines:
        if any(not os.environ.get(n) for n in common.EXTRA_ENV.get(engine, [])):
            continue  # 리전 같은 필수 값이 없으면 키가 없는 것과 같다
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
        ratings = json.loads(Path(args.score).read_text(encoding="utf-8"))
        rows = listen.score(ratings, key)
        report = ["엔진/음성별 자연스러움 평균(높은 순):"]
        for r in rows:
            report.append("  %-22s 평균 %.2f (%d개)" % (r["voice"], r["mean"], r["n"]))
        if isinstance(ratings.get("_device_voice"), str):
            report.append("내장 음성(기기가 읽은 목소리): " + ratings["_device_voice"])
        for line in report:
            log(line)
        try:  # 콘솔 글자 깨짐에 대비해 같은 내용을 UTF-8(BOM) 파일로도 남긴다(메모장·엑셀에서 열림)
            (out_dir / "score.txt").write_text("\n".join(report) + "\n", encoding="utf-8-sig")
            log("같은 내용: %s (UTF-8)" % (out_dir / "score.txt"))
        except OSError:
            pass
        return 0
    engines = [e.strip() for e in args.engines.split(",") if e.strip()] if args.engines else default_engines()
    for e in engines:
        if e not in ENGINES:
            log("모르는 엔진: %s (%s)" % (e, ", ".join(ENGINES)))
            return 2
    voices = parse_voices(args.voices)
    lines = pick_lines(common.load_lines(), args.lines)
    if args.repeats < 1:
        log("--repeats는 1 이상")
        return 2
    try:
        variants = pick_variants(args.variants, args.variants_file)
    except (ValueError, OSError) as error:
        log("변형 파일을 읽지 못했다: %s" % error)
        return 2
    if variants and "openai" not in engines:
        log("[알림] --variants는 openai 엔진에만 적용된다. 이번 엔진 목록(%s)에 openai가 없어 변형은 쓰이지 않는다." % ", ".join(engines))
        variants = None
    device = not args.no_device
    import_dir = Path(args.import_audio) if args.import_audio else None
    if not args.run and not args.fake:
        if import_dir:
            try:
                key = rebuild_listening(lines, out_dir, args.seed, device, import_dir, log)
            except ValueError as error:
                log(str(error))
                return 2
            log("듣기 화면 다시 만듦: %s (샘플 %d개)" % (out_dir / "listen.html", len(key)))
            return 0
        print_plan(lines, engines, voices, args.repeats, log, device, variants)
        return 0
    if args.fake:
        use = transport or common.FakeTransport()
        keys = {e: "fake-key" for e in engines}
        for e in engines:
            if not voices[e]:  # 음성 ID가 없는 엔진(elevenlabs)도 연습은 되게 가짜 이름을 쓴다
                voices[e] = ["fake_voice_a", "fake_voice_b"]
        log("[가짜 모드] 키·네트워크 없이 돈다. 지연 숫자는 의미 없다.")
    else:
        keys = engine_keys(engines)
        missing = [e for e in engines if e not in keys]
        if missing:
            log("키 없음: %s. 환경 변수 이름은 README 참고. 이 엔진은 건너뜁니다. (연습은 --fake, 계획 보기는 --run 없이)" % ", ".join(
                "%s(%s)" % (e, " 또는 ".join(common.KEY_ENV[e] + common.EXTRA_ENV.get(e, []))) for e in missing))
            engines = [e for e in engines if e in keys]
        for e in list(engines):
            if not voices[e]:
                log("%s: %s" % (e, getattr(ENGINES[e], "NO_VOICE_HELP", "음성이 없다")))
                engines.remove(e)
        if not engines:
            log("부를 엔진이 없다.")
            return 2
        use = transport or common.UrlTransport()
        print_plan(lines, engines, voices, args.repeats, log, device, variants)
        log("--run: 지금부터 실제로 부른다(유료).")
    try:
        result = run_all(lines, engines, voices, args.repeats, use, keys, out_dir, args.seed, log, device, import_dir, variants)
    except ValueError as error:
        log(str(error))
        return 2
    log("결과: %s (results.csv, results_raw.csv, listen.html, answer_key.json, audio/)" % out_dir)
    log("들은 뒤: listen.html에서 [점수 내려받기] → python run_kit.py --score ratings.json")
    failures = sum(1 for r in result["raw"] if r["status"] != "ok")
    if failures:
        log("실패 %d번 (results_raw.csv의 status 칸)" % failures)
    return 0


if __name__ == "__main__":
    common.configure_stdout()
    sys.exit(main())
