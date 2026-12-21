"""서버 TTS 실제 호출 시험. `python -m scripts.tts_smoke` (server/ 에서).

- 기본은 호출 없이 계획과 비용 어림만 보여 준다. 실제로 OpenAI를 부르려면 --run을 준다.
  턴은 소리를 기다리지 않는다(speech_id를 바로 준다). --timeout-s로 소리 받기(GET)가 만드는 중인 소리를 기다리는
  시간을 고른다(0.1~3.5초, 기본 3.5초, TTS_GET_WAIT_S). 시간을 넘긴 호출도 뒤에서 끝까지 받아 캐시에 넣는다(마감
  4초). 시험 끝에 진행 중 호출이 끝나기를 잠깐 기다린다.
- OpenAI 호출마다 연결 시간(TCP+TLS)과 전체 시간을 따로 찍는다(연결 재사용이 필요한지 정하려는 측정, engine.timing_hook).
- 키는 환경 변수 OPENAI_API_KEY에서만 읽는다. 값은 어디에도 출력·저장하지 않고, 있는지만 말한다.
- 시험은 서버 경로 그대로다: 앱을 이 프로세스 안에서 TestClient로 띄우고(TTS_ENGINE=openai), 세션마다
  고정 대사가 나오는 턴("여행 모드")을 --repeat번 보내고, 장소 이름이 들어가는 턴("양평")을 한 번 보낸다.
  턴의 speech_id, GET /v1/speech/{id}의 응답, 턴 접수부터 응답 상태까지 걸린 시간, 캐시 적중을 잰다.
- LLM은 켜지 않는다(ANTHROPIC_API_KEY·LLM_ENABLED·NLU_PROVIDER·STT_ENGINE을 이 프로세스에서만 지운다).
  미리 만든 소리(TTS_PREGEN_DIR)도 이 시험에서는 올리지 않는다(처음 호출을 재려고).
  말 이해는 규칙이 맡는다. 외부 호출은 TTS 하나다(STUB_MODE=m3,m7: 영상·장소 외부 연결은 stub).
- 결과는 --out 폴더(기본 server/tts_smoke_out, .gitignore 대상)에 fixed.mp3·place.mp3·summary.txt로 남긴다.
"""

import argparse
import logging
import os
import statistics
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

from scripts import keyenv, pregen_tts  # 비용 어림의 단가를 같이 쓴다(단가는 [확인 필요])
from tts import config, engine as tts_engine
from tts.sentences import split_sentences

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "tts_smoke_out"
FIXED_TURN = "여행 모드"  # 장소 이름이 없는 고정 대사가 나온다
PLACE_TURN = "양평"  # 장소 이름이 들어간 대사가 나온다(목적지 답)
EXPECTED_FIXED = "누구와 함께 가세요?"  # 비용 어림용(실제 글은 서버가 정한다)
EXPECTED_PLACE = "양평, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"
STUB_MODE_VALUE = "m3,m7"  # 영상(m3)·장소(m7)의 외부 연결은 stub. 말 이해(m2)는 규칙으로 돈다
OFF_NAMES = ("ANTHROPIC_API_KEY", "LLM_ENABLED", "NLU_PROVIDER", "STT_ENGINE",  # LLM·OpenAI 말 이해·서버 STT를 끈다
             "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS")  # 미리 만든 소리도 올리지 않는다(처음 호출을 잰다)
DEFAULT_REPEAT = 5
MAX_REPEAT = 20
MAX_USD = 0.05  # 이보다 비싸게 어림되면 --run을 거절한다(몇 센트 이하)
WAIT_S = 15.0  # 턴 하나가 처리 중인 상태를 기다리는 최대 시간
DRAIN_S = 5.0  # 시험 끝에 진행 중 TTS 호출(GET이 기다리기를 그만둔 것)이 끝나기를 기다리는 최대 시간
PASS_TEXT = "통과"


