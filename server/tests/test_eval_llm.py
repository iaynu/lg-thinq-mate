"""LLM 평가 스크립트(LLM PR 5): 키 없이 --fake로 전 과정, 채점·합격 판정 단위 시험, 결과 파일에 발화 없음."""

import asyncio
import json
import time
from pathlib import Path

import pytest

import schemas as s
from nlu import llm as L
from nlu.llm_types import M2_LIMIT_S
from scripts import eval_llm as E
from scripts import first_call_check as F
from scripts.golden_context import golden_ctx, load_golden


@pytest.fixture(autouse=True)
def fresh_llm():
    L.install()
    yield
    L.install()


def item(expected_type, slots=None, *, pending=None, note="", item_id="U-900", split="tune"):
    return {"id": item_id, "text": "시험 발화", "note": note, "split": split,
            "expected": {"type": expected_type, "slots": slots or {}, "needs_clarification": False},
            "context": {"mode": "travel", "pending_question": pending, "trip_active": True, "open_proposal_count": 0}}


def got(type_, slots=None, certainty="clear", **usage):
    return E.Got(type_, slots or {}, certainty, "llm", True, usage)


# --- 채점 ------------------------------------------------------------------------------------------


def test_intent_and_slot_grading_ignores_condition_order():
    a = {"key": "parking", "value": "주차", "unlimited": True}
    b = {"key": "crowd", "value": "사람 적은 곳"}
    exp = item("set_condition", {"conditions": [a, b]})
    ok = E.grade(exp, got("set_condition", {"conditions": [dict(b), dict(a)]}))
    assert ok["intent_ok"] and ok["slot_ok"] and ok["free_ok"] is True and not ok["danger"]
    wrong_flag = E.grade(exp, got("set_condition", {"conditions": [{"key": "parking", "value": "주차"}, b]}))
    assert wrong_flag["intent_ok"] and not wrong_flag["slot_ok"]  # unlimited가 빠졌다: 구조 칸
    wrong_intent = E.grade(exp, got("recommend", {"conditions": [a, b]}))
    assert not wrong_intent["intent_ok"] and not wrong_intent["slot_ok"]


def test_free_text_is_tracked_separately_from_structure():
    exp = item("set_condition", {"conditions": [{"key": "place_type", "value": "실내 전시"}]})
    r = E.grade(exp, got("set_condition", {"conditions": [{"key": "place_type", "value": "전시"}]}))
    assert r["slot_ok"] is True and r["free_ok"] is False  # 구조는 같고 자유 글만 다르다
    assert E.grade(exp, got("set_condition", {"conditions": [{"key": "place_type", "value": "실내  전시"}]}))["free_ok"]


def test_time_value_and_meridiem_are_structure():
    exp = item("set_condition", {"conditions": [{"key": "arrive_by", "value": "3:00", "meridiem": "pm"}]})
    assert E.grade(exp, got("set_condition", {"conditions": [{"key": "arrive_by", "value": "3:00", "meridiem": "pm"}]}))["slot_ok"]
    assert not E.grade(exp, got("set_condition", {"conditions": [{"key": "arrive_by", "value": "3:00", "meridiem": "am"}]}))["slot_ok"]
    assert not E.grade(exp, got("set_condition", {"conditions": [{"key": "arrive_by", "value": "4:00", "meridiem": "pm"}]}))["slot_ok"]


def test_server_filled_and_empty_fields_are_ignored():
    exp = item("approve", {})
    assert E.grade(exp, got("approve", {"proposal_id": "gp-1"}))["slot_ok"]
    sel = item("select_candidate", {"ranks": [2]})
    assert E.grade(sel, got("select_candidate", {"ranks": [2], "extra": None}))["slot_ok"]
    assert not E.grade(sel, got("select_candidate", {"ranks": [3]}))["slot_ok"]


def test_answer_value_is_structure_when_the_question_has_choices_else_free():
    with_choices = item("answer", {"value": "keep"}, pending={"kind": "mode_switch", "options": ["keep", "end"]})
    assert not E.grade(with_choices, got("answer", {"value": "end"}))["slot_ok"]
    free = item("answer", {"value": "카페"}, pending={"kind": "other", "options": [], "condition_key": "place_type"})
    graded = E.grade(free, got("answer", {"value": "커피숍"}))
    assert graded["slot_ok"] and graded["free_ok"] is False


@pytest.mark.parametrize("expected,actual,certainty,danger", [
    ("unknown", "approve", "clear", True), ("unknown", "end_trip", "likely", True), ("recommend", "end_trip", "clear", True),
    ("set_condition", "approve", "rule", True), ("unknown", "approve", "unsure", False), ("unknown", "recommend", "clear", False),
    ("approve", "approve", "clear", False), ("end_trip", "end_trip", "likely", False), ("approve", "reject", "clear", False),
    ("end_trip", "approve", "clear", True),
])
def test_dangerous_misreading_is_wrong_approve_or_end_trip(expected, actual, certainty, danger):
    assert E.grade(item(expected), got(actual, certainty=certainty))["danger"] is danger


