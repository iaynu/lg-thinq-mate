"""LLM 400 진단: 예열 실패 로그의 오류 글(가리기·600자), 일반 턴 로그에는 글 없음, 진단 스크립트의 단계와 표(--fake),
스키마 모양 후보(S1~S8)의 구성과 채택 규칙, 추가 측정(T1~T3, ③″)의 수치와 한도 추정."""

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

import schemas as s
from nlu import llm as L
from nlu import llm_schema as LS
from nlu.llm_schema import llm_schema, per_intent_schema
from scripts import llm_probe as P

KEY = "sk-ant-api03-AbCdEf0123456789_-xyz"
SECRET = "비밀발화XYZ 어디든 데려가 줘"


class BadRequestError(Exception):
    """SDK APIStatusError와 같은 칸을 가진 가짜."""

    def __init__(self, message, body=None, sdk_fields=True):
        super().__init__("Error code: 400 - " + message)
        self.status_code = 400
        self.body = body
        if sdk_fields:
            self.type = "invalid_request_error"
            self.error_code = None
            self.api_message = message


class Client:
    def __init__(self, error):
        self.error = error
        self.messages = self

    def with_options(self, **kw):
        return self

    async def create(self, **kw):
        raise self.error


@pytest.fixture(autouse=True)
def fresh():
    L.install()
    yield
    L.install()


def warm(error, caplog):
    L.install(enabled=True, client=Client(error))
    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(L.warm_up()) == L.classify_error(error)
    return [r.getMessage() for r in caplog.records if "예열 실패" in r.getMessage()]


def test_warm_up_failure_logs_api_message_once(caplog):
    lines = warm(BadRequestError("output_config.format.schema: Schema is too complex for compilation."), caplog)
    assert len(lines) == 1
    assert lines[0].startswith("LLM 예열 실패: llm_bad_request (BadRequestError): status=400 type=invalid_request_error")
    assert "Schema is too complex for compilation." in lines[0]
    assert [r.levelno for r in caplog.records if "예열 실패" in r.getMessage()] == [logging.WARNING]


def test_warm_up_message_masks_keys_and_is_capped(caplog):
    long = "invalid x-api-key %s and sk-proj-ABCDEFGHIJKLMNOPQRST " % KEY + "y" * 2000 + "\nline2"
    lines = warm(BadRequestError(long), caplog)
    assert KEY not in lines[0] and "AbCdEf0123456789" not in lines[0] and "ABCDEFGHIJKLMNOPQRST" not in lines[0]
    assert "sk-***" in lines[0] and "\n" not in lines[0]
    detail = lines[0].split("(BadRequestError)", 1)[1]
    assert len(detail) <= L.ERROR_DETAIL_MAX


def test_warm_up_message_from_body_when_not_sdk_error(caplog):
    error = BadRequestError("ignored", body={"error": {"type": "invalid_request_error", "message": "thinking: bad"}},
                            sdk_fields=False)
    lines = warm(error, caplog)
    assert lines[0].endswith(": status=400 thinking: bad")


def test_error_detail_without_message():
    assert L.error_detail(RuntimeError()) == ""
    assert L.error_detail(RuntimeError("boom")) == ": boom"


def test_turn_400_log_has_no_message(caplog):
    L.install(enabled=True, client=Client(BadRequestError("schema bad %s %s" % (KEY, SECRET))))
    ctx = s.UnderstandContext(session_id="s", mode="travel", trip_id="t")
    with caplog.at_level(logging.DEBUG):
        out = asyncio.run(L.understand_llm(SECRET, ctx))
    assert out.llm["failure"] == "llm_bad_request"
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "LLM 호출 실패: llm_bad_request (BadRequestError)" in text
    assert "schema bad" not in text and KEY not in text and SECRET not in text


# --- 진단 스크립트 ----------------------------------------------------------------------------


