"""일반 JSON 방식(PR B): LLM_OUTPUT_MODE, 예열 문법 크기 400 → plain 자동 전환, plain 요청 모양, 관대한 해석, 안전.

실제 Claude API는 부르지 않는다(가짜 클라이언트). 발화·응답 본문은 로그·지표에 남지 않는다.
"""

import asyncio
import json
import logging

import pytest

import schemas as s
from app.core import shutdown_engine_pool
from gate_helpers import fresh_core, plan
from nlu import llm as L
from nlu import llm_schema as LS
from nlu.llm_prompt import SYSTEM_PROMPT, build_prompt, plain_output_guide
from nlu.llm_types import llm_metrics
from test_llm_core import SECRET, ApiError, FakeClient, call, ctx, install, last_metric, ok, response, run_turn
from test_nlu import golden, golden_ctx

I = s.IntentType


@pytest.fixture(autouse=True)
def fresh_state():
    L.install()
    shutdown_engine_pool()
    yield
    L.install()
    shutdown_engine_pool()


class BadRequest(Exception):
    """SDK APIStatusError와 같은 칸을 가진 가짜 400."""

    def __init__(self, message, status_code=400, body=None, api_message=True):
        super().__init__("Error code: %d - %s" % (status_code, message))
        self.status_code = status_code
        self.body = body
        if api_message:
            self.api_message = message


GRAMMAR = "output_config.format.schema: The compiled grammar is too large. Reduce the schema."
COMPLEX = "output_config.format.schema: Schema is too complex for compilation."
REAL = ("status=400 type=invalid_request_error The compiled grammar is too large, which would cause performance "
        "issues. Simplify your tool schemas or reduce the number of strict tools.")


def plain_text(intent, slots=None, certainty="clear", drop_empty=True, fence=True):
    """일반 JSON 방식의 응답 글: 빈 칸을 빼고 코드 울타리로 감싼다(모델이 흔히 하는 모양)."""
    body = LS.to_llm_output(intent, slots or {}, certainty)
    if drop_empty:
        body["intent"]["slots"] = {k: v for k, v in body["intent"]["slots"].items()
                                   if v not in ("", [], False, LS.UNSPECIFIED)}
    text = json.dumps(body, ensure_ascii=False)
    return "```json\n%s\n```" % text if fence else text


def plain(text_or_result):
    return response(text=text_or_result) if isinstance(text_or_result, str) else text_or_result


def install_plain(*results, **kw):
    return install(FakeClient(*[plain(r) for r in results]), output_setting="plain", output_mode="plain", **kw)


# --- 1. 문법 크기 400 판정 -----------------------------------------------------------------------


@pytest.mark.parametrize("error", [
    BadRequest(GRAMMAR),
    BadRequest(COMPLEX),
    BadRequest("The compiled GRAMMAR is Too Large"),
    BadRequest("x", body={"error": {"message": GRAMMAR}}, api_message=False),
    BadRequest(GRAMMAR, api_message=False),  # str(error)에만 있는 경우
    BadRequest(REAL),  # 실제로 받은 문구
    BadRequest("output_config.format.schema: invalid type"),  # schema
    BadRequest("Failed to compile the response format"),  # compil
])
def test_grammar_too_large_detects(error):
    assert L.grammar_too_large(error) is True


@pytest.mark.parametrize("error", [
    BadRequest("invalid x-api-key"),
    BadRequest("Your credit balance is too low to access the Anthropic API."),
    BadRequest("max_tokens: request too large for model"),  # too large지만 grammar가 아니다
    BadRequest("messages: assistant prefill is not supported"),
    BadRequest(GRAMMAR, status_code=401),
    BadRequest(GRAMMAR, status_code=500),
    ApiError(400),
    asyncio.TimeoutError(),
])
def test_grammar_too_large_ignores_other_errors(error):
    assert L.grammar_too_large(error) is False


# --- 2. 설정·시작 로그·상태 -----------------------------------------------------------------------


@pytest.mark.parametrize("value, setting, mode", [
    (None, "auto", "structured"), ("", "auto", "structured"), ("auto", "auto", "structured"),
    ("structured", "structured", "structured"), ("PLAIN", "plain", "plain"), (" plain ", "plain", "plain"),
    ("json", "auto", "structured"),
])
def test_start_reads_output_mode(value, setting, mode):
    env = {} if value is None else {"LLM_OUTPUT_MODE": value}
    st = L.start(env)
    assert (st.output_setting, st.output_mode) == (setting, mode)


