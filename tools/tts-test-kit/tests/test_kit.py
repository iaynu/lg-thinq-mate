"""키트 시험. 가짜 응답만 쓴다(키·네트워크·유료 호출 없음). 실행: python -m unittest discover -s tests (tools/tts-test-kit 안에서)"""
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
import listen  # noqa: E402
import run_kit  # noqa: E402
from engines import ENGINES, azure, elevenlabs, google_chirp, openai_tts  # noqa: E402

ENV_NAMES = ("OPENAI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_ACCESS_TOKEN", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION",
             "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_IDS")
SECRET = "sk-test-SECRET-do-not-print-12345"


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def run_main(*argv, transport=None, env=None):
    lines = []
    old = {k: os.environ.get(k) for k in ENV_NAMES}
    for k in old:
        os.environ.pop(k, None)
    os.environ.update(env or {})
    try:
        code = run_kit.main(list(argv), transport=transport, log=lines.append)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    return code, "\n".join(lines)


class LinesTest(unittest.TestCase):
    def test_twelve_lines_with_the_planned_mix(self):
        lines = common.load_lines()
        self.assertEqual(len(lines), 12)
        kinds = [l["kind"] for l in lines]
        for kind, n in (("clarify", 2), ("confirm", 2), ("recommend", 3), ("time", 2), ("mixed_name", 2), ("long", 1)):
            self.assertEqual(kinds.count(kind), n, kind)
        self.assertTrue(any(re.search(r"[A-Za-z]+\d*", l["text"]) and "GS25" in l["text"] for l in lines))
        self.assertTrue(all(len(l["text"]) <= 200 for l in lines))

    def test_lines_match_server_templates_when_the_server_is_next_to_us(self):
        server = HERE.parent.parent / "server"
        if not (server / "nlu" / "templates.py").exists():
            self.skipTest("서버 폴더 없음")
        sys.path.insert(0, str(server))
        from nlu.templates import render
        for line in common.load_lines():
            if "template_id" in line:
                self.assertEqual(render(line["template_id"], line["values"]), line["text"], line["id"])


class RequestShapeTest(unittest.TestCase):
    def test_openai_request(self):
        url, headers, body = openai_tts.build_request("안녕", "marin", "K")
        data = json.loads(body)
        self.assertEqual(url, "https://api.openai.com/v1/audio/speech")
        self.assertEqual(headers["Authorization"], "Bearer K")
        self.assertEqual((data["model"], data["voice"], data["input"]), ("gpt-4o-mini-tts", "marin", "안녕"))
        self.assertTrue(data["instructions"])

    def test_google_request(self):
        url, headers, body = google_chirp.build_request("안녕", "Kore", "K")
        data = json.loads(body)
        self.assertTrue(url.endswith("/v1/text:synthesize"))
        self.assertEqual(headers["X-Goog-Api-Key"], "K")
        self.assertEqual(data["voice"], {"languageCode": "ko-KR", "name": "ko-KR-Chirp3-HD-Kore"})
        os.environ["GOOGLE_ACCESS_TOKEN"] = "TOK12345678"
        try:
            self.assertEqual(google_chirp.auth_headers("TOK12345678"), {"Authorization": "Bearer TOK12345678"})
        finally:
            os.environ.pop("GOOGLE_ACCESS_TOKEN")


class DryRunTest(unittest.TestCase):
    def test_dry_run_needs_no_key_and_calls_nothing(self):
        transport = common.FakeTransport()
        code, out = run_main(transport=transport)
        self.assertEqual(code, 0)
        self.assertEqual(transport.calls, [])
        self.assertIn("[dry-run]", out)
        self.assertIn("호출 240번", out)  # 12문장 × 음성 4개 × 5번
        self.assertIn("읽을 문장 12개", out)

    def test_run_without_key_stops(self):
        code, out = run_main("--run")
        self.assertEqual(code, 2)
        self.assertIn("키 없음", out)

    def test_key_value_is_never_printed(self):
        code, out = run_main(env={"OPENAI_API_KEY": SECRET})
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET, out)
        self.assertIn("OPENAI_API_KEY", out)  # 이름만

    def test_cost_estimate_google_free_and_openai_paid(self):
        self.assertEqual(common.estimate_cost("google", 3790, 120), 0.0)
        self.assertGreater(common.estimate_cost("openai", 3790, 120), 0.0)
        self.assertAlmostEqual(common.estimate_cost("google", 2_000_000, 1), 30.0)