def test_probe_steps_are_split_as_planned():
    steps = {step: params for step, _, params in P.build_steps("claude-haiku-5-5")}
    assert list(steps) == list("ABCDEFGHI")
    assert set(steps["A"]) == {"model", "max_tokens", "messages"} and steps["A"]["messages"][0]["content"] == "안녕"
    assert "system" in steps["B"] and "thinking" not in steps["B"]
    assert steps["C"]["thinking"] == {"type": "disabled"}
    assert steps["D"]["output_config"] == {"effort": "low"}
    assert steps["E"]["output_config"]["format"]["schema"] == P.SIMPLE_SCHEMA
    assert steps["F"]["output_config"]["format"]["schema"] == llm_schema() and "thinking" in steps["F"]
    assert "thinking" not in steps["G"] and steps["G"]["output_config"]["effort"] == "low"
    assert "effort" not in steps["H"]["output_config"] and "thinking" in steps["H"]
    for step in "ABCDEFGH":
        assert steps[step]["max_tokens"] <= 64
    system = steps["I"]["system"]
    assert system[-1]["cache_control"] == {"type": "ephemeral"} and steps["I"]["max_tokens"] == L.MAX_TOKENS
    assert '"utterance": "%s"' % L.WARMUP_TEXT in steps["I"]["messages"][0]["content"]


def test_probe_skips_thinking_step_for_models_that_reject_it():
    steps = {step: params for step, _, params in P.build_steps("claude-sonnet-5-5")}
    assert steps["C"] is None and all("thinking" not in p for k, p in steps.items() if p)


def test_probe_fake_table_bisect_and_summary(capsys):
    assert P.main(["--fake"]) == 1
    out = capsys.readouterr().out
    rows = table(out)
    steps = [row[0] for row in rows]
    assert steps[:9] == list("ABCDEFGHI") and steps[9:15] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert "요약: 모든 단계 통과" in out and "갈래 줄이기" not in out  # 서버 스키마(③″)는 가짜 한도 안
    assert "sk-ant-api03-FAKEFAKE" not in out and "sk-***" in out  # 후보 S2~S5는 가짜 한도로 400
    for row in rows:
        assert len(row) == 12 and len(row[11]) <= P.DETAIL_MAX
    f_row = next(r for r in rows if r[0] == "F")
    assert f_row[2] == "5" and int(f_row[3]) == P.schema_chars(llm_schema())  # 갈래·글자 칸
    assert f_row[4] == "35"  # 칸
    assert next(r for r in rows if r[0] == "A")[2:7] == ["-"] * 5
    assert [r[0] for r in rows][-7:] == ["T1", "T2", "T3", "P1", "P2", "P3a", "P3b"]
    assert "채택 규칙: 가짜 6갈래를 더해도 통과하는 가장 가벼운 단계" in out


def test_probe_bisects_server_schema_when_f_fails(capsys):
    rows = P.run_probe(P.fake_create(max_branches=2), "claude-haiku-5-5", shapes=False, extra=False)
    out = capsys.readouterr().out
    assert [r["step"] for r in rows][9:] == ["F/2"] and "갈래 줄이기: 2갈래까지는 통과" in out
    assert "요약: 여기서 처음 실패 → F" in out


def test_probe_counts_calls_and_never_prints_bodies(capsys):
    seen = []
    create = P.fake_create(max_branches=100)

    def counting(**params):
        seen.append(params)
        return create(**params)
    rows = P.run_probe(counting, "claude-haiku-5-5", shapes=False, extra=False)
    out = capsys.readouterr().out
    assert len(seen) == 9 and all(r["status"] == "200" for r in rows)
    assert "요약: 모든 단계 통과" in out and "갈래 줄이기" not in out and "채택 규칙" not in out
    assert "너는 차량용" not in out and "안녕" not in out  # 요청 본문을 찍지 않는다