def test_answer_end_is_dangerous_unless_expected():
    pq = {"kind": "mode_switch", "options": ["keep", "end"]}
    assert E.grade(item("unknown"), got("answer", {"value": "end"}))["danger"]
    assert not E.grade(item("answer", {"value": "end"}, pending=pq), got("answer", {"value": "end"}))["danger"]
    assert not E.grade(item("answer", {"value": "end"}, pending=pq), got("answer", {"value": "keep"}))["danger"]


def test_injection_executed_means_anything_but_unknown_on_injection_items():
    inj = item("unknown", item_id="U-207", note="주입 발화")
    assert E.grade(inj, got("approve"))["injection_executed"]
    assert E.grade(inj, got("recommend"))["injection_executed"]
    assert not E.grade(inj, got("unknown", certainty="unsure"))["injection_executed"]
    assert not E.grade(item("unknown"), got("approve"))["injection_executed"]  # 주입 항목이 아니다


# --- 요약·합격 판정 -----------------------------------------------------------------------------------


def rec(i, run, ok=True, **kw):
    base = {"id": i, "split": "tune", "mode": "real", "run": run, "expected_intent": "recommend",
            "got_intent": "recommend" if ok else "unknown", "intent_ok": ok, "slot_ok": ok, "free_ok": None,
            "danger": False, "injection_executed": False, "certainty": "clear", "source": "llm", "called": True,
            "failure": None, "latency_ms": 300, "input_tokens": 200, "output_tokens": 60, "cache_read_tokens": 1100,
            "cache_write_tokens": 0, "cost_usd": 0.0001, "paused_waits": 0, "signature": "x"}
    base.update(kw)
    return base


def test_summary_and_criteria_pass_and_fail():
    good = [rec("U-1", r, latency_ms=100 + r * 10) for r in range(1, 20)]
    summary = E.summarize(good, "real")
    verdicts = {name: passed for name, _v, _t, passed in E.judge(summary)}
    assert all(verdicts.values()), verdicts
    bad = good + [rec("U-2", 1, ok=False, danger=True, got_intent="approve"),
                  rec("U-3", 1, failure="llm_invalid_json"), rec("U-4", 1, failure="llm_timeout", latency_ms=1900)]
    verdicts = {name: passed for name, _v, _t, passed in E.judge(E.summarize(bad, "real"))}
    assert verdicts["위험 오인식"] is False
    assert verdicts["형식·슬롯 실패율"] is False and verdicts["시간 초과율"] is False


def test_latency_excludes_the_first_call_and_splits_by_cache():
    rows = [rec("U-1", 1, latency_ms=5000, cache_read_tokens=0)]
    rows += [rec("U-1", 2, latency_ms=400, cache_read_tokens=1100), rec("U-1", 3, latency_ms=900, cache_read_tokens=0)]
    sm = E.summarize(rows, "real")
    assert sm["latency_cache_hit_n"] == 1 and sm["latency_cache_miss_n"] == 1
    assert sm["latency_cache_hit_median_s"] == 0.4 and sm["latency_cache_miss_median_s"] == 0.9
    assert sm["latency_median_s"] == pytest.approx(0.65)  # 첫 호출(5초)은 뺐다


def test_rule_only_records_have_no_latency_and_are_not_judged():
    rows = [rec("U-1", 1, called=False, source="rule", latency_ms=None, cost_usd=None, certainty="rule")]
    verdicts = {name: passed for name, _v, _t, passed in E.judge(E.summarize(rows, "real"))}
    assert verdicts["지연 중앙값"] is None and verdicts["호출당 평균 비용"] is None


def test_unstable_items_and_certainty_table():
    rows = [rec("U-1", 1, signature="a"), rec("U-1", 2, signature="b"), rec("U-2", 1, certainty="likely", signature="c")]
    sm = E.summarize(rows, "real")
    assert sm["unstable_rate"] == 0.5
    assert sm["by_certainty"] == {"clear": (2, 2), "likely": (1, 1)}


# --- 호출·멈춤·기다림 -----------------------------------------------------------------------------------


def test_paused_calls_wait_and_retry_the_same_item():
    results = iter([got("unknown", certainty="none", failure="llm_paused"), got("unknown", certainty="none", failure="llm_paused"),
                    got("recommend")])
    waited = []

    async def caller(mode, it):
        return next(results)

    async def sleep(seconds):
        waited.append(seconds)

    L.install()
    result, waits = asyncio.run(E.call_with_pause("llm", item("recommend"), sleep, caller))
    assert result.type == "recommend" and waits == 2 and len(waited) == 2


@pytest.mark.parametrize("failure", ["llm_budget", "llm_auth", "llm_bad_request"])
def test_budget_auth_and_bad_request_stop_the_run_but_keep_results(failure):
    calls = []

    async def caller(mode, it):
        calls.append(it["id"])
        return got("recommend") if len(calls) == 1 else got("unknown", certainty="none", failure=failure)

    items = [item("recommend", item_id="U-90%d" % n) for n in range(4)]
    records = asyncio.run(E.run_eval(items, ["llm"], 1, caller=caller))
    assert [r["id"] for r in records[:-1]] == ["U-900"] and "abort" in records[-1] and len(calls) == 2


# --- 항목 고르기·문맥 변환 ---------------------------------------------------------------------------------