# --- 인자와 계획 ------------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="서버 TTS 실제 호출 시험(기본은 호출 없이 계획만 보여 준다).")
    parser.add_argument("--run", action="store_true", help="실제로 OpenAI를 부른다(없으면 계획과 비용 어림만)")
    parser.add_argument("--repeat", type=int, default=DEFAULT_REPEAT,
                        help="고정 대사 반복 횟수(1~%d, 기본 %d)" % (MAX_REPEAT, DEFAULT_REPEAT))
    parser.add_argument("--timeout-s", type=float, default=None,
                        help="소리 받기(GET)가 만드는 중인 소리를 기다리는 시간(초, 0.1~3.5). 주지 않으면 3.5초")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="저장 폴더(기본 server/tts_smoke_out)")
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= MAX_REPEAT:
        parser.error("--repeat는 1~%d 사이여야 합니다" % MAX_REPEAT)
    if args.timeout_s is not None and not 0.1 <= args.timeout_s <= config.GET_WAIT_MAX_S:
        parser.error("--timeout-s는 0.1~3.5 사이여야 합니다")
    return args


def worst_estimate(repeat: int) -> Dict[str, float]:
    """최악의 경우(캐시가 맞지 않아 매번 부른다): 고정 대사 repeat번 + 장소 대사 1번."""
    items = [("fixed", EXPECTED_FIXED)] * repeat + [("place", EXPECTED_PLACE)]
    return pregen_tts.estimate(items)


def plan_lines(repeat: int, timeout_s: Optional[float], out_dir: Path, key_present: bool) -> List[str]:
    est = worst_estimate(repeat)
    fixed_n, place_n = len(split_sentences(EXPECTED_FIXED)), len(split_sentences(EXPECTED_PLACE))
    shown_timeout = config.GET_WAIT_S if timeout_s is None else timeout_s
    return [
        "서버 TTS 실제 호출 시험 계획(아직 아무것도 부르지 않았다)",
        "엔진: OpenAI 음성 %s" % config.openai_voice(),
        "소리 받기(GET)가 기다리는 시간: %.1f초%s (턴은 기다리지 않는다. 넘긴 호출도 마감 %.0f초까지 받아 캐시에 넣는다)" % (
            shown_timeout, " (기본)" if timeout_s is None else " (--timeout-s)", config.CALL_DEADLINE_S),
        "키(OPENAI_API_KEY): %s" % ("있음(값은 보지도 출력하지도 않는다)" if key_present
                                  else "없음. --run을 주어도 실행하지 않고 멈춘다"),
        "보낼 턴: 고정 대사 '%s' %d번(세션마다 새로), 장소 대사 '%s' 1번" % (FIXED_TURN, repeat, PLACE_TURN),
        "실제 OpenAI 호출(문장 단위): 최대 %d번(캐시가 맞으면 %d번: 고정 대사 %d문장, 장소 대사 %d문장)" % (
            repeat * fixed_n + place_n, fixed_n + place_n, fixed_n, place_n),
        "비용 어림: 최대 %.4f달러(약 %.1f센트). 단가 %s달러/분은 [확인 필요]" % (
            est["usd"], est["usd"] * 100, pregen_tts.USD_PER_MINUTE),
        "저장 폴더: %s (fixed.mp3, place.mp3, summary.txt)" % out_dir,
    ]


# --- 실제 시험 ---------------------------------------------------------------------------------