def test_start_log_names_output_setting(monkeypatch, caplog):
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(AsyncAnthropic=lambda: object(),
                                                                  Timeout=lambda total, connect: total))
    env = {"LLM_ENABLED": "true", "ANTHROPIC_API_KEY": "sk-ant-fake", "LLM_OUTPUT_MODE": "plain"}
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        L.start(env)
    assert [r.getMessage() for r in caplog.records] == ["LLM 켜짐, claude-haiku-5-5, 출력 plain",
                                                        "LLM 연결 유지 SDK 기본, 데우기 꺼짐"]


def test_install_default_keeps_structured():
    st = L.install()
    assert (st.output_setting, st.output_mode) == ("structured", "structured")
    assert L.status()["output_mode"] == "structured"


# --- 3. 예열 전환 -------------------------------------------------------------------------------


def warm(*results, setting="auto"):
    fake = FakeClient(*results)
    install(fake, output_setting=setting, output_mode="structured")
    return fake, asyncio.run(L.warm_up())


def test_auto_switches_to_plain_on_grammar_400_and_warms_again(caplog):
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        fake, result = warm(BadRequest(GRAMMAR), ok(I.START_TRAVEL))
    st = L.state()
    assert result is None and st.output_mode == "plain" and st.output_setting == "auto"
    assert st.stopped is None and st.bad_requests_in_row == 0 and st.enabled
    assert len(fake.calls) == 2
    assert "format" in fake.calls[0]["output_config"] and fake.calls[1]["output_config"] == {"effort": "low"}
    assert fake.calls[1]["max_tokens"] == L.PLAIN_MAX_TOKENS
    messages = [r.getMessage() for r in caplog.records]
    assert any("plain으로 바꾼다" in m for m in messages)
    assert [m for m in messages if "예열 끝" in m] == ["LLM 예열 끝, 출력 plain"]
    assert L.status()["output_mode"] == "plain"


def test_auto_switch_then_plain_warm_up_failure_does_not_loop():
    fake, result = warm(BadRequest(GRAMMAR), BadRequest(GRAMMAR))
    assert result == "llm_bad_request" and L.state().output_mode == "plain" and len(fake.calls) == 2
    assert L.state().stopped is None  # 예열은 연속 400에 세지 않는다


@pytest.mark.parametrize("error, failure", [
    (BadRequest("Your credit balance is too low"), "llm_bad_request"),
    (BadRequest("invalid request format"), "llm_bad_request"),
    (ApiError(401), "llm_auth"),
    (asyncio.TimeoutError(), "llm_timeout"),
])
def test_auto_keeps_structured_on_other_failures(error, failure):
    fake, result = warm(error)
    assert result == failure and L.state().output_mode == "structured" and len(fake.calls) == 1
    assert (L.state().stopped == "llm_auth") is (failure == "llm_auth")


def test_explicit_structured_does_not_switch():
    fake, result = warm(BadRequest(GRAMMAR), setting="structured")
    assert result == "llm_bad_request" and L.state().output_mode == "structured" and len(fake.calls) == 1


def test_explicit_plain_warms_up_in_plain():
    fake = FakeClient(ok(I.START_TRAVEL))
    install(fake, output_setting="plain", output_mode="plain")
    assert asyncio.run(L.warm_up()) is None
    assert fake.calls[0]["output_config"] == {"effort": "low"}


def test_turn_after_switch_uses_plain():
    fake = FakeClient(BadRequest(GRAMMAR), ok(I.START_TRAVEL), response(text=plain_text(I.ASK_STATUS, {"what": "mode"})))
    install(fake, output_setting="auto", output_mode="structured")
    asyncio.run(L.warm_up())
    result = call()
    assert result.intent.type == I.ASK_STATUS and result.llm["mode"] == "plain" and "failure" not in result.llm
    assert "format" not in fake.calls[2]["output_config"]