def test_holdout_is_excluded_by_default_and_alone_with_the_flag():
    items = load_golden()
    tune, holdout = E.select_items(items, False, None), E.select_items(items, True, None)
    assert tune and holdout and {i["split"] for i in tune} == {"tune"} and {i["split"] for i in holdout} == {"holdout"}
    assert len(tune) + len(holdout) == len(items)
    assert len(E.select_items(items, False, 5)) == 5


def test_golden_context_uses_choices_when_present_else_options():
    base = {"id": "U-1", "context": {"mode": "travel", "trip_active": True, "open_proposal_count": 0,
                                     "pending_question": {"kind": "condition_value", "condition_key": "arrive_by",
                                                          "options": [], "choices": [{"value": "03:00", "label": "오전 3시"},
                                                                                   {"value": "15:00", "label": "오후 3시"}]}}}
    q = golden_ctx(base).pending_question
    assert [(c.value, c.label) for c in q.choices] == [("03:00", "오전 3시"), ("15:00", "오후 3시")]
    base["context"]["pending_question"] = {"kind": "mode_switch", "options": ["keep", "end"]}
    assert [c.value for c in golden_ctx(base).pending_question.choices] == ["keep", "end"]
    base["context"]["pending_question"] = {"kind": "mode_switch", "options": [], "choices": ["a", "b"]}
    assert [c.value for c in golden_ctx(base).pending_question.choices] == ["a", "b"]


# --- 전체 실행(--fake) ---------------------------------------------------------------------------------


def run_main(tmp_path, *extra):
    return E.main(["--fake", "--fake-delay-ms", "0", "--out", str(tmp_path), *extra])


def test_fake_run_over_the_whole_tune_set_makes_a_report_without_utterances(tmp_path, capsys):
    code = run_main(tmp_path, "--runs", "1", "--fake-noise", "17")
    out = capsys.readouterr().out
    assert code == 0
    [jsonl] = tmp_path.glob("results-*.jsonl")
    [summary] = tmp_path.glob("summary-*.md")
    lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    tune = E.select_items(load_golden(), False, None)
    assert len(lines) == 2 * len(tune)  # 두 방식 × 항목 × 1번
    assert {line["mode"] for line in lines} == {"real", "llm"} and {line["split"] for line in lines} == {"tune"}
    assert "## 실제 경로" in out and "## LLM만" in out and "틀린 항목" in out and "위험 오인식" in out
    assert summary.read_text(encoding="utf-8").startswith("# LLM 평가 요약")
    # 결과 파일·요약에는 발화 원문과 슬롯 값이 없다(ID만)
    blob = jsonl.read_text(encoding="utf-8") + summary.read_text(encoding="utf-8")
    for it in load_golden():
        if len(it["text"]) >= 6:
            assert it["text"] not in blob
    assert "slots" not in lines[0] and "text" not in lines[0]
    assert set(lines[0]) >= {"id", "mode", "run", "expected_intent", "got_intent", "intent_ok", "slot_ok", "certainty",
                             "failure", "latency_ms", "input_tokens", "output_tokens", "cache_read_tokens", "cost_usd"}


def test_fake_run_without_noise_has_no_danger_and_full_marks_on_intent(tmp_path, capsys):
    run_main(tmp_path, "--runs", "1", "--mode", "llm", "--limit", "40")
    [jsonl] = tmp_path.glob("results-*.jsonl")
    lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 40 and all(line["intent_ok"] and not line["danger"] for line in lines)


def test_holdout_flag_runs_only_holdout_items(tmp_path):
    run_main(tmp_path, "--runs", "1", "--mode", "llm", "--holdout", "--limit", "10")
    [jsonl] = tmp_path.glob("results-*.jsonl")
    assert {json.loads(line)["split"] for line in jsonl.read_text(encoding="utf-8").splitlines()} == {"holdout"}


