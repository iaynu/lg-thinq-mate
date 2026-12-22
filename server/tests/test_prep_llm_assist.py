"""준비 질문의 LLM 보조 선택(작업 A, 2026-12-21). 실제 Claude API는 부르지 않는다(가짜 클라이언트, tests/test_llm_core.py).

규칙 표(nlu/prep_answers.py, 시각 규칙, nlu/destinations.py)가 못 맞춘 말은 이미 있는 LLM 단계(nlu/llm.py understand_llm)로
간다. 그 단계는 걸린 질문의 보기를 순번("1"·"2"…)으로만 고르게 하고(nlu/llm_prompt.py), 서버가 순번을 보기 값으로 바꾼다
(nlu/llm_schema.py _choice_value: 범위 밖이면 llm_invalid_slots → 되묻기). LLM 확신도는 0.8로 묶이고(pipeline
cap_llm_confidence), 승인·거절·출발·종료는 0.9가 기준이라 LLM 경로로는 실행되지 않는다(app/pipeline.py MIN_CONFIDENCE_*).
여기서는 그 세 가지를 준비 질문에서 시험한다:
  (a) 규칙에 없는 말(tests/prep_llm_mismatch.json 20개)이 LLM이 고른 보기 값으로 풀린다.
  (b) 보기 밖·애매함·시간 초과·LLM 꺼짐은 되묻는다(질문은 그대로).
  (c) 실행 명령은 규칙이 받아 LLM을 부르지 않고, LLM이 실행 의도를 내도 실행하지 않는다.
"""

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, prep, scenario
from nlu import llm as L
from nlu.understand import understand

from test_destination_voice import Voice, waiting
from test_llm_core import APITimeoutError, FakeClient, ok
from test_llm_core import install as install_llm
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline

CASES = json.loads((Path(__file__).parent / "prep_llm_mismatch.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(autouse=True)
def llm_off_after():
    L.install()
    yield
    L.install()


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "places216")
    monkeypatch.setenv("TRAVEL_REGION_QUESTION", "off")  # 동행부터 묻는 순서로 본다(지역 먼저 묻기는 test_region_question.py)
    with TestClient(main.app) as client:
        yield client


def ordinal(key, value):
    """준비 질문 보기에서 value의 순번("1"부터, LLM이 내는 모양)."""
    values = [c.value for c in prep.question("t", key).choices]
    return str(values.index(value) + 1)


def at(voice, key):
    """말로 여행을 시작해 key 준비 질문이 걸린 상태로 만든다(앞 답은 모두 규칙이 받는 말)."""
    if key == "destination":
        voice.start_with_destination()
    else:
        voice.start()
        for answer, asked in (("혼자", "companions"), ("맛집", "mood")):
            if asked == key:
                break
            voice.say(answer)
    question = waiting(voice)
    assert question is not None and (question.condition_key or question.kind) == key
    return question


def user_text(kw):
    return json.dumps(kw.get("messages"), ensure_ascii=False)


# --- (a) 규칙에 없는 말이 보기 안의 값으로 풀린다 ------------------------------------------------------------


def test_the_mismatch_sentences_are_twenty_and_outside_the_rules():
    """시험 데이터 20개는 모두 규칙만으로는 못 맞춘다(LLM 꺼짐 = 되묻기). 규칙이 늘어 맞추게 되면 다른 문장으로 바꾼다."""
    assert len(CASES) == 20 and len({c["text"] for c in CASES}) == 20
    for case in CASES:
        ctx = s.UnderstandContext(session_id="s", trip_id="t", mode="travel",
                                  pending_question=prep.question("t", case["key"]))
        intent = asyncio.run(understand(case["text"], ctx))
        assert intent.type == s.IntentType.UNKNOWN, case["text"]
        assert case["value"] in [c.value for c in ctx.pending_question.choices]


@pytest.mark.parametrize("case", CASES, ids=[c["text"] for c in CASES])
def test_llm_picks_the_choice_for_a_sentence_the_rules_miss(http, case):
    def answer(kw):  # 목 LLM: 그 문장이 오면 사람이 뜻한 보기의 순번을 고른다
        assert case["text"] in user_text(kw)
        return ok(s.IntentType.ANSWER, {"value": ordinal(case["key"], case["value"])})

    client = FakeClient(answer)
    install_llm(client)
    voice = Voice(http)
    at(voice, case["key"])
    assert client.calls == []  # 앞 답은 규칙이 받았다
    reply = voice.say(case["text"])
    assert len(client.calls) == 1
    assert not reply.template_id.startswith("clarify"), reply.template_id
    after = waiting(voice)
    assert after is None or (after.condition_key or after.kind) != case["key"]  # 다음 질문으로 넘어갔다
    if case["key"] in ("mood", "companions") and case["value"] != "skip":
        stored = {c["key"]: c["value"] for c in voice.ledger()["conditions"]}
        assert stored.get(case["key"]) == case["value"]


# --- (b) 보기 밖·낮은 확신·시간 초과·꺼짐은 되묻는다 ----------------------------------------------------------


@pytest.mark.parametrize("value,certainty", [("9", "clear"), ("0", "clear"), ("food", "clear"), ("2", "ambiguous"),
                                             ("2", "unsure")])
def test_out_of_choices_or_unsure_picks_ask_again(http, value, certainty):
    client = FakeClient(ok(s.IntentType.ANSWER, {"value": value}, certainty))
    install_llm(client)
    voice = Voice(http)
    at(voice, "mood")
    reply = voice.say("배 채우러 가 보자고")
    assert len(client.calls) == 1
    assert reply.template_id.startswith("clarify") or reply.template_id.startswith("error"), reply.template_id
    assert waiting(voice).condition_key == "mood"  # 같은 질문이 그대로 걸려 있다
    assert "mood" not in {c["key"] for c in voice.ledger()["conditions"]}


def test_llm_timeout_asks_again(http):
    client = FakeClient(APITimeoutError())
    install_llm(client)
    voice = Voice(http)
    at(voice, "mood")
    reply = voice.say("배 채우러 가 보자고")
    assert len(client.calls) == 1 and waiting(voice).condition_key == "mood"
    assert "mood" not in {c["key"] for c in voice.ledger()["conditions"]}
    assert reply.text


def test_a_slow_llm_is_cut_and_asks_again(http):
    """응답이 오지 않으면 호출 전체 제한(call_timeout_s, SDK 1.5초 + 여유)에서 끊고 되묻는다."""
    client = FakeClient(ok(s.IntentType.ANSWER, {"value": "2"}), delay=5.0)
    install_llm(client)
    voice = Voice(http)
    at(voice, "mood")
    started = time.monotonic()
    voice.say("배 채우러 가 보자고")
    assert time.monotonic() - started < 4.0  # 5초 응답을 기다리지 않았다
    assert waiting(voice).condition_key == "mood"
    assert "mood" not in {c["key"] for c in voice.ledger()["conditions"]}


def test_with_llm_off_nothing_changes(http):
    voice = Voice(http)  # L.install() 기본: 꺼짐
    at(voice, "mood")
    reply = voice.say("배 채우러 가 보자고")
    assert reply.template_id == "clarify.unknown" and waiting(voice).condition_key == "mood"


# --- (c) 실행 명령은 LLM을 부르지 않고, LLM의 실행 의도는 실행하지 않는다 -------------------------------------


@pytest.mark.parametrize("text", ["출발해", "여행 끝내줘", "여행 끝내자", "이 코스로 확정해", "응", "아니"])
def test_commands_on_a_prep_question_do_not_call_the_llm(http, text):
    """규칙이 받는 실행 명령·짧은 답은 준비 질문이 걸려 있어도 LLM을 부르지 않는다."""
    client = FakeClient(ok(s.IntentType.ANSWER, {"value": "2"}))
    install_llm(client)
    voice = Voice(http)
    at(voice, "mood")
    voice.say(text)
    assert client.calls == []  # 규칙이 받았다(LLM 단계까지 가지 않는다)


@pytest.mark.parametrize("text", ["이제 그냥 다 해 버리자고", "출발하자", "다 끝내자", "이 코스로 출발해"])
@pytest.mark.parametrize("intent", [s.IntentType.APPROVE, s.IntentType.REJECT, s.IntentType.DEPART,
                                    s.IntentType.END_TRIP])
def test_an_execution_intent_from_the_llm_is_not_executed(http, intent, text):
    """규칙이 받지 않는 말("출발하자"는 문맥마다 뜻이 달라 일부러 LLM 몫, 대상 없는 "다 끝내자"는 무엇을 끝내는지 몰라 규칙 표에 없다)은 LLM까지
    가지만, LLM이 승인·거절·출발·종료를 내도 확신도 0.8 상한이 기준 0.9보다 낮아 실행하지 않는다."""
    client = FakeClient(ok(intent, {}))
    install_llm(client)
    voice = Voice(http)
    at(voice, "mood")
    with main.core.store.transaction():
        before = main.core.store.get_trip(voice.trip_id).trip
    voice.say(text)
    assert len(client.calls) == 1
    with main.core.store.transaction():
        after = main.core.store.get_trip(voice.trip_id).trip
    assert (after.status, after.itinerary_version) == (before.status, before.itinerary_version)
    assert after.status == "active"