def test_turn_grammar_400_after_warm_up_timeout_switches_without_counting():
    """예열이 시간 초과로 끝난 뒤 턴에서 문법 크기 400: plain으로 바꾸고 연속 400에 세지 않는다. 그 턴은 다시
    부르지 않고 되묻는다(llm_bad_request, mode는 시작 때의 structured). 다음 턴부터 plain."""
    fake = FakeClient(asyncio.TimeoutError(), BadRequest(REAL), response(text=plain_text(I.END_TRIP)))
    install(fake, output_setting="auto", output_mode="structured")
    assert asyncio.run(L.warm_up()) == "llm_timeout" and L.state().output_mode == "structured"
    result = call()
    st = L.state()
    assert result.intent.type == I.UNKNOWN and result.llm["failure"] == "llm_bad_request"
    assert result.llm["mode"] == "structured" and len(fake.calls) == 2  # 그 턴은 다시 부르지 않는다
    assert st.output_mode == "plain" and st.bad_requests_in_row == 0 and st.stopped is None
    nxt = call()
    assert nxt.intent.type == I.END_TRIP and nxt.llm["mode"] == "plain" and "format" not in fake.calls[2]["output_config"]


def test_turn_switch_is_once_then_plain_400s_count_and_stop():
    install(FakeClient(BadRequest(GRAMMAR)), output_setting="auto", output_mode="structured")
    call()
    assert L.state().output_mode == "plain" and L.state().bad_requests_in_row == 0
    for n in range(1, L.BAD_REQUESTS_TO_STOP + 1):
        assert call().llm["failure"] == "llm_bad_request" and L.state().bad_requests_in_row == n
    assert L.state().stopped == "llm_bad_request" and L.state().output_mode == "plain"


def test_turn_grammar_400_with_fixed_structured_counts():
    install(FakeClient(BadRequest(GRAMMAR)), output_setting="structured", output_mode="structured")
    for n in range(1, L.BAD_REQUESTS_TO_STOP + 1):
        assert call().llm["failure"] == "llm_bad_request" and L.state().bad_requests_in_row == n
    assert L.state().output_mode == "structured" and L.state().stopped == "llm_bad_request"


def test_turn_other_400_in_auto_counts():
    install(FakeClient(BadRequest("Your credit balance is too low")), output_setting="auto", output_mode="structured")
    call()
    assert L.state().output_mode == "structured" and L.state().bad_requests_in_row == 1


def test_mode_metric_is_the_mode_at_call_start():
    """호출 중에 다른 곳(예열·다른 턴)이 plain으로 바꿔도 이 호출의 mode와 해석 방식은 시작 값(structured)."""
    def switch_during_call(kw):
        L.state().output_mode = "plain"
        return ok(I.END_TRIP)
    install(FakeClient(switch_during_call), output_setting="auto", output_mode="structured")
    result = call()
    assert result.intent.type == I.END_TRIP and result.llm["mode"] == "structured" and "failure" not in result.llm
    assert L.state().output_mode == "plain"


def test_turn_400_after_concurrent_switch_is_not_counted():
    """structured로 시작한 호출이 문법 400을 받았는데 그새 다른 곳이 이미 plain으로 바꿨으면 세지 않는다(로그도 한 번)."""
    def other_switched(kw):
        L.state().output_mode = "plain"
        raise BadRequest(GRAMMAR)
    install(FakeClient(other_switched), output_setting="auto", output_mode="structured")
    assert call().llm["mode"] == "structured" and L.state().bad_requests_in_row == 0


# --- 4. plain 요청 모양 ------------------------------------------------------------------------