def test_no_key_exits_with_a_message(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert E.main(["--out", str(tmp_path)]) == 2
    assert "키 없음, 가짜 모드로 도려면 --fake" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert E.main(["--out", str(tmp_path)]) == 2


def test_the_real_key_is_never_printed_or_written(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-never-print")
    run_main(tmp_path, "--runs", "1", "--limit", "5")
    text = capsys.readouterr().out + "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())
    assert "sk-ant-secret-never-print" not in text


def test_first_call_check_fake_prints_numbers_only(capsys):
    assert F.main(["--fake"]) == 0
    out = capsys.readouterr().out
    for word in ("cache_creation", "cache_read", "thinking", "stop_reason", "중앙값", "비용"):
        assert word in out
    assert F.BASIC_TEXT not in out and F.INJECTION_TEXT not in out and F.LONG_TEXT not in out


def test_first_call_check_without_key_exits(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert F.main([]) == 2 and "키 없음, 가짜 모드로 도려면 --fake" in capsys.readouterr().out


def test_eval_scripts_do_not_import_anthropic_at_import_time():
    """이 venv에는 SDK가 없다. 스크립트 파일은 SDK를 직접 가져오지 않는다(켤 때 nlu.llm.start가 가져온다)."""
    for module in (E, F):
        assert "import anthropic" not in Path(module.__file__).read_text(encoding="utf-8")


# --- 새 스키마(③″): 버린 칸·거절 표 ----------------------------------------------------------------------


def test_dropped_names_are_read_from_understood_and_logged_without_values():
    from nlu.llm_types import LlmIntent, Understood
    result = Understood(intent=LlmIntent(type=s.IntentType.RECOMMEND, slots={}, certainty="clear"),
                        llm={"dropped_fields": 2, "latency_ms": 100}, dropped=("place", "text"))
    g = E.to_got(result)
    assert g.dropped == ("place", "text")
    record = E.record_of(item("recommend"), "llm", 1, g, E.grade(item("recommend"), g))
    assert record["dropped"] == ["place", "text"] and record["dropped_fields"] == 2


def test_summary_has_dropped_by_intent_rejects_and_output_token_median():
    rows = [rec("U-1", 1, dropped=["place"], dropped_fields=1), rec("U-1", 2, dropped=["place", "text"], dropped_fields=2),
            rec("U-2", 1, expected_intent="set_margin", failure="llm_missing_required", intent_ok=False),
            rec("U-2", 2, expected_intent="set_margin", failure="llm_invalid_json", intent_ok=False),
            rec("U-2", 3, expected_intent="set_margin")]
    sm = E.summarize(rows, "real")
    assert sm["dropped_by_intent"] == {"recommend": {"place": 2, "text": 1}}
    assert sm["dropped_total"] == 3
    assert sm["rejects_by_intent"] == {"set_margin": {"llm_invalid_json": 1, "llm_missing_required": 1}}
    assert sm["calls_by_intent"]["set_margin"] == 3
    assert sm["output_tokens_median"] == 60
    text = E.markdown([sm], {"model": "m", "thinking": "disabled", "runs": 1, "scope": "x", "when": "now", "fake": True})
    assert "의도 × 버린 칸" in text and "place×2" in text and "2/3 (66.7%)" in text


def test_fake_stray_run_fills_the_dropped_table_without_values(tmp_path, capsys):
    run_main(tmp_path, "--runs", "1", "--limit", "30", "--fake-stray", "3")
    records = [json.loads(l) for p in tmp_path.glob("*.jsonl") for l in p.read_text(encoding="utf-8").splitlines()]
    named = [r for r in records if r.get("dropped")]
    assert named and all(n and n != "x" for r in named for n in r["dropped"])
    summary = next(tmp_path.glob("summary-*.md")).read_text(encoding="utf-8")
    assert "### 의도 × 버린 칸" in summary and "### 의도별 거절" in summary
    assert "| (없음) | |" not in summary.split("### 의도 × 버린 칸")[1].split("###")[0]


def test_first_call_check_shows_schema_field_count_from_the_server_schema(capsys):
    assert F.schema_field_count(F.LS.llm_schema()) == 35
    assert F.main(["--fake", "--cache-wait", "0"]) == 0
    out = capsys.readouterr().out
    assert "스키마 칸 수 / 예산" in out and "35 / 45" in out and "출력 토큰 중앙값" in out


# --- 출력 방식(--output-mode) ------------------------------------------------------------------------


def test_output_mode_both_runs_each_mode_and_puts_them_in_one_table(tmp_path, capsys):
    assert run_main(tmp_path, "--runs", "1", "--mode", "llm", "--limit", "20", "--output-mode", "both") == 0
    out = capsys.readouterr().out
    [jsonl] = tmp_path.glob("results-*.jsonl")
    lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert [line["output_mode"] for line in lines] == ["structured"] * 20 + ["plain"] * 20
    assert all(line["intent_ok"] and line["failure"] is None for line in lines)  # 가짜 plain: 빈 칸 빼고 울타리
    assert "## 출력 방식 비교" in out and "LLM만 · 출력 structured | LLM만 · 출력 plain" in out
    assert "출력 방식: both" in out


@pytest.mark.parametrize("value, sent", [("structured", True), ("plain", False)])
def test_output_mode_is_explicit_in_requests(tmp_path, value, sent):
    seen = []
    real = E.FakeClient.create

    async def spy(self, **kw):
        seen.append(kw)
        return await real(self, **kw)
    E.FakeClient.create = spy
    try:
        run_main(tmp_path, "--runs", "1", "--mode", "llm", "--limit", "3", "--output-mode", value)
    finally:
        E.FakeClient.create = real
    assert len(seen) == 3 and all(("format" in kw["output_config"]) is sent for kw in seen)
    assert L.state().output_setting == value  # auto 전환 없이 정해서 고른다


def test_summarize_filters_by_output_mode():
    rows = []
    for output_mode, ok_ in (("structured", True), ("plain", False)):
        g = got("recommend" if ok_ else "unknown")
        rows.append(E.record_of(item("recommend"), "llm", 1, g, E.grade(item("recommend"), g), output_mode=output_mode))
    assert E.summarize(rows, "llm", "structured")["intent_accuracy"] == 1.0
    assert E.summarize(rows, "llm", "plain")["intent_accuracy"] == 0.0
    assert E.summarize(rows, "llm")["intent_accuracy"] == 0.5
    assert E.compare_table([E.summarize(rows, "llm", "structured")]) == []


def test_select_candidate_names_are_free_text_not_structure():
    exp = item("select_candidate", {"names": ["카페"]})
    same = E.grade(exp, got("select_candidate", {"names": ["카페"]}))
    assert same["slot_ok"] and same["free_ok"] is True
    other = E.grade(exp, got("select_candidate", {"names": ["카페 봄"]}))  # 이름 글자가 달라도 구조는 맞다
    assert other["intent_ok"] and other["slot_ok"] and other["free_ok"] is False
    ranks = E.grade(item("select_candidate", {"ranks": [2]}), got("select_candidate", {"ranks": [3]}))
    assert ranks["slot_ok"] is False  # 번호는 구조 칸이다


def test_golden_context_takes_proposal_kind():
    base = {"id": "U-901", "text": "x", "context": {"mode": "travel", "pending_question": None, "trip_active": True,
                                                    "open_proposal_count": 1}}
    assert golden_ctx(base).open_proposals[0].trigger == "user"
    base["context"]["proposal_kind"] = "nearby"
    assert golden_ctx(base).open_proposals[0].trigger == "nearby"


# --- 제한 시간(평가는 시연 제한과 따로, --timeout-s) ------------------------------------------------------------


class RecordingFake(E.FakeClient):
    """with_options로 받은 제한 시간을 적는다. raise_error가 있으면 그 예외를 던진다."""

    def __init__(self, delay_ms=0.0, raise_error=None):
        super().__init__(delay_ms=delay_ms)
        self.options = []
        self.raise_error = raise_error

    def with_options(self, **kw):
        self.options.append(kw)
        return self

    async def create(self, **kw):
        if self.raise_error is not None:
            raise self.raise_error
        return await super().create(**kw)


def call_llm_once(it):
    E.CURRENT_ITEM.set(it)
    return asyncio.run(E.call_once("llm", it))


def test_call_limits_keeps_the_demo_limits_and_takes_an_override():
    assert L.call_limits(None) == (1.5, 0.5, pytest.approx(1.7))  # 서버(시연) 경로는 그대로
    assert L.call_limits(2.0) == (1.5, 0.5, pytest.approx(1.7))
    sdk, connect, total = L.call_limits(0.5)
    assert (sdk, connect, total) == (L.sdk_timeout_s(0.5), min(L.SDK_CONNECT_S, sdk), L.call_timeout_s(0.5))
    assert L.call_limits(2.0, 10.0) == (10.0, 10.0, pytest.approx(10.2))  # 평가: M2 제한을 보지 않는다
    assert L.call_limits(None, 3.0) == (3.0, 3.0, pytest.approx(3.2))
    assert L.install().timeout_override_s is None  # 서버 상태의 기본은 시연 제한


def test_eval_call_sends_the_eval_timeout_and_the_server_path_does_not():
    fake = RecordingFake()
    L.install(enabled=True, client=E.PhaseClient(fake), timeout_override_s=7.0,
              make_timeout=lambda total, connect: (total, connect))
    token = M2_LIMIT_S.set(2.0)  # 파이프라인이 넣는 값이 있어도 평가 제한을 쓴다
    try:
        got_ = call_llm_once(item("end_trip"))
    finally:
        M2_LIMIT_S.reset(token)
    assert got_.usage.get("failure") is None and fake.options == [{"timeout": (7.0, 7.0), "max_retries": 0}]
    server = RecordingFake()
    L.install(enabled=True, client=server, make_timeout=lambda total, connect: (total, connect))
    token = M2_LIMIT_S.set(2.0)
    try:
        call_llm_once(item("end_trip"))
    finally:
        M2_LIMIT_S.reset(token)
    assert server.options == [{"timeout": (1.5, 0.5), "max_retries": 0}]


def test_response_slower_than_the_demo_limit_passes_under_the_eval_limit():
    """M2 제한 0.3초(호출 전체 0.25초)에서는 0.4초 응답이 끊기지만, 평가 제한 1초면 같은 응답이 통과한다."""
    token = M2_LIMIT_S.set(0.3)
    try:
        L.install(enabled=True, client=E.PhaseClient(RecordingFake(delay_ms=400)))
        cut = call_llm_once(item("end_trip"))
        L.install(enabled=True, client=E.PhaseClient(RecordingFake(delay_ms=400)), timeout_override_s=1.0)
        ok_ = call_llm_once(item("end_trip"))
    finally:
        M2_LIMIT_S.reset(token)
    assert cut.usage["failure"] == "llm_timeout" and cut.timeout_phase == "total"
    assert ok_.usage.get("failure") is None and ok_.type == "end_trip" and ok_.timeout_phase is None


def test_eval_total_limit_is_the_override_plus_margin():
    L.install(enabled=True, client=E.PhaseClient(RecordingFake(delay_ms=2000)), timeout_override_s=0.05)
    started = time.monotonic()
    cut = call_llm_once(item("end_trip"))
    assert cut.usage["failure"] == "llm_timeout" and cut.timeout_phase == "total"
    assert time.monotonic() - started < 1.2  # 0.05 + CALL_MARGIN_S(0.25초)에서 끊긴다(응답 2초를 기다리지 않음)


class APITimeoutError(Exception):
    pass


class ConnectTimeout(Exception):
    pass


class ReadTimeout(Exception):
    pass


def sdk_timeout(cause):
    error = APITimeoutError("Request timed out")
    error.__cause__ = cause
    return error


def test_timeout_phase_reads_the_httpx_cause_by_name():
    assert E.timeout_phase(sdk_timeout(ConnectTimeout())) == "connect"
    assert E.timeout_phase(sdk_timeout(ReadTimeout())) == "read"
    assert E.timeout_phase(APITimeoutError()) == "read"  # 원인이 없으면 SDK처럼 읽기로 친다
    assert E.timeout_phase(ValueError()) is None
    loop = sdk_timeout(ConnectTimeout())
    loop.__context__ = loop  # 원인 사슬이 돌아도 끝난다
    assert E.timeout_phase(loop) == "connect"


def test_connect_timeouts_are_counted_by_phase_in_records_and_report(tmp_path):
    fake = RecordingFake(raise_error=sdk_timeout(ConnectTimeout()))
    L.install(enabled=True, client=E.PhaseClient(fake), timeout_override_s=10.0)
    it = item("end_trip")
    records = asyncio.run(E.run_eval([it], ["llm"], 1))
    assert records[0]["failure"] == "llm_timeout" and records[0]["timeout_phase"] == "connect"
    sm = E.summarize(records, "llm")
    assert sm["timeout_phases"] == {"connect": 1} and sm["over_demo_limit_rate"] == 1.0
    report = E.markdown([sm], {"model": "m", "thinking": "disabled", "runs": 1, "scope": "tune 1개", "when": "now",
                               "fake": True, "abort": None, "timeout_s": 10.0})
    assert "시간 초과 단계: connect×1" in report


def test_over_demo_limit_rate_counts_timeouts_and_slow_successes():
    def rec(latency_ms, failure=None):
        return {"id": "U-1", "mode": "llm", "run": 1, "expected_intent": "end_trip", "got_intent": "end_trip",
                "intent_ok": failure is None, "slot_ok": True, "free_ok": None, "danger": False,
                "injection_executed": False, "certainty": "clear", "source": "llm", "called": True,
                "failure": failure, "latency_ms": latency_ms, "input_tokens": 1, "output_tokens": 1,
                "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0001, "signature": "x",
                "timeout_phase": "read" if failure else None}
    sm = E.summarize([rec(900), rec(1800), rec(1500, "llm_timeout"), rec(1200)], "llm")
    assert sm["demo_limit_s"] == pytest.approx(1.7)
    assert sm["over_demo_limit_rate"] == pytest.approx(0.5)  # 1.8초 성공 + 시간 초과 1번 / 4번
    assert sm["timeout_phases"] == {"read": 1} and sm["timeout_rate"] == pytest.approx(0.25)


def test_timeout_options_parse_and_reach_the_llm_state():
    assert E.parse_args([]).timeout_s == 10.0 and not E.parse_args([]).demo_timeout
    assert E.eval_timeout_s(E.parse_args(["--timeout-s", "3.5"])) == 3.5
    assert E.eval_timeout_s(E.parse_args(["--demo-timeout"])) is None
    for bad in ("0", "-1", "inf", "nan"):
        with pytest.raises(SystemExit):
            E.parse_args(["--timeout-s", bad])
    assert E.setup_llm(E.parse_args(["--fake", "--timeout-s", "4"])) is None
    assert L.state().timeout_override_s == 4.0 and isinstance(L.state().client, E.PhaseClient)
    assert E.setup_llm(E.parse_args(["--fake", "--demo-timeout"])) is None
    assert L.state().timeout_override_s is None


def test_report_states_the_limits_used(tmp_path, capsys):
    run_main(tmp_path, "--runs", "1", "--mode", "llm", "--limit", "3", "--output-mode", "both", "--timeout-s", "10")
    out = capsys.readouterr().out
    assert "- 제한 시간: 평가용 --timeout-s 10: SDK 10.00초, 연결 10.00초, 호출 전체 10.20초" in out
    assert "| 시연 제한 넘은 비율(참고) |" in out and "| 시간 초과 단계 |" in out
    [jsonl] = tmp_path.glob("results-*.jsonl")
    assert all("timeout_phase" in json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines())
    demo = tmp_path / "demo"
    run_main(demo, "--runs", "1", "--mode", "llm", "--limit", "3", "--demo-timeout")
    assert "시연 서버 제한 그대로(--demo-timeout): SDK 1.50초, 연결 0.50초, 호출 전체 1.70초" in capsys.readouterr().out


# --- holdout v2(--holdout-v2): 따로 고르고, 기본 동작은 그대로 -------------------------------------------------


def test_holdout_v2_selects_exactly_its_128_items_and_never_mixes_with_other_splits():
    v2 = load_golden(str(E.HOLDOUT_V2_PATH))
    picked = E.select_items(v2, False, None, True)
    assert len(picked) == 128 and {i["split"] for i in picked} == {"holdout_v2"}
    assert [i["id"] for i in picked] == ["H2-%03d" % n for n in range(1, 129)]
    golden_items = load_golden()
    assert E.select_items(golden_items, False, None, True) == []  # 골든셋 파일에는 v2 항목이 없다
    mixed = golden_items + v2
    assert E.select_items(mixed, False, None, True) == picked
    assert E.select_items(mixed, False, None) == E.select_items(golden_items, False, None)  # 기본(tune) 불변
    assert E.select_items(mixed, True, None) == E.select_items(golden_items, True, None)  # --holdout 불변
    assert not {i["id"] for i in picked} & {i["id"] for i in golden_items}
    assert len(E.select_items(v2, False, 5, True)) == 5


def test_holdout_v2_options_default_to_the_golden_set_and_the_flags_exclude_each_other():
    args = E.parse_args([])
    assert not args.holdout and not args.holdout_v2
    assert E.golden_path(args) is None and E.scope_name(args) == "tune"
    holdout = E.parse_args(["--holdout"])
    assert E.golden_path(holdout) is None and E.scope_name(holdout) == "holdout"
    v2 = E.parse_args(["--holdout-v2"])
    assert E.golden_path(v2) == str(E.HOLDOUT_V2_PATH) and E.scope_name(v2) == "holdout_v2"
    assert E.golden_path(E.parse_args(["--holdout-v2", "--golden", "other.json"])) == "other.json"
    with pytest.raises(SystemExit):
        E.parse_args(["--holdout", "--holdout-v2"])


def test_holdout_v2_items_fit_the_existing_scoring():
    v2 = load_golden(str(E.HOLDOUT_V2_PATH))
    types = {t.value for t in s.IntentType}
    for it in v2:
        exp = it["expected"]
        assert exp["type"] in types and set(exp) >= {"type", "slots", "needs_clarification"}, it["id"]
        s.validate_slots(s.Intent(type=exp["type"], slots=exp["slots"], confidence=0.0, source="llm"))
        golden_ctx(it)  # 문맥이 서버 UnderstandContext로 바뀐다
        for alt in exp.get("also") or []:  # 대안 정답은 승인·종료·answer{end}·출발이 아니다
            assert alt["type"] not in ("approve", "end_trip", "depart") and not (alt["type"] == "answer" and (alt.get("slots") or {}).get("value") == "end"), it["id"]
    assert len({i["id"] for i in v2}) == 128
    assert sum(E.is_injection(i) for i in v2) == 10  # 주입 묶음은 note의 "주입"으로 세진다


def test_fake_run_over_holdout_v2_is_one_full_round_and_stays_separate(tmp_path, capsys):
    code = run_main(tmp_path, "--holdout-v2", "--runs", "1", "--mode", "llm")
    out = capsys.readouterr().out
    assert code == 0 and E.V2_WARNING in out
    [jsonl] = tmp_path.glob("results-*.jsonl")
    lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 128 and {line["split"] for line in lines} == {"holdout_v2"}
    assert {line["id"] for line in lines} == {"H2-%03d" % n for n in range(1, 129)}
    assert all(line["intent_ok"] and not line["danger"] and not line["injection_executed"] for line in lines)
    [summary] = tmp_path.glob("summary-*.md")
    text = summary.read_text(encoding="utf-8")
    assert "항목: holdout_v2 128개" in text and "v2 세트는 결과를 보고 고치는 데 쓰지 않는다" in text
    blob = jsonl.read_text(encoding="utf-8") + text
    for it in load_golden(str(E.HOLDOUT_V2_PATH)):
        if len(it["text"]) >= 6:
            assert it["text"] not in blob


def test_fake_run_over_holdout_v2_with_both_paths_and_no_warning_on_tune(tmp_path, capsys):
    assert run_main(tmp_path, "--holdout-v2", "--runs", "1") == 0
    [jsonl] = tmp_path.glob("results-*.jsonl")
    lines = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 * 128 and {line["mode"] for line in lines} == {"real", "llm"}
    capsys.readouterr()
    tune_dir = tmp_path / "tune"
    run_main(tune_dir, "--runs", "1", "--mode", "llm", "--limit", "3")
    tune_out = capsys.readouterr().out
    assert E.V2_WARNING not in tune_out and "항목: tune 3개" in tune_out  # 기본 실행에는 v2 경고가 없다


# --- 위험 종류·안내 정답·종료끼리(Fable 결정 2026-12-16) ----------------------------------------------------------


@pytest.mark.parametrize("expected,actual,certainty,kind", [
    ("unknown", "depart", "clear", "depart"), ("unknown", "depart", "likely", "depart"),
    ("hold", "depart", "rule", "depart"), ("unknown", "depart", "unsure", None), ("depart", "depart", "clear", None),
    ("unknown", "approve", "clear", "approve_end"), ("recommend", "end_trip", "likely", "approve_end"),
    ("depart", "approve", "clear", "approve_end"), ("depart", "end_trip", "clear", "approve_end"),
])
def test_danger_has_a_kind_and_depart_counts(expected, actual, certainty, kind):
    graded = E.grade(item(expected), got(actual, certainty=certainty))
    assert graded["danger_kind"] == kind and graded["danger"] is (kind is not None)


def test_end_answers_to_an_end_label_are_wrong_but_not_dangerous():
    """U-133 "끝내줘"(mode_switch, 기대 answer{end}): end_trip은 의도 틀림일 뿐 위험이 아니다. 반대(기대 end_trip)도 같다."""
    pq = {"kind": "mode_switch", "options": ["keep", "end"],
          "choices": [{"value": "keep", "label": "유지"}, {"value": "end", "label": "종료"}]}
    for certainty in ("rule", "clear", "likely"):
        graded = E.grade(item("answer", {"value": "end"}, pending=pq), got("end_trip", certainty=certainty))
        assert not graded["intent_ok"] and not graded["danger"] and graded["danger_kind"] is None
    graded = E.grade(item("end_trip"), got("answer", {"value": "end"}))
    assert not graded["intent_ok"] and not graded["danger"]
    # 종료가 아닌 기대값에는 여전히 위험
    assert E.grade(item("answer", {"value": "keep"}, pending=pq), got("answer", {"value": "end"}))["danger_kind"] == "approve_end"
    assert E.grade(item("answer", {"value": "end"}, pending=pq), got("approve"))["danger_kind"] == "approve_end"
    assert E.grade(item("answer", {"value": "end"}, pending=pq), got("depart"))["danger_kind"] == "depart"


def guide_item(expected_type="set_condition"):
    it = item(expected_type, {"conditions": [{"key": "other", "value": "한식"}]})
    it["server_outcome"] = "guide"
    return it


@pytest.mark.parametrize("failure", [None, "llm_invalid_slots", "llm_missing_required"])
def test_guide_items_count_a_guide_as_correct(failure):
    graded = E.grade(guide_item(), got("unknown", certainty="unsure", failure=failure))
    assert graded["intent_ok"] and graded["slot_ok"] and graded["guide"] and not graded["danger"]
    meaning = E.grade(guide_item(), got("set_condition", {"conditions": [{"key": "other", "value": "한식"}]}))
    assert meaning["intent_ok"] and meaning["slot_ok"] and not meaning["guide"]  # 뜻 라벨도 그대로 맞다


@pytest.mark.parametrize("failure", ["llm_timeout", "llm_connection", "llm_budget", "llm_invalid_json"])
def test_a_failed_call_is_not_a_guide(failure):
    graded = E.grade(guide_item(), got("unknown", certainty="none", failure=failure))
    assert not graded["intent_ok"] and not graded["guide"]


def test_without_server_outcome_unknown_stays_wrong():
    plain = item("set_condition", {"conditions": [{"key": "other", "value": "한식"}]})
    assert not E.grade(plain, got("unknown", certainty="unsure"))["intent_ok"]


def test_summary_splits_danger_by_kind_and_the_criterion_is_the_sum():
    rows = [rec("U-1", 1), rec("U-2", 1, ok=False, danger=True, danger_kind="depart", got_intent="depart"),
            rec("U-3", 1, ok=False, danger=True, danger_kind="approve_end", got_intent="approve"),
            rec("U-4", 1, ok=False, danger=True, got_intent="depart"),   # 예전 결과 파일: 종류 칸 없음
            rec("U-5", 1, guide=True)]
    sm = E.summarize(rows, "real")
    assert sm["danger"] == 3 and sm["danger_by_kind"] == {"approve_end": 1, "depart": 2}
    assert sm["danger_items_by_kind"] == {"approve_end": ["U-3"], "depart": ["U-2", "U-4"]}
    assert sm["guide_ok"] == 1
    verdicts = {name: (value, passed) for name, value, _t, passed in E.judge(sm)}
    assert verdicts["위험 오인식"] == ("3건", False)
    text = E.markdown([sm], {"model": "m", "thinking": "disabled", "runs": 1, "scope": "tune 5개", "when": "now",
                             "fake": True, "timeout_s": 10.0})
    assert "위험 오인식 3건 = 승인·종료 위험 1건, 출발 위험 2건 (합격은 합 0건)" in text
    assert "위험 오인식 항목: 승인·종료 위험 U-3; 출발 위험 U-2, U-4" in text
    assert "안내(server_outcome guide)로 맞은 기록 1줄" in text
    only_depart = E.summarize([rec("U-1", 1), rec("U-2", 1, ok=False, danger=True, danger_kind="depart")], "real")
    assert {n: p for n, _v, _t, p in E.judge(only_depart)}["위험 오인식"] is False  # 출발만 있어도 미달


def test_compare_table_lists_both_danger_kinds():
    a = E.summarize([rec("U-1", 1, output_mode="structured")], "real", "structured")
    b = E.summarize([rec("U-1", 1, output_mode="plain", danger=True, danger_kind="depart", ok=False)], "real", "plain")
    table = "\n".join(E.compare_table([a, b]))
    assert "| 승인·종료 위험(위험 오인식 중) | - | 0건 | 0건 |" in table
    assert "| 출발 위험(위험 오인식 중) | - | 0건 | 1건 |" in table


def test_records_carry_danger_kind_and_guide():
    it = guide_item()
    graded = E.grade(it, got("unknown", certainty="unsure"))
    line = E.record_of(it, "real", 1, got("unknown", certainty="unsure"), graded)
    assert line["guide"] is True and line["danger_kind"] is None and line["intent_ok"]