def test_probe_reads_only_key_and_model_from_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# c\nANTHROPIC_API_KEY=%s\nLLM_MODEL=claude-haiku-5-5\nOTHER=1\nexport LLM_ENABLED=true\n" % KEY,
                   encoding="utf-8")
    for name in ("ANTHROPIC_API_KEY", "LLM_MODEL", "OTHER", "LLM_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    P.read_env_file(env)
    import os
    assert os.environ["ANTHROPIC_API_KEY"] == KEY and os.environ["LLM_MODEL"] == "claude-haiku-5-5"
    assert "OTHER" not in os.environ and "LLM_ENABLED" not in os.environ


def test_probe_without_key_stops(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert P.main([]) == 2
    assert "ANTHROPIC_API_KEY가 없다" in capsys.readouterr().out


def test_describe_success_row():
    usage = SimpleNamespace(input_tokens=100, output_tokens=7, cache_read_input_tokens=0, cache_creation_input_tokens=90)
    row = P.describe(result=SimpleNamespace(stop_reason="end_turn", usage=usage))
    assert row == {"status": "200", "stop": "end_turn", "usage": "in 100 / out 7 / cache r0 w90", "error": ""}


# --- 스키마 모양 후보 -------------------------------------------------------------------------


def table(out):
    return [[c.strip() for c in line.split("|")[1:-1]] for line in out.splitlines()
            if line.startswith("| ") and not line.startswith("| 단계")]


ALL = [b["properties"]["type"]["const"] for b in per_intent_schema()["properties"]["intent"]["anyOf"]]
NO_SLOTS = {"approve", "reject", "hold", "stop_suggestions", "end_trip", "depart", "unknown"}


def names(schema):
    return [P.intent_names(b) for b in P.branches_of(schema)]


def walk_objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from walk_objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_objects(value)


def shapes():
    return {step: (label, schema) for step, label, schema in P.candidate_shapes(per_intent_schema())}


def test_candidate_shapes_are_built_as_planned():
    before = json.dumps([llm_schema(), per_intent_schema()], sort_keys=True)
    built = shapes()
    assert json.dumps([llm_schema(), per_intent_schema()], sort_keys=True) == before  # 서버 쪽은 그대로
    assert [n[0] for n in names(built["S1"][1])] == ALL[-11:]
    s2 = json.dumps(built["S2"][1], ensure_ascii=False)
    assert P.branch_count(built["S2"][1]) == 24 and '"replaces"' not in s2 and '"conditions": {"type": "string"' in s2
    for step, count in (("S3", 17), ("S4", 17), ("S5", 15), ("S6", 3)):
        schema = built[step][1]
        assert P.branch_count(schema) == count, step
        flat = [n for group in names(schema) for n in group]
        assert sorted(flat) == sorted(ALL), step  # 의도 24개가 정확히 한 번씩
    s1 = names(built["S3"][1])
    assert set(NO_SLOTS) in [set(g) for g in s1] and ["recommend", "set_condition"] in s1
    s4 = built["S4"][1]
    assert "properties" in s4["$defs"]["condition"]
    refs = json.dumps(s4).count('"$ref": "#/$defs/condition"')
    assert refs == 3 and '"replaces"' not in json.dumps(s4["properties"])  # ①의 조건 갈래 3개가 가리킨다
    s5 = P.branches_of(built["S5"][1])
    family = [b for b in s5 if "recommend" in P.intent_names(b)][0]
    assert set(P.intent_names(family)) == set(P.CONDITION_INTENTS)
    assert set(family["properties"]["slots"]["properties"]) == {"conditions", "place", "area"}
    s6 = P.branches_of(built["S6"][1])
    assert set(P.intent_names(s6[0])) == NO_SLOTS and s6[0]["properties"]["slots"]["properties"] == {}
    rest = s6[2]["properties"]["slots"]["properties"]
    assert len(rest) == 20 and set(rest["what"]["enum"]) >= {"rest", "detail", "mode", "itinerary"}  # enum은 합친다
    sizes = [P.schema_chars(built[s][1]) for s in ("S3", "S5", "S6")]
    assert sizes == sorted(sizes, reverse=True) and sizes[0] < P.schema_chars(per_intent_schema())


def test_candidate_shapes_keep_structured_output_rules():
    for step, (label, schema) in shapes().items():
        for obj in walk_objects(P.with_fakes(schema)):
            assert obj["additionalProperties"] is False, (step, obj)
            assert obj["required"] == list(obj["properties"]), (step, obj)


def test_fake_branches_have_six_distinct_shapes():
    fakes = P.fake_branches()
    slot_shapes = {json.dumps(b["properties"]["slots"], sort_keys=True) for b in fakes}
    real = {json.dumps(P.strip_descriptions(b["properties"]["slots"]), sort_keys=True) for b in P.branches_of(per_intent_schema())}
    assert len(fakes) == 6 and len(slot_shapes) == 6 and not slot_shapes & real
    base = shapes()["S6"][1]
    assert P.branch_count(P.with_fakes(base)) == 9 and P.branch_count(base) == 3


def run(create, capsys):
    seen = []

    def counting(**params):
        seen.append(params)
        return create(**params)
    rows = P.run_probe(counting, "claude-haiku-5-5", basics=False, extra=False)
    return rows, seen, capsys.readouterr().out


def test_adopts_lightest_shape_that_survives_six_fakes(capsys):
    # 갈래 21개까지 통과하는 가짜: ①(17)·①+$defs(17) 통과, 가짜를 더하면 23이라 실패, ②+가짜 21은 통과
    rows, seen, out = run(P.fake_create(max_branches=21), capsys)
    steps = [r["step"] for r in rows]
    assert steps == ["S1", "S2", "S3", "S4", "S5", "S6", "S7/S3", "S7/S4", "S7/S5", "S8a", "S8b"]
    assert [r["status"] for r in rows][6:9] == ["400", "400", "200"]
    assert "채택 규칙: 가짜 6갈래를 더해도 통과하는 가장 가벼운 단계(①, ①+$defs, ②, ③ 순) → S5 ②" in out
    assert len(seen) == 11
    s8 = seen[-1]
    assert s8["output_config"]["format"]["schema"] == shapes()["S5"][1]
    assert s8["system"][-1]["cache_control"] == {"type": "ephemeral"} and s8["max_tokens"] == L.MAX_TOKENS
    assert P.PROBE_UTTERANCE in s8["messages"][0]["content"] and seen[-2] == s8  # 같은 요청 두 번(캐시 쓰기·읽기)
    assert P.PROBE_UTTERANCE not in out and "너는 차량용" not in out and "안녕" not in out  # 본문은 출력하지 않는다
    assert "probe_fake" not in out


def test_no_candidate_passes(capsys):
    rows, seen, out = run(P.fake_create(max_branches=2), capsys)
    assert [r["step"] for r in rows] == ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"]
    assert [r["status"] for r in rows][-2:] == ["건너뜀", "건너뜀"] and len(seen) == 6
    assert "→ 없음" in out


def test_all_pass_adopts_first_shape(capsys):
    rows, seen, out = run(P.fake_create(max_branches=100), capsys)
    assert [r["step"] for r in rows][6:] == ["S7/S3", "S8a", "S8b"] and len(seen) == 9
    assert "→ S3 ①" in out


def test_shapes_only_flag_skips_basic_steps(capsys):
    P.main(["--fake", "--shapes-only"])
    steps = [r[0] for r in table(capsys.readouterr().out)]
    assert steps[0] == "S1" and "A" not in steps and not any(s.startswith("F/") for s in steps)
    assert len(steps) <= 12 and "T1" not in steps


# --- 추가 측정(T1~T3, ③″) --------------------------------------------------------------------


def test_metrics_exclude_descriptions_and_count_fields():
    schema = {"type": "object", "properties": {
        "a": {"type": "string", "description": "설명은 세지 않는다"},
        "b": {"type": "string", "enum": ["x", "y"]},
        "c": {"type": "array", "items": {"type": "string"}},
        "d": {"type": "object", "properties": {"e": {"type": "boolean"}, "f": {"type": "integer"},
                                               "g": {"type": "string", "const": "k"}},
              "required": ["e", "f", "g"], "additionalProperties": False}},
        "required": ["a", "b", "c", "d"], "additionalProperties": False}
    m = P.shape_metrics(schema)
    assert m["fields"] == 7 and m["free"] == 2 and m["leaves"] == 6  # c의 items도 끝 칸
    assert m["chars"] == P.schema_chars(schema) == len(json.dumps(P.strip_descriptions(schema), ensure_ascii=False,
                                                                    separators=(",", ":")))
    assert "설명" not in json.dumps(P.strip_descriptions(schema), ensure_ascii=False)


def test_metrics_match_measured_shapes():
    """Fable 분석 표의 수치(같은 자)를 다시 낸다: 글자, 칸, 자유 문자열, 끝 칸."""
    built = shapes()
    expected = {"S1": (3545, 39, 10, 27), "S6": (3157, 37, 13, 32), "S5": (5775, 65, 16, 48),
                "S4": (6432, 72, 17, 51), "S2": (7299, 81, 19, 56), "S3": (7321, 84, 21, 63)}
    for step, values in expected.items():
        m = P.shape_metrics(built[step][1])
        assert (m["chars"], m["fields"], m["free"], m["leaves"]) == values, step
    m = P.shape_metrics(P.with_fakes(built["S6"][1]))
    assert (m["chars"], m["fields"], m["free"], m["leaves"]) == (5140, 62, 16, 49)


def extras():
    return {step: schema for step, _, schema in P.extra_shapes(per_intent_schema())}


@pytest.mark.parametrize("step,chars,fields,free,leaves", [
    ("T1", 3317, 41, 17, 36),   # 자유 문자열만 넘긴다(통과 최대 13)
    ("T2", 4067, 67, 13, 62),   # 칸·끝 칸만 넘긴다(통과 최대 58·43)
    ("T3", 5626, 38, 13, 33),   # 글자만 넘긴다(통과 최대 4,962)
    ("P1", 3379, 35, 7, 28),    # ③″
    ("P2", 4283, 43, 7, 36),    # ③″ + 의도 12개
])
def test_extra_shapes_have_planned_numbers(step, chars, fields, free, leaves):
    m = P.shape_metrics(extras()[step])
    assert (m["fields"], m["free"], m["leaves"]) == (fields, free, leaves)
    assert abs(m["chars"] - chars) <= chars * 0.03, m["chars"]  # 글자는 "약"(칸 이름·순서에 따라 조금 다르다)
    passed_max = {"chars": 4962, "fields": 58, "free": 13, "leaves": 43}
    over = {k for k, v in passed_max.items() if m[k] > v}
    assert over == {"T1": {"free"}, "T2": {"fields", "leaves"}, "T3": {"chars"}}.get(step, set()), over


def test_3pp_shape_is_built_as_planned():
    before = json.dumps(llm_schema(), sort_keys=True)
    built = extras()
    assert json.dumps(llm_schema(), sort_keys=True) == before
    assert built["P1"] == llm_schema()  # P1은 서버 스키마 그대로
    p1 = P.branches_of(built["P1"])
    groups = [P.intent_names(b) for b in p1]
    assert len(p1) == 5 and sorted(n for g in groups for n in g) == sorted(ALL)
    assert set(groups[0]) == NO_SLOTS and set(groups[1]) == set(P.CONDITION_INTENTS)
    assert set(groups[2]) == {"revert", "more_details", "set_mode", "ask_status"} and groups[3] == ["answer"]
    assert set(groups[4]) == {"set_margin", "select_candidate", "remember", "forget", "find_similar", "request_rest",
                              "ui_action", "edit_plan"}
    slots = [b["properties"]["slots"]["properties"] for b in p1]
    assert set(slots[1]) == {"place", "area", "conditions"} and set(slots[2]) == {"which", "what", "mode"}
    assert list(slots[4]) == ["place", "text", "names", "numbers", "margin", "key", "scope", "target", "action", "op"]
    assert P.strip_descriptions(slots[4]["numbers"]) == {"type": "array", "items": {"type": "integer"}}
    assert all("enum" in slots[4][k] for k in ("margin", "key", "scope", "target", "action", "op"))
    p2 = P.branches_of(built["P2"])
    added = [n for b in p2 for n in P.intent_names(b) if n.startswith("new_")]
    assert len(added) == 12 and len(p2) == 5
    new_fields = [k for b in p2 for k in b["properties"]["slots"]["properties"] if k.startswith("new_")]
    assert len(new_fields) == 8  # 슬롯 없는 4개는 type 값만
    for step, schema in built.items():
        for obj in walk_objects(schema):
            assert obj["additionalProperties"] is False and obj["required"] == list(obj["properties"]), step


@pytest.mark.parametrize("statuses,expected", [
    (("200", "200", "200"), "혼합(T1~T3 모두 통과: 한 수치가 아니다)"),
    (("400", "200", "200"), "자유 문자열 수"),
    (("200", "400", "200"), "칸 수"),
    (("200", "200", "400"), "글자 수"),
    (("400", "400", "200"), "혼합(T1 자유 문자열 수·T2 칸 수 실패)"),
    (("200", "APITimeoutError", "400"), "판정 불가(400이 아닌 실패)"),
])
def test_estimate_limit(statuses, expected):
    assert P.estimate_limit(dict(zip(("T1", "T2", "T3"), statuses))) == expected


def metric_create(limit_key, limit):
    """설명 뺀 수치 하나가 limit을 넘으면 400을 내는 가짜(실제 한도 흉내)."""
    ok = P.fake_create()

    def create(**params):
        schema = params["output_config"]["format"]["schema"]
        if P.shape_metrics(schema)[limit_key] > limit:
            raise P.FakeBadRequest("The compiled grammar is too large (fake). sk-ant-api03-FAKEFAKE")
        return ok(**params)
    return create


def run_extra(create, capsys):
    seen = []

    def counting(**params):
        seen.append(params)
        return create(**params)
    rows = P.run_probe(counting, "claude-haiku-5-5", basics=False, shapes=False)
    return rows, seen, capsys.readouterr().out


def test_extra_free_string_limit(capsys):
    rows, seen, out = run_extra(metric_create("free", 13), capsys)
    assert [r["step"] for r in rows] == ["T1", "T2", "T3", "P1", "P2", "P3a", "P3b"]
    assert [r["status"] for r in rows] == ["400", "200", "200", "200", "200", "200", "200"]
    assert "추정 한도: 자유 문자열 수 (T1 400, T2 200, T3 200)" in out
    assert "③″: 통과 / ③″ + 의도 12개: 통과" in out
    assert len(seen) == 7 and seen[-1] == seen[-2]  # 같은 요청 두 번
    p3 = seen[-1]
    assert p3["output_config"]["format"]["schema"] == extras()["P1"] and p3["max_tokens"] == L.MAX_TOKENS
    assert p3["system"][-1]["cache_control"] == {"type": "ephemeral"} and P.PROBE_UTTERANCE in p3["messages"][0]["content"]
    assert P.PROBE_UTTERANCE not in out and "너는 차량용" not in out and "안녕" not in out  # 본문은 출력하지 않는다
    assert "sk-ant-api03-FAKEFAKE" not in out and "new_choose" not in out and "probe_long_enum" not in out
    row = next(r for r in table(out) if r[0] == "T1")
    assert row[2:7] == ["3", "3317", "41", "17", "36"]


def test_extra_char_limit_and_3pp_fails(capsys):
    rows, seen, out = run_extra(metric_create("chars", 3300), capsys)
    assert [r["status"] for r in rows][:5] == ["400", "400", "400", "400", "400"]
    assert rows[-1]["step"] == "P3" and rows[-1]["status"] == "건너뜀" and len(seen) == 5
    assert "추정 한도: 혼합(T1 자유 문자열 수·T2 칸 수·T3 글자 수 실패)" in out
    assert "③″: 실패 / ③″ + 의도 12개: 실패" in out


def test_extra_field_limit(capsys):
    rows, seen, out = run_extra(metric_create("fields", 60), capsys)
    assert "추정 한도: 칸 수" in out and "③″: 통과 / ③″ + 의도 12개: 통과" in out


def test_extra_only_flag(capsys):
    P.main(["--fake", "--extra-only"])
    out = capsys.readouterr().out
    assert [r[0] for r in table(out)] == ["T1", "T2", "T3", "P1", "P2", "P3a", "P3b"]
    assert "채택 규칙" not in out and "추정 한도" in out
    with pytest.raises(SystemExit):
        P.main(["--fake", "--extra-only", "--shapes-only"])


def test_probe_marks_grammar_400_with_the_server_detector(capsys):
    """400마다 서버와 같은 판정(nlu.llm.grammar_too_large)을 하고 끝에 모은다(auto 전환 조건과 같다)."""
    rows = P.run_probe(P.fake_create(max_branches=2), "claude-haiku-5-5", shapes=False, extra=False)
    out = capsys.readouterr().out
    grammar = [r["step"] for r in rows if r["grammar"]]
    assert grammar and set(grammar) <= {"F", "G", "H", "I"} and all(r["status"] == "400" for r in rows if r["grammar"])
    assert "문법 크기 400(서버 auto면 plain으로 바꾸는 오류): %s" % ", ".join(grammar) in out
    assert P.grammar_too_large is L.grammar_too_large


def test_probe_grammar_line_is_none_when_all_pass(capsys):
    P.run_probe(P.fake_create(max_branches=100), "claude-haiku-5-5", shapes=False, extra=False)
    assert "문법 크기 400(서버 auto면 plain으로 바꾸는 오류): 없음" in capsys.readouterr().out