def test_plain_request_has_no_schema_no_prefill_and_small_max_tokens():
    fake = install_plain(plain_text(I.END_TRIP)).client
    call()
    kw = fake.calls[0]
    assert set(kw) == {"model", "max_tokens", "system", "messages", "output_config", "thinking"}
    assert kw["output_config"] == {"effort": "low"} and kw["max_tokens"] == L.PLAIN_MAX_TOKENS == 300
    assert [m["role"] for m in kw["messages"]] == ["user"]  # 미리 채우기(assistant) 없음
    assert kw["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert kw["system"][0]["text"] == SYSTEM_PROMPT + "\n\n" + plain_output_guide()
    assert "json_schema" not in json.dumps(kw, ensure_ascii=False)


def test_plain_prompt_is_fixed_and_user_message_is_unchanged():
    a = build_prompt("안녕", ctx(), "plain")
    b = build_prompt("안녕", ctx(), "plain")
    structured = build_prompt("안녕", ctx())
    assert a == b and a[1] == structured[1]
    assert structured[0][0]["text"] == SYSTEM_PROMPT
    with pytest.raises(ValueError):
        build_prompt("안녕", ctx(), "auto")


def test_plain_guide_covers_every_intent_and_group_field():
    guide = plain_output_guide()
    for intent in s.SLOT_MODELS:
        assert intent.value in guide
    for group in LS.GROUPS:
        for name in LS._group_fields(group):
            assert '"%s"' % name in guide
    assert "proposal_id" not in guide and "margin_min" not in guide and "meridiem" not in guide
    assert guide.count("발화 ") >= 2


def test_plain_guide_examples_omit_silent_fields_and_parse_leniently():
    from nlu.llm_prompt import PLAIN_EXAMPLES, plain_example

    assert 2 <= len(PLAIN_EXAMPLES) <= 3
    guide = plain_output_guide()
    assert "빼도 된다" in guide
    for _text, intent, slots in PLAIN_EXAMPLES:
        body = plain_example(intent, slots)
        assert json.dumps(body, ensure_ascii=False) in guide
        text = json.dumps(body["intent"]["slots"], ensure_ascii=False)
        assert '""' not in text and "[]" not in text and "false" not in text and "unspecified" not in text
        assert LS.parse_llm_output(body, lenient=True)[:2] == (intent, slots)
        if LS.intent_group(intent) != "none":  # 칸을 뺐으니 구조화 방식(엄격)으로는 받지 않는 모양이다
            with pytest.raises(LS.LlmShapeError):
                LS.parse_llm_output(body)


# --- 5. 관대한 해석(응답 글 변형) -----------------------------------------------------------------


FULL = json.dumps(LS.to_llm_output(I.SET_MODE, {"mode": "daily"}), ensure_ascii=False)


@pytest.mark.parametrize("text", [
    FULL,
    "```json\n%s\n```" % FULL,
    "```\n%s\n```" % FULL,
    "알겠습니다. 결과는 다음과 같습니다:\n%s\n이상입니다." % FULL,
    FULL + " }}} 꼬리",
    '{"certainty": "clear", "intent": {"type": "set_mode", "slots": {"mode": "daily"}}}',  # 빠진 칸
    '{"certainty": "clear", "intent": {"type": "set_mode", "slots": {"mode": "daily", "which": null, "what": null}}}',
    '{"certainty": "Clear", "intent": {"type": "SET_MODE", "slots": {"mode": "Daily"}}}',
])
def test_plain_variants_parse(text):
    install_plain(text)
    result = call()
    assert "failure" not in result.llm, result.llm
    assert (result.intent.type, result.intent.slots, result.intent.certainty) == (I.SET_MODE, {"mode": "daily"}, "clear")


def test_plain_missing_slots_is_empty():
    install_plain('{"certainty": "likely", "intent": {"type": "end_trip"}}')
    result = call()
    assert (result.intent.type, result.intent.slots, result.intent.certainty) == (I.END_TRIP, {}, "likely")


@pytest.mark.parametrize("text", [
    '{"intent": {"type": "end_trip"}}',
    '{"certainty": null, "intent": {"type": "end_trip"}}',
    '{"certainty": "", "intent": {"type": "end_trip"}}',
])
def test_plain_missing_or_null_certainty_is_rejected(text):
    install_plain(text)
    result = call()
    assert result.intent.type == I.UNKNOWN and result.llm["failure"] == "llm_invalid_json"


@pytest.mark.parametrize("depth", [50_000, 200_000])
def test_deeply_nested_output_is_invalid_json(depth):
    """깊게 중첩된 출력(RecursionError)도 llm_invalid_json으로 센다(두 방식 모두)."""
    text = "[" * depth + "]" * depth
    body = '{"certainty": "clear", "intent": ' + text + "}"
    install_plain(body)
    assert call().llm["failure"] == "llm_invalid_json"
    install(FakeClient(response(text=body)))
    assert call().llm["failure"] == "llm_invalid_json"


def test_recursion_error_while_parsing_is_invalid_json(monkeypatch):
    def deep(*a, **kw):
        raise RecursionError("maximum recursion depth exceeded")
    monkeypatch.setattr(L, "parse_llm_output", deep)
    install_plain(plain_text(I.END_TRIP))
    result = call()
    assert result.intent.type == I.UNKNOWN and result.llm["failure"] == "llm_invalid_json"


def test_plain_condition_items_get_defaults():
    install_plain('{"certainty": "clear", "intent": {"type": "recommend", '
                  '"slots": {"conditions": [{"key": "place_type", "value": "공원"}]}}}')
    result = call()
    assert result.intent.slots == {"conditions": [{"key": "place_type", "value": "공원"}]}


@pytest.mark.parametrize("text, failure", [
    ("", "llm_invalid_json"),
    ("분류할 수 없습니다", "llm_invalid_json"),
    (FULL + "\n" + FULL, "llm_invalid_json"),  # 객체가 둘이면 어느 것이 답인지 모른다
    ("```json\n%s\n```\n또는 {\"x\": 1}" % FULL, "llm_invalid_json"),
    ('{"certainty": "clear", "intent": {"type": "set_mode"', "llm_invalid_json"),  # 잘린 객체
    ('["set_mode"]', "llm_invalid_json"),
    ('{"certainty": "clear"}', "llm_invalid_json"),  # intent 없음
    ('{"certainty": "clear", "intent": {"slots": {}}}', "llm_invalid_json"),  # type 없음
    ('{"certainty": "clear", "intent": {"type": "fly"}}', "llm_invalid_json"),
    ('{"certainty": "sure", "intent": {"type": "end_trip"}}', "llm_invalid_json"),
    ('{"certainty": "clear", "confidence": 1.0, "intent": {"type": "end_trip"}}', "llm_invalid_json"),  # 모르는 칸
    ('{"certainty": "clear", "intent": {"type": "end_trip", "slots": {}, "source": "rule"}}', "llm_invalid_json"),
    ('{"certainty": "clear", "intent": {"type": "set_mode", "slots": {"mode": "party"}}}', "llm_invalid_slots"),
    ('{"certainty": "clear", "intent": {"type": "set_mode", "slots": {"mode": 3}}}', "llm_invalid_json"),
    ('{"certainty": "clear", "intent": {"type": "set_mode", "slots": {}}}', "llm_missing_required"),
    ('{"certainty": "clear", "intent": {"type": "recommend", "slots": {"conditions": [{"key": "colour", "value": "x"}]}}}',
     "llm_invalid_slots"),
    ('{"certainty": "clear", "intent": {"type": "recommend", "slots": {"conditions": [{"value": "x"}]}}}',
     "llm_missing_required"),
])
def test_plain_rejects(text, failure):
    install_plain(text)
    result = call()
    assert result.intent.type == I.UNKNOWN and result.llm["failure"] == failure


def test_structured_stays_strict():
    """구조화 방식은 빠진 칸·코드 울타리를 받지 않는다(예전과 같다)."""
    for text in ('{"certainty": "clear", "intent": {"type": "set_mode", "slots": {"mode": "daily"}}}',
                 "```json\n%s\n```" % FULL):
        install(FakeClient(response(text=text)))
        assert call().llm["failure"] == "llm_invalid_json"


def test_extract_json_object():
    assert LS.extract_json_object('앞 {"a": {"b": 1}} 뒤 }') == {"a": {"b": 1}}
    for bad in (None, "", "없음", "{", '{"a": }', '앞 {"a": {"b": 1}} 뒤 {"c": 2}', '{"a": 1}{'):
        with pytest.raises(ValueError):
            LS.extract_json_object(bad)


# --- 6. 안전: 해석 뒤 길은 같다 ---------------------------------------------------------------------


@pytest.mark.parametrize("slots", [
    {"proposal_id": "plan-1"},
    {"place": "양평"},
    {"text": "승인"},
    {"confirm": True},
])
def test_plain_no_slot_intent_rejects_any_slot(slots):
    """승인 대상(proposal_id)은 LLM 출력에서 오지 않는다: 슬롯 없는 의도에 칸이 오면 거절."""
    body = {"certainty": "clear", "intent": {"type": "approve", "slots": slots}}
    install_plain(json.dumps(body, ensure_ascii=False))
    result = call()
    assert result.intent.type == I.UNKNOWN and result.llm["failure"] == "llm_invalid_json"


def test_plain_proposal_id_in_write_slots_is_rejected():
    body = {"certainty": "clear", "intent": {"type": "select_candidate", "slots": {"names": ["a"], "proposal_id": "p"}}}
    install_plain(json.dumps(body))
    assert call().llm["failure"] == "llm_invalid_json"


def test_pipeline_plain_approve_clear_only_asks():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    install_plain(plain_text(I.APPROVE, certainty="clear"))
    run_turn(core, "그걸로 해 줘 비밀XYZ")
    assert core.store.get_proposal(proposal.id).status == "open"
    payload = last_metric(core).payload
    assert payload["understand_source"] == "llm" and payload["llm"]["mode"] == "plain"


def test_pipeline_plain_approve_with_proposal_id_does_not_approve():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    body = {"certainty": "clear", "intent": {"type": "approve", "slots": {"proposal_id": proposal.id}}}
    install_plain(json.dumps(body))
    run_turn(core, "그걸로 해 줘 비밀XYZ")
    assert core.store.get_proposal(proposal.id).status == "open"
    assert last_metric(core).payload["fallback_reason"] == "llm_invalid_json"


def test_pipeline_plain_end_trip_clear_only_asks():
    core, trip = fresh_core()
    install_plain(plain_text(I.END_TRIP, certainty="clear"))
    record = run_turn(core)
    assert record.reply.template_id == "ask.end_again"
    assert core.store.get_trip(trip.id).trip.status == "active"


def test_plain_format_failures_do_not_pause():
    install_plain(*["분류 불가"] * 8)
    for _ in range(8):
        assert call().llm["failure"] == "llm_invalid_json"
    st = L.state()
    assert st.paused_until == 0 and st.failures_in_row == 0 and st.stopped is None
    assert len(st.client.calls) == 8  # 쉬지 않고 매번 불렀다


def test_plain_metrics_carry_mode_but_no_text():
    core, trip = fresh_core()
    install_plain("```json\n" + SECRET + "\n```")
    run_turn(core)
    payload = last_metric(core).payload
    assert payload["llm"]["mode"] == "plain" and payload["llm"]["failure"] == "llm_invalid_json"
    assert SECRET not in json.dumps(payload, ensure_ascii=False)


def test_llm_metrics_mode_values():
    assert llm_metrics({"mode": "plain"}) == {"mode": "plain"}
    assert llm_metrics({"mode": "structured", "model": "m"}) == {"mode": "structured", "model": "m"}
    assert llm_metrics({"mode": SECRET}) is None
    assert llm_metrics({"mode": 3}) is None


def test_structured_usage_has_mode():
    install(FakeClient(ok(I.END_TRIP)))
    assert call().llm["mode"] == "structured"


@pytest.mark.parametrize("item", [g for g in golden() if g["expected"]["type"] != "unknown"][::5],
                         ids=lambda g: g["id"])
def test_structured_and_plain_give_same_result(item):
    """같은 기대값을 두 방식으로 돌려주면 해석 결과(의도·슬롯·certainty)가 같다."""
    exp = item["expected"]
    kind = I(exp["type"])
    context = golden_ctx(item)
    pending = context.pending_question
    body = LS.to_llm_output(kind, exp.get("slots") or {}, "clear", pending)
    install(FakeClient(response(body)))
    structured = asyncio.run(L.understand_llm(item["text"], context))
    slim = dict(body, intent=dict(body["intent"], slots={k: v for k, v in body["intent"]["slots"].items()
                                                          if v not in ("", [], False, LS.UNSPECIFIED)}))
    install_plain("```json\n%s\n```" % json.dumps(slim, ensure_ascii=False))
    plain_result = asyncio.run(L.understand_llm(item["text"], context))
    assert "failure" not in structured.llm and "failure" not in plain_result.llm
    assert structured.intent == plain_result.intent


@pytest.mark.parametrize("setting, mode", [("structured", "structured"), ("plain", "plain")])
def test_warm_up_done_log_names_actual_mode(caplog, setting, mode):
    install(FakeClient(ok(I.START_TRAVEL)), output_setting=setting, output_mode=mode)
    with caplog.at_level(logging.INFO, logger="nlu.llm"):
        assert asyncio.run(L.warm_up()) is None
    assert [r.getMessage() for r in caplog.records if "예열 끝" in r.getMessage()] == ["LLM 예열 끝, 출력 %s" % mode]
    assert [r.levelno for r in caplog.records if "예열 끝" in r.getMessage()] == [logging.INFO]


def test_plain_warm_up_400_after_switch_follows_turn_rules_on_turns():
    """예열에서 바꾼 뒤 plain도 400이면, 턴에서는 지금 규칙대로 세고 멈춘다(다시 바꾸지 않는다)."""
    install(FakeClient(BadRequest(GRAMMAR)), output_setting="auto", output_mode="structured")
    assert asyncio.run(L.warm_up()) == "llm_bad_request" and L.state().output_mode == "plain"
    for _ in range(L.BAD_REQUESTS_TO_STOP):
        call()
    assert L.state().stopped == "llm_bad_request"
