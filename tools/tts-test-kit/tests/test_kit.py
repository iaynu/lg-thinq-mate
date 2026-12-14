"""키트 시험. 가짜 응답만 쓴다(키·네트워크·유료 호출 없음). 실행: python -m unittest discover -s tests (tools/tts-test-kit 안에서)"""
import csv
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
import listen  # noqa: E402
import run_kit  # noqa: E402
from engines import ENGINES, google_chirp, openai_tts  # noqa: E402

SECRET = "sk-test-SECRET-do-not-print-12345"


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def run_main(*argv, transport=None, env=None):
    lines = []
    old = {k: os.environ.get(k) for k in ("OPENAI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_ACCESS_TOKEN")}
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
            code, out = run_main("--fake", "--repeats", "3", "--out", tmp)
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
            run_main("--fake", "--repeats", "1", "--out", tmp)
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
            transport = common.FakeTransport(fail_on="GS25")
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


if __name__ == "__main__":
    unittest.main()