class _Capture(logging.Handler):
    """TTS 로거의 메시지를 모은다(메시지에는 이유 코드만 있다. 문장 글과 키는 없다)."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.messages: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.messages.append(record.getMessage())
        except Exception:  # 로그 한 줄 때문에 시험이 멈추지 않게
            pass


@contextmanager
def _environment(changes: Dict[str, Optional[str]]) -> Iterator[None]:
    """이 시험 동안만 환경 변수를 바꾼다(None이면 지운다). 끝나면 원래대로 돌린다."""
    saved = {name: os.environ.get(name) for name in changes}
    try:
        for name, value in changes.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _reason(delta: Dict[str, int], messages: List[str]) -> str:
    """소리가 없을 때의 이유 코드(글·키 없이)."""
    if delta.get("timeout"):
        return "timeout"
    if delta.get("limit"):
        return "daily_limit"
    if delta.get("too_long"):
        return "too_long"
    prefix = "TTS failed: "
    for message in reversed(messages):
        if message.startswith(prefix):
            return message[len(prefix):]
    return "unknown"


def _send(http, main, session: str, text: str, capture: _Capture) -> Dict[str, Any]:
    """턴 하나를 보내고 응답 상태까지 기다려 잰다. 소리가 있으면 GET으로 받아 본다."""
    turn_id = str(uuid.uuid4())
    before = dict(main.tts_service.stats)
    mark = len(capture.messages)
    started = time.perf_counter()
    body = {"id": turn_id, "session_id": session, "request_id": str(uuid.uuid4()), "input_mode": "voice",
            "text": text, "barge_in": False, "observed": {}}
    response = http.post("/v1/turns", json=body)
    if response.status_code not in (200, 202):
        return {"text": None, "state": "HTTP %d" % response.status_code, "turn_ms": None, "speech_id": None,
                "reason": "turn_rejected", "get_status": None, "get_ms": None, "content_type": None, "audio": None,
                **{k: 0 for k in ("made", "hit", "timeout", "limit", "failed", "too_long")}}
    until = time.monotonic() + WAIT_S
    while main.core.turn(turn_id).state == "processing" and time.monotonic() < until:
        time.sleep(0.002)
    turn_ms = (time.perf_counter() - started) * 1000.0
    state = main.core.turn(turn_id).state
    after = main.tts_service.stats
    delta = {key: after[key] - before.get(key, 0) for key in after}
    replies = [e.data.reply for e in main.core.bus.history(session)
               if e.type == "turn.state" and e.data.turn_id == turn_id and e.data.state == "speaking"]
    row: Dict[str, Any] = {"text": None, "state": state, "turn_ms": turn_ms, "speech_id": None, "reason": None,
                           "get_status": None, "get_ms": None, "content_type": None, "audio": None, **delta}
    if not replies:
        row["reason"] = "no_reply"
        return row
    reply = replies[-1]
    row["text"] = reply.text
    row["speech_id"] = reply.speech_id
    if reply.speech_id is None:
        row["reason"] = _reason(delta, capture.messages[mark:])
        return row
    got_started = time.perf_counter()
    got = http.get("/v1/speech/" + reply.speech_id)  # 만드는 중이면 GET이 기다린다(턴은 기다리지 않는다)
    row.update(get_status=got.status_code, get_ms=(time.perf_counter() - got_started) * 1000.0,
               content_type=got.headers.get("content-type"), audio=got.content if got.status_code == 200 else None)
    after = main.tts_service.stats
    row.update({key: after[key] - before.get(key, 0) for key in after})  # GET에서 센 시간 초과·이어 붙이기 포함
    if got.status_code != 200:
        row["reason"] = _reason(row, capture.messages[mark:])
    return row


def run_smoke(repeat: int, timeout_s: Optional[float]) -> Dict[str, Any]:
    """서버를 띄우고 턴을 보낸다. 실제 OpenAI 호출은 여기서만 일어난다."""
    changes: Dict[str, Optional[str]] = {"TTS_ENGINE": "openai", "STUB_MODE": STUB_MODE_VALUE, "TTS_ENGINE_TIMEOUT_S": None,
                                         "TTS_GET_WAIT_S": None if timeout_s is None else repr(timeout_s)}
    changes.update({name: None for name in OFF_NAMES})
    with _environment(changes):
        from fastapi.testclient import TestClient  # 환경 변수를 정한 뒤에 앱을 가져온다
        from app import main

        capture = _Capture()
        logger = logging.getLogger(config.log.name)
        old_level = logger.level
        logger.addHandler(capture)
        logger.setLevel(logging.INFO)
        timings: List[Dict[str, float]] = []
        old_hook = tts_engine.timing_hook
        tts_engine.timing_hook = timings.append  # 호출마다 연결·첫 바이트·전체 시간(숫자만)
        try:
            main.state.clear()
            main.tts_service.reset()
            with TestClient(main.app) as http:
                sessions: List[str] = []
                fixed_rows = []
                for _ in range(repeat):
                    session = str(uuid.uuid4())
                    sessions.append(session)
                    fixed_rows.append(_send(http, main, session, FIXED_TURN, capture))
                place_row = _send(http, main, sessions[-1], PLACE_TURN, capture)
                until = time.monotonic() + DRAIN_S  # GET이 기다리기를 그만둔 호출도 끝나야 시간이 찍힌다
                while main.tts_service.summary()["inflight"] and time.monotonic() < until:
                    time.sleep(0.01)
            effective = config.get_wait_s()
            stats = dict(main.tts_service.stats)
        finally:
            tts_engine.timing_hook = old_hook
            logger.removeHandler(capture)
            logger.setLevel(old_level)
    return {"repeat": repeat, "timeout_s": effective, "fixed": fixed_rows, "place": place_row,
            "timings": list(timings), "stats": stats}


# --- 결과 글 -----------------------------------------------------------------------------------


def _describe_get(row: Dict[str, Any]) -> str:
    if row.get("get_status") is None:
        return "요청 안 함(응답 소리 번호가 없다)"
    if row["get_status"] != 200:
        return "실패 %s" % row["get_status"]
    return "200, %s, %s바이트" % (row.get("content_type") or "종류 없음", format(len(row.get("audio") or b""), ","))


def _median(values: List[float]) -> Optional[float]:
    return statistics.median(values) if values else None


def _fmt_ms(value: Optional[float]) -> str:
    return "-" if value is None else "%.0f ms" % value


def passed(result: Dict[str, Any]) -> bool:
    rows = result["fixed"] + [result["place"]]
    return all(row.get("speech_id") and row.get("get_status") == 200
               and (row.get("content_type") or "").startswith("audio/mpeg") for row in rows)


def summary_lines(result: Dict[str, Any]) -> List[str]:
    fixed, place = result["fixed"], result["place"]
    repeat, timeout_s = len(fixed), result["timeout_s"]
    first, later = fixed[0], fixed[1:]
    ids_ok = sum(1 for row in fixed if row.get("speech_id"))
    later_ms = [row["turn_ms"] for row in later if row.get("turn_ms") is not None]
    later_get = [row["get_ms"] for row in fixed if row.get("get_ms") is not None]
    later_hits = sum(1 for row in later if row.get("hit"))
    totals = {key: sum(row.get(key, 0) for row in fixed + [place]) for key in ("timeout", "limit", "failed", "too_long")}
    reasons = sorted({row["reason"] for row in fixed + [place] if row.get("reason")})

    attempted = [row for row in fixed + [place] if row.get("made") or row.get("timeout") or row.get("failed")]
    chars = sum(len(row["text"] or "") for row in attempted)
    minutes = chars * pregen_tts.SECONDS_PER_CHAR / 60.0
    usd = minutes * pregen_tts.USD_PER_MINUTE

    lines = [
        "서버 TTS 실제 호출 시험 결과",
        "엔진 OpenAI, 소리 받기 대기 %.1f초, 고정 대사 %d번, 장소 대사 1번" % (timeout_s, repeat),
        "",
        "① 응답 소리 번호(speech_id)",
        "   고정 대사: %d/%d번 채워짐" % (ids_ok, repeat),
        "   장소 대사: %s" % ("채워짐" if place.get("speech_id") else "비어 있음(이유: %s)" % place.get("reason")),
        "② 소리 받기(GET /v1/speech/번호, 만드는 중이면 기다린다)",
        "   고정 대사 첫 번째: %s" % _describe_get(first),
        "   장소 대사: %s" % _describe_get(place),
        "③ 턴 접수부터 응답 상태까지 걸린 시간(턴은 소리를 기다리지 않는다, 휴대폰 왕복·재생 제외)",
        "   고정 대사 첫 번째(처음 호출): %s (새로 만듦 %d번, 캐시 적중 %d번)" % (
            _fmt_ms(first.get("turn_ms")), first.get("made", 0), first.get("hit", 0)),
        "   고정 대사 두 번째 이후: 중앙값 %s, 최댓값 %s (캐시 적중 %d/%d번)" % (
            _fmt_ms(_median(later_ms)), _fmt_ms(max(later_ms) if later_ms else None), later_hits, len(later)),
        "   소리 받기(GET) 시간, 고정 대사: 중앙값 %s, 최댓값 %s" % (
            _fmt_ms(_median(later_get)), _fmt_ms(max(later_get) if later_get else None)),
        "   장소 대사: %s (새로 만듦 %d번, 캐시 적중 %d번), 소리 받기 %s" % (
            _fmt_ms(place.get("turn_ms")), place.get("made", 0), place.get("hit", 0), _fmt_ms(place.get("get_ms"))),
        "④ 소리 받기 대기 시간 초과: %d번(GET 대기 %.1f초), 하루 한도 %d번, 실패 %d번%s" % (
            totals["timeout"], timeout_s, totals["limit"], totals["failed"],
            " (이유: %s)" % ", ".join(reasons) if reasons else ""),
        "   서비스 셈(시험 끝, 뒤에서 끝까지 받은 호출 포함): 만듦 %d, 진행 중 호출에 합침 %d, 실패 %d" % (
            (result.get("stats") or {}).get("made", 0), (result.get("stats") or {}).get("joined", 0),
            (result.get("stats") or {}).get("failed", 0)),
        "   실제로 OpenAI를 부른 횟수: %d번(글자 %d자, 약 %.4f달러 어림)" % (len(attempted), chars, usd),
    ] + timing_lines(result.get("timings") or []) + [
        "판정: %s" % (PASS_TEXT if passed(result) else "실패(위 ①·②에서 빈 곳을 본다)"),
    ]
    return lines


def timing_lines(timings: List[Dict[str, float]]) -> List[str]:
    """⑤ OpenAI 호출마다 연결(TCP+TLS)·첫 바이트·전체 시간. 연결 몫이 크면 연결 재사용을 검토한다(구현은 아직 안 함)."""
    lines = ["⑤ OpenAI 호출 시간(호출마다 새 연결, 성공한 호출 %d번)" % len(timings)]
    for number, row in enumerate(timings, 1):
        lines.append("   %d번째: 연결 %s, 첫 바이트 %s, 전체 %s" % (
            number, _fmt_ms(row.get("connect_ms")), _fmt_ms(row.get("first_byte_ms")), _fmt_ms(row.get("total_ms"))))
    if timings:
        connect = [row["connect_ms"] for row in timings]
        total = [row["total_ms"] for row in timings]
        lines.append("   중앙값: 연결 %s, 전체 %s (연결 몫 %.0f%%)" % (
            _fmt_ms(_median(connect)), _fmt_ms(_median(total)),
            100.0 * (_median(connect) or 0.0) / (_median(total) or 1.0)))
    return lines


def save_outputs(result: Dict[str, Any], out_dir: Path, lines: List[str]) -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: List[Path] = []
    for name, row in (("fixed.mp3", next((r for r in result["fixed"] if r.get("audio")), None)),
                      ("place.mp3", result["place"] if result["place"].get("audio") else None)):
        if row is not None:
            path = out_dir / name
            path.write_bytes(row["audio"])
            saved.append(path)
    header = ["서버 TTS 시험 요약 (%s)" % datetime.now().isoformat(timespec="seconds"), ""]
    summary = out_dir / "summary.txt"
    summary.write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    saved.append(summary)
    return saved


def _force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):  # 파이프로 받으면 cp949로 깨지지 않게
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _force_utf8()
    args = parse_args(argv)
    keyenv.load_keys((tts_engine.OPENAI_KEY_ENV,))  # 저장소 루트 .env(이미 있는 환경 변수가 먼저)
    key_present = bool((os.environ.get(tts_engine.OPENAI_KEY_ENV) or "").strip())
    for line in plan_lines(args.repeat, args.timeout_s, args.out, key_present):
        print(line)
    if not args.run:
        print("--run을 주면 실제로 부른다. 지금은 아무 것도 부르지 않았다.")
        return 0
    if not key_present:
        print("OPENAI_API_KEY가 없다. 서버 환경 변수에 넣고 다시 실행한다(값은 출력하지 않는다).", file=sys.stderr)
        return 2
    if worst_estimate(args.repeat)["usd"] > MAX_USD:
        print("비용 어림이 상한(%.2f달러)을 넘어 실행하지 않는다." % MAX_USD, file=sys.stderr)
        return 2
    print("실행 중...")
    try:
        result = run_smoke(args.repeat, args.timeout_s)
    except Exception as error:  # 예외 메시지에 글·키가 실릴 수 있어 종류 이름만 보여 준다
        print("시험 중 오류: %s" % type(error).__name__, file=sys.stderr)
        return 1
    lines = summary_lines(result)
    print("")
    print("\n".join(lines))
    saved = save_outputs(result, args.out, lines)
    print("")
    print("저장: " + ", ".join(str(path) for path in saved))
    return 0 if passed(result) else 1


if __name__ == "__main__":
    sys.exit(main())