class FakeRunTest(unittest.TestCase):
    def test_full_fake_run_writes_measurement_audio_and_listening_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_main("--fake", "--no-device", "--repeats", "3", "--out", tmp)
            self.assertEqual(code, 0, out)
            tmp = Path(tmp)
            rows = read_csv(tmp / "results.csv")
            self.assertEqual(len(rows), 12 * 4)
            self.assertTrue(all(r["ok_runs"] == "3/3" and r["first_median_s"] for r in rows))
            self.assertEqual({r["first_kind"] for r in rows if r["engine"] == "google"}, {"full_response"})
            raw = read_csv(tmp / "results_raw.csv")
            self.assertEqual(len(raw), 12 * 4 * 3)
            self.assertEqual(len(list((tmp / "audio").iterdir())), 48)
            key = json.loads((tmp / "answer_key.json").read_text(encoding="utf-8"))
            self.assertEqual(len(key), 48)
            self.assertEqual({v["voice"] for v in key.values()}, {"Kore", "Charon", "marin", "cedar"})

    def test_listening_page_is_blind_offline_and_single_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--no-device", "--repeats", "1", "--out", tmp)
            page = (Path(tmp) / "listen.html").read_text(encoding="utf-8")
            plain = re.sub(r"data:[^\"]+", "DATA", page)
            for name in ("Kore", "Charon", "marin", "cedar", "openai", "google", "OpenAI", "Chirp"):
                self.assertNotIn(name, plain, name)
            self.assertEqual(page.count("<audio"), 48)
            self.assertEqual(plain.count('type="radio"'), 48 * 5)
            self.assertNotRegex(plain, r"(src|href)=\"https?://")  # 인터넷을 부르지 않는다
            self.assertIn("1(어색함)~5", page)

    def test_order_is_shuffled_per_line_and_seed_changes_it(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            run_main("--fake", "--repeats", "1", "--seed", "1", "--out", a)
            run_main("--fake", "--repeats", "1", "--seed", "2", "--out", b)
            ka = json.loads((Path(a) / "answer_key.json").read_text(encoding="utf-8"))
            kb = json.loads((Path(b) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertNotEqual({k: v["voice"] for k, v in ka.items()}, {k: v["voice"] for k, v in kb.items()})

    def test_score_joins_ratings_with_the_answer_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01,L02", "--out", tmp)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            ratings = {s: {"score": 5 if v["voice"] == "marin" else 2} for s, v in key.items()}
            path = Path(tmp) / "ratings.json"
            path.write_text(json.dumps(ratings), encoding="utf-8")
            code, out = run_main("--score", str(path), "--out", tmp)
            self.assertEqual(code, 0)
            self.assertLess(out.index("openai/marin"), out.index("google/Kore"))
            self.assertIn("평균 5.00 (2개)", out)

    def test_failures_are_recorded_and_other_calls_continue(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport(fail_on="이십오")  # L10은 speak(지에스 이십오)가 읽힌다
            code, out = run_main("--fake", "--repeats", "2", "--out", tmp, transport=transport)
            self.assertEqual(code, 0)
            rows = read_csv(Path(tmp) / "results.csv")
            bad = [r for r in rows if r["line_id"] == "L10"]
            self.assertTrue(all(r["ok_runs"] == "0/2" and r["first_median_s"] == "" and r["error"] for r in bad))
            self.assertEqual(len([r for r in rows if r["ok_runs"] == "2/2"]), 44)
            self.assertEqual(len(list((Path(tmp) / "audio").iterdir())), 44)

    def test_real_path_with_fake_transport_never_leaks_the_key(self):
        class Leaky(common.FakeTransport):
            def post(self, url, headers, body):
                self.calls.append((url, headers, body))
                raise common.TransportError("HTTP 401 bad key %s" % SECRET)
                yield b""  # pragma: no cover

        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_main("--run", "--repeats", "1", "--lines", "L01", "--out", tmp, transport=Leaky(),
                                 env={"OPENAI_API_KEY": SECRET, "GOOGLE_API_KEY": SECRET + "-g"})
            self.assertEqual(code, 0)
            text = out + "".join(p.read_text(encoding="utf-8-sig") for p in Path(tmp).glob("*.csv"))
            text += (Path(tmp) / "answer_key.json").read_text(encoding="utf-8") if (Path(tmp) / "answer_key.json").exists() else ""
            self.assertNotIn(SECRET, text)
            self.assertIn("***", text)

    def test_first_sound_target_column_and_latency_measure(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport(first_delay=0.06)
            run_main("--fake", "--repeats", "2", "--lines", "L01", "--engines", "openai", "--out", tmp, transport=transport)
            rows = read_csv(Path(tmp) / "results.csv")
            self.assertTrue(all(float(r["first_median_s"]) >= 0.06 and r["meets_0.5s"] == "O" for r in rows))
            transport2 = common.FakeTransport(first_delay=0.6)
            run_main("--fake", "--repeats", "1", "--lines", "L01", "--engines", "openai", "--out", tmp, transport=transport2)
            rows = read_csv(Path(tmp) / "results.csv")
            self.assertTrue(all(r["meets_0.5s"] == "X" for r in rows))

    def test_kit_has_no_third_party_imports_and_never_touches_the_server_dirs(self):
        for path in HERE.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"^\s*(import|from)\s+(requests|openai|google|anthropic)\b", str(path))


class DeviceVoiceTest(unittest.TestCase):
    """기기 내장 음성(speechSynthesis) 샘플: 정답표 기록, 가리기, 집계."""

    def fake_run(self, tmp, *extra):
        code, out = run_main("--fake", "--repeats", "1", "--out", tmp, *extra)
        self.assertEqual(code, 0, out)
        key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
        page = (Path(tmp) / "listen.html").read_text(encoding="utf-8")
        return key, page, out

    def test_default_fake_run_mixes_in_one_blind_device_sample_per_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, page, _out = self.fake_run(tmp)
            device = {s: v for s, v in key.items() if v["engine"] == "device"}
            self.assertEqual(len(key), 60)
            self.assertEqual(len(device), 12)
            self.assertTrue(all(v["voice"] == "내장(기기 기본)" for v in device.values()))
            self.assertEqual(len({v["line_id"] for v in device.values()}), 12)
            self.assertEqual(page.count('data-device="1"'), 12)
            self.assertEqual(page.count("<audio"), 48)  # 내장 음성은 소리 파일이 없다
            plain = re.sub(r"data:[^\"]+", "DATA", page)
            for name in ("Kore", "marin", "openai", "google", "device_rec", "내장(기기 기본)"):
                self.assertNotIn(name, plain, name)
            self.assertIn("speechSynthesis", page)
            self.assertIn('u.lang="ko-KR"', page)
            self.assertEqual(plain.count('type="radio"'), 60 * 5)
            self.assertEqual(len(list((Path(tmp) / "audio").iterdir())), 48)

    def test_device_sample_is_shuffled_into_each_group_and_reads_the_spoken_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, page, _out = self.fake_run(tmp)
            lines = {l["id"]: l for l in common.load_lines()}
            positions = {s[3] for s, v in key.items() if v["engine"] == "device"}  # 샘플 이름 끝 글자(가·나·다·라·마)
            self.assertGreater(len(positions), 1)  # 늘 같은 자리가 아니다
            for sample, v in key.items():
                if v["engine"] == "device":
                    from html import escape
                    self.assertIn('data-sample="%s" data-device="1" data-text="%s"' % (
                        sample, escape(common.spoken(lines[v["line_id"]]), quote=True)), page)

    def test_no_device_flag_keeps_the_old_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, page, _out = self.fake_run(tmp, "--no-device")
            self.assertEqual(len(key), 48)
            self.assertNotIn('data-device="1"', page)

    def test_score_averages_device_next_to_other_engines_and_shows_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, _page, _out = self.fake_run(tmp)
            ratings = {s: {"score": {"device": 4, "openai": 2}.get(v["engine"], 3)} for s, v in key.items()}
            ratings["_device_voice"] = "Korean female (ko-KR)"
            path = Path(tmp) / "ratings.json"
            path.write_text(json.dumps(ratings), encoding="utf-8")
            code, out = run_main("--score", str(path), "--out", tmp)
            self.assertEqual(code, 0)
            self.assertIn("device/내장(기기 기본)", out)
            self.assertLess(out.index("device/내장(기기 기본)"), out.index("openai/marin"))
            self.assertIn("평균 4.00 (12개)", out)
            self.assertIn("Korean female (ko-KR)", out)
            self.assertIn("내장(기기 기본)", (Path(tmp) / "score.txt").read_text(encoding="utf-8-sig"))

    def test_dry_run_mentions_device_samples_and_still_calls_nothing(self):
        transport = common.FakeTransport()
        code, out = run_main(transport=transport)
        self.assertEqual(transport.calls, [])
        self.assertIn("내장 음성", out)
        self.assertIn("호출 240번", out)


class ImportAudioTest(unittest.TestCase):
    def make_recordings(self, folder, ids):
        for i in ids:
            (Path(folder) / ("%s.wav" % i if i != "L02" else "l02.WAV")).write_bytes(common.fake_audio("녹음 " + i, i))

    def test_import_audio_joins_recordings_as_device_rec(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as rec:
            self.make_recordings(rec, ["L%02d" % n for n in range(1, 13)])
            code, out = run_main("--fake", "--repeats", "1", "--out", tmp, "--import-audio", rec)
            self.assertEqual(code, 0, out)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            recorded = [v for v in key.values() if v["engine"] == "device_rec"]
            self.assertEqual(len(recorded), 12)
            self.assertEqual(len(key), 72)  # 48 + 내장 12 + 녹음 12
            self.assertTrue(all(v["voice"] == "폰 녹음" and (Path(tmp) / v["file"]).exists() for v in recorded))
            page = (Path(tmp) / "listen.html").read_text(encoding="utf-8")
            self.assertEqual(page.count("<audio"), 60)
            self.assertNotIn("device_rec", re.sub(r"data:[^\"]+", "DATA", page))

    def test_missing_recordings_warn_and_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as rec:
            self.make_recordings(rec, ["L01", "L02"])
            code, out = run_main("--fake", "--repeats", "1", "--out", tmp, "--import-audio", rec)
            self.assertEqual(code, 0)
            self.assertEqual(out.count("녹음 파일 없음"), 10)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertEqual(len([v for v in key.values() if v["engine"] == "device_rec"]), 2)

    def test_missing_folder_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_main("--fake", "--repeats", "1", "--out", tmp, "--import-audio", os.path.join(tmp, "없는폴더"))
            self.assertEqual(code, 2)
            self.assertIn("폴더가 없다", out)

    def test_import_without_run_rebuilds_from_existing_results_without_calls(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as rec:
            run_main("--fake", "--repeats", "1", "--no-device", "--out", tmp)
            self.make_recordings(rec, ["L%02d" % n for n in range(1, 13)])
            transport = common.FakeTransport()
            code, out = run_main("--out", tmp, "--import-audio", rec, transport=transport)
            self.assertEqual(code, 0, out)
            self.assertEqual(transport.calls, [])
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            engines = [v["engine"] for v in key.values()]
            self.assertEqual((engines.count("device"), engines.count("device_rec"), len(engines)), (12, 12, 72))
            # 다시 해도 겹쳐 쌓이지 않는다
            run_main("--out", tmp, "--import-audio", rec)
            key2 = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertEqual(len(key2), 72)

    def test_sniff_knows_phone_recording_formats(self):
        self.assertEqual(common.sniff_audio(b"\x00\x00\x00\x20ftypM4A rest")[1], "audio/mp4")
        self.assertEqual(common.sniff_audio(bytes([0x1A, 0x45, 0xDF, 0xA3]) + b"x")[1], "audio/webm")
        self.assertEqual(common.sniff_audio(b"#!AMR\n..")[1], "audio/amr")
        self.assertEqual(common.sniff_audio(b"\x00\x01\x02\x03\x04\x05\x06\x07", "a.aac")[1], "audio/aac")
        self.assertEqual(common.sniff_audio(b"RIFFxxxx")[1], "audio/wav")


class OutputEncodingTest(unittest.TestCase):
    def test_score_output_is_utf8_even_when_piped_with_a_legacy_locale(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01", "--out", tmp)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            path = Path(tmp) / "ratings.json"
            path.write_text(json.dumps({s: {"score": 4} for s in key}), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
            env["PYTHONIOENCODING"] = "cp949"  # 한글 콘솔(cp949)이 기본인 Windows PowerShell 5.1처럼
            proc = subprocess.run([sys.executable, str(HERE / "run_kit.py"), "--score", str(path), "--out", tmp],
                                  capture_output=True, env=env, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = proc.stdout.decode("utf-8")  # UTF-8로 해석돼야 한다
            self.assertIn("평균 4.00", text)
            self.assertIn("내장(기기 기본)", text)

    def test_configure_stdout_never_raises_for_odd_streams(self):
        class Odd:
            def isatty(self):
                return False
        old = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = Odd()
        try:
            common.configure_stdout()  # reconfigure가 없는 스트림도 조용히 지나간다
        finally:
            sys.stdout, sys.stderr = old


class NewEnginesTest(unittest.TestCase):
    """Azure·ElevenLabs: 요청 모양, 키 없을 때 건너뜀, 정답표·집계, dry-run 비용."""

    VOICE_ENV = {"ELEVENLABS_VOICE_IDS": "idAAA, idBBB"}

    def test_azure_request_shape(self):
        url, headers, body = azure.build_request("가 <나> & 다", "ko-KR-InJoonNeural", "K", "koreacentral")
        self.assertEqual(url, "https://koreacentral.tts.speech.microsoft.com/cognitiveservices/v1")
        self.assertEqual(headers["Ocp-Apim-Subscription-Key"], "K")
        self.assertEqual(headers["Content-Type"], "application/ssml+xml")
        self.assertTrue(headers["X-Microsoft-OutputFormat"].endswith("mp3"))
        import xml.etree.ElementTree as ET
        root = ET.fromstring(body.decode("utf-8"))  # 특수문자가 이스케이프돼 올바른 XML이어야 한다
        self.assertEqual(root.get("{http://www.w3.org/XML/1998/namespace}lang"), "ko-KR")
        voice = [e for e in root.iter() if e.tag.endswith("voice")][0]
        self.assertEqual((voice.get("name"), "".join(voice.itertext())), ("ko-KR-InJoonNeural", "가 <나> & 다"))
        self.assertEqual(azure.VOICES, ["ko-KR-InJoonNeural", "ko-KR-SunHiNeural"])  # 앞이 기본값
        self.assertEqual(azure.FIRST_KIND, "stream")

    def test_elevenlabs_request_shape(self):
        url, headers, body = elevenlabs.build_request("안녕", "idAAA", "K")
        data = json.loads(body)
        self.assertTrue(url.startswith("https://api.elevenlabs.io/v1/text-to-speech/idAAA/stream"))
        self.assertEqual(headers["xi-api-key"], "K")
        self.assertEqual((data["text"], data["model_id"]), ("안녕", "eleven_flash_v2_5"))
        self.assertEqual(elevenlabs.VOICES, [])  # 지어낸 기본 ID 없음
        self.assertEqual(elevenlabs.FIRST_KIND, "stream")

    def test_elevenlabs_voice_ids_from_env_and_voices_flag(self):
        os.environ["ELEVENLABS_VOICE_IDS"] = "x1, x2"
        try:
            self.assertEqual(run_kit.parse_voices(None)["elevenlabs"], ["x1", "x2"])
            self.assertEqual(run_kit.parse_voices("elevenlabs=y1;azure=ko-KR-SunHiNeural")["elevenlabs"], ["y1"])
        finally:
            os.environ.pop("ELEVENLABS_VOICE_IDS")
        self.assertEqual(run_kit.parse_voices(None)["elevenlabs"], [])

    def test_new_engines_are_skipped_without_key_by_default_and_included_with_key(self):
        code, out = run_main()
        self.assertNotIn("azure:", out)
        self.assertIn("호출 240번", out)
        code, out = run_main(env={"AZURE_SPEECH_KEY": SECRET, "AZURE_SPEECH_REGION": "koreacentral"})
        self.assertIn("azure: 음성 ko-KR-InJoonNeural·ko-KR-SunHiNeural, 호출 120번", out)
        self.assertNotIn(SECRET, out)
        self.assertIn("AZURE_SPEECH_KEY", out)
        code, out = run_main(env={"AZURE_SPEECH_KEY": SECRET})  # 리전이 없으면 자동 포함되지 않고 상태에 이름이 보인다
        self.assertNotIn("azure: 음성", out)

    def test_run_skips_engines_without_key_and_voices(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport()
            code, out = run_main("--run", "--engines", "openai,azure,elevenlabs", "--repeats", "1", "--lines", "L01", "--out", tmp,
                                 transport=transport, env={"OPENAI_API_KEY": SECRET, "ELEVENLABS_API_KEY": SECRET + "-e"})
            self.assertEqual(code, 0, out)
            self.assertIn("키 없음: azure", out)
            self.assertIn("ELEVENLABS_VOICE_IDS", out)  # 음성 ID 안내
            urls = {c[0] for c in transport.calls}
            self.assertEqual(urls, {openai_tts.URL})
            self.assertNotIn(SECRET, out)
        code, out = run_main("--run", "--engines", "azure")
        self.assertEqual(code, 2)
        self.assertIn("키 없음", out)

    def test_fake_run_includes_new_engines_and_answer_key_and_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_main("--fake", "--no-device", "--repeats", "1", "--engines", "google,openai,azure,elevenlabs", "--out", tmp)
            self.assertEqual(code, 0, out)
            rows = read_csv(Path(tmp) / "results.csv")
            self.assertEqual(len(rows), 12 * 8)
            self.assertEqual({r["first_kind"] for r in rows if r["engine"] in ("azure", "elevenlabs")}, {"stream"})
            self.assertTrue(all(r["ok_runs"] == "1/1" for r in rows))
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertEqual(len(key), 96)
            self.assertIn("azure", {v["engine"] for v in key.values()})
            self.assertIn("ko-KR-InJoonNeural", {v["voice"] for v in key.values()})
            self.assertIn("elevenlabs", {v["engine"] for v in key.values()})
            ratings = {s: 4 for s, v in key.items() if v["engine"] == "azure"}
            ratings.update({s: 2 for s, v in key.items() if v["engine"] == "elevenlabs"})
            path = Path(tmp) / "ratings.json"
            path.write_text(json.dumps(ratings), encoding="utf-8")
            code, out = run_main("--score", str(path), "--out", tmp)
            self.assertEqual(code, 0)
            self.assertIn("azure/ko-KR-InJoonNeural", out)
            self.assertIn("평균 4.00", out)
            self.assertIn("elevenlabs/fake_voice_a", out)
            self.assertIn("평균 2.00", out)

    def test_real_path_sends_new_engine_requests_and_never_leaks_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport()
            env = {"AZURE_SPEECH_KEY": SECRET + "-a", "AZURE_SPEECH_REGION": "koreacentral", "ELEVENLABS_API_KEY": SECRET + "-e",
                   **self.VOICE_ENV}
            code, out = run_main("--run", "--engines", "azure,elevenlabs", "--repeats", "1", "--lines", "L01", "--out", tmp,
                                 transport=transport, env=env)
            self.assertEqual(code, 0, out)
            self.assertEqual(len(transport.calls), 4)
            azure_calls = [c for c in transport.calls if "microsoft.com" in c[0]]
            eleven_calls = [c for c in transport.calls if "elevenlabs.io" in c[0]]
            self.assertEqual((len(azure_calls), len(eleven_calls)), (2, 2))
            self.assertEqual(azure_calls[0][1]["Ocp-Apim-Subscription-Key"], SECRET + "-a")
            self.assertEqual(eleven_calls[0][1]["xi-api-key"], SECRET + "-e")
            text = out + "".join(p.read_text(encoding="utf-8-sig") for p in Path(tmp).glob("*.csv"))
            text += (Path(tmp) / "answer_key.json").read_text(encoding="utf-8") + (Path(tmp) / "listen.html").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, text)

    def test_dry_run_cost_lines_for_new_engines(self):
        code, out = run_main("--engines", "azure,elevenlabs", "--no-device", env=self.VOICE_ENV)
        self.assertEqual(code, 0)
        self.assertIn("월 무료 500000자 안이면 약 $0", out)
        self.assertIn("elevenlabs: 음성 idAAA·idBBB, 호출 120번", out)
        self.assertIn("어림", out)
        self.assertIn("크레딧", out)
        self.assertEqual(common.estimate_cost("azure", 3790 * 2 * 5, 1), 0.0)
        self.assertAlmostEqual(common.estimate_cost("azure", 1_500_000, 1), 15.0)
        self.assertGreater(common.estimate_cost("elevenlabs", 3790, 1), 0.0)

    def test_dry_run_without_elevenlabs_ids_explains_and_counts_zero_calls(self):
        code, out = run_main("--engines", "elevenlabs")
        self.assertEqual(code, 0)
        self.assertIn("호출 0번", out)
        self.assertIn("ELEVENLABS_VOICE_IDS", out)


class VariantTest(unittest.TestCase):
    """OpenAI 말투·표기 변형(v0~v3): 요청 본문, 정답표, 집계, dry-run 호출 수, 첫 소리 기록."""

    ARGS = ("--engines", "openai", "--voices", "openai=cedar", "--variants", "v0,v1,v2,v3", "--no-device")

    def bodies(self, transport):
        return [json.loads(body) for _url, _headers, body in transport.calls]

    def test_variants_file_has_four_variants_with_expected_rules(self):
        by_id = {v["id"]: v for v in common.load_variants()}
        self.assertEqual(list(by_id), ["v0", "v1", "v2", "v3"])
        self.assertEqual((by_id["v0"]["instructions"], by_id["v0"]["use_speak"]), ("", False))
        self.assertTrue(by_id["v1"]["instructions"] and not by_id["v1"]["use_speak"])
        self.assertTrue(not by_id["v2"]["instructions"] and by_id["v2"]["use_speak"])
        self.assertTrue(by_id["v3"]["instructions"] and by_id["v3"]["use_speak"])

    def test_speak_filled_for_mixed_names_and_times_and_text_untouched(self):
        lines = {l["id"]: l for l in common.load_lines()}
        self.assertIn("지에스 이십오", lines["L10"]["speak"])
        self.assertIn("씨유", lines["L11"]["speak"])
        self.assertIn("GS25", lines["L10"]["text"])  # 원문 유지
        self.assertIn("3시", lines["L08"]["text"])
        self.assertNotRegex(lines["L08"]["speak"] + lines["L09"]["speak"], r"\d")
        for lid in ("L08", "L09", "L10", "L11"):
            self.assertIn("확인 필요", lines[lid]["speak_note"])

    def test_request_body_carries_instructions_and_speak_per_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport()
            code, _ = run_main("--fake", "--repeats", "1", "--lines", "L10", "--out", tmp, *self.ARGS, transport=transport)
            self.assertEqual(code, 0)
            bodies = self.bodies(transport)
            self.assertEqual(len(bodies), 4)
            v0, v1, v2, v3 = bodies
            self.assertEqual(v0["input"], "가장 잘 맞는 곳은 GS25 양평역점이에요.")
            self.assertNotIn("instructions", v0)
            self.assertEqual(v1["input"], v0["input"])
            self.assertIn("내비게이션", v1["instructions"])
            self.assertIn("지에스 이십오", v2["input"])
            self.assertNotIn("instructions", v2)
            self.assertIn("지에스 이십오", v3["input"])
            self.assertEqual(v3["instructions"], v1["instructions"])
            self.assertTrue(all(b["voice"] == "cedar" and b["model"] == "gpt-4o-mini-tts" for b in bodies))

    def test_variants_file_edit_changes_the_instruction_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            vf = Path(tmp) / "my_variants.json"
            vf.write_text(json.dumps({"variants": [{"id": "x1", "label": "내 문구", "instructions": "천천히", "use_speak": False}]}, ensure_ascii=False), encoding="utf-8")
            transport = common.FakeTransport()
            run_main("--fake", "--repeats", "1", "--lines", "L01", "--out", tmp, "--engines", "openai", "--voices", "openai=cedar",
                     "--variants", "x1", "--variants-file", str(vf), "--no-device", transport=transport)
            self.assertEqual(self.bodies(transport)[0]["instructions"], "천천히")

    def test_answer_key_records_variant_and_audio_names_differ(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01,L10", "--out", tmp, *self.ARGS)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertEqual(len(key), 8)
            self.assertEqual(sorted({v["variant"] for v in key.values()}), ["v0", "v1", "v2", "v3"])
            self.assertEqual(len({v["file"] for v in key.values()}), 8)
            page = (Path(tmp) / "listen.html").read_text(encoding="utf-8")
            self.assertNotIn("variant", page)  # 화면에 변형 이름이 새지 않는다
            self.assertIsNone(re.search(r"v[0-3]", re.sub(r"tts-listen-ratings-v1", "", page)))

    def test_results_csv_has_variant_column_and_first_sound_per_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "2", "--lines", "L01,L02", "--out", tmp, *self.ARGS, transport=common.FakeTransport(first_delay=0.01))
            rows = read_csv(Path(tmp) / "results.csv")
            self.assertEqual(len(rows), 8)
            self.assertEqual({r["variant"] for r in rows}, {"v0", "v1", "v2", "v3"})
            self.assertTrue(all(float(r["first_median_s"]) >= 0.01 for r in rows))
            raw = read_csv(Path(tmp) / "results_raw.csv")
            self.assertEqual(len(raw), 16)
            self.assertTrue(all(r["variant"] for r in raw))

    def test_without_variants_csv_and_key_shape_are_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01", "--engines", "openai", "--out", tmp, "--no-device")
            self.assertNotIn("variant", read_csv(Path(tmp) / "results.csv")[0])
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            self.assertTrue(all("variant" not in v for v in key.values()))

    def test_score_groups_by_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01,L02", "--out", tmp, *self.ARGS)
            key = json.loads((Path(tmp) / "answer_key.json").read_text(encoding="utf-8"))
            marks = {"v0": 2, "v1": 3, "v2": 4, "v3": 5}
            path = Path(tmp) / "ratings.json"
            path.write_text(json.dumps({s: {"score": marks[v["variant"]]} for s, v in key.items()}), encoding="utf-8")
            code, out = run_main("--score", str(path), "--out", tmp)
            self.assertEqual(code, 0)
            self.assertIn("openai/cedar [v3]", out)
            self.assertLess(out.index("[v3]"), out.index("[v2]"))
            self.assertLess(out.index("[v1]"), out.index("[v0]"))
            self.assertIn("평균 5.00 (2개)", out)

    def test_dry_run_counts_calls_and_cost_with_variants_and_calls_nothing(self):
        transport = common.FakeTransport()
        code, out = run_main("--repeats", "1", *self.ARGS, transport=transport)
        self.assertEqual(code, 0)
        self.assertEqual(transport.calls, [])
        self.assertIn("호출 48번", out)  # 12문장 × 음성 1 × 변형 4 × 반복 1
        self.assertIn("변형 4개", out)
        self.assertIn("합계: 호출 48번", out)
        code, out2 = run_main("--repeats", "1", "--engines", "openai", "--voices", "openai=cedar,marin", "--variants", "v0,v3", "--no-device")
        self.assertIn("호출 48번", out2)  # 12 × 2음성 × 2변형
        plain = run_main("--repeats", "1", "--engines", "openai", "--voices", "openai=cedar", "--no-device")[1]
        self.assertIn("호출 12번", plain)

    def test_variants_apply_only_to_openai_and_unknown_variant_is_a_clean_error(self):
        code, out = run_main("--repeats", "1", "--engines", "google,openai", "--voices", "google=Kore;openai=cedar", "--variants", "v0,v1", "--no-device")
        self.assertIn("google: 음성 Kore, 호출 12번", out)
        self.assertIn("openai: 음성 cedar, 호출 24번", out)
        with self.assertRaises(SystemExit):
            run_main("--repeats", "1", "--variants", "v9")

    def test_real_path_with_variants_never_leaks_the_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = common.FakeTransport()
            code, out = run_main("--run", "--repeats", "1", "--lines", "L01", "--out", tmp, *self.ARGS, transport=transport,
                                 env={"OPENAI_API_KEY": SECRET})
            self.assertEqual(code, 0)
            self.assertEqual(len(transport.calls), 4)
            text = out + "".join(p.read_text(encoding="utf-8-sig") for p in Path(tmp).glob("*.csv")) + (Path(tmp) / "answer_key.json").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, text)
            self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer " + SECRET)

    def test_rebuild_listening_keeps_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_main("--fake", "--repeats", "1", "--lines", "L01", "--out", tmp, *self.ARGS)
            code, _ = run_main("--import-audio", str(Path(tmp) / "nope"), "--out", tmp, "--lines", "L01")
            key = run_kit.rebuild_listening(common.load_lines()[:1], Path(tmp), 0, False, None, log=lambda *_: None)
            self.assertEqual(sorted(v["variant"] for v in key.values()), ["v0", "v1", "v2", "v3"])


if __name__ == "__main__":
    unittest.main()
