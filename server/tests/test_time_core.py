"""LLM PR 3b: core의 오전·오후 결정(시각 조건 return_by·arrive_by). 시계를 고정해 본다.

- 변환 표(app/times.py)의 모든 줄과 경계(11:59/12:00/12:01, 자정 전후, 정오)
- 애매하면 묻기: 12시+none, 한밤·새벽, 30분 이내, 날짜를 넘김 → condition_value 질문(보기 2개)
- 원장에는 두 자리 24시간 "HH:MM"만(음성·버튼 공통 core 검사), meridiem은 저장하지 않는다
- 되읽기는 core가 만든 값으로("도착은 오후 3시까지로 할게요."), 시각 질문에 답하면 질문을 지운다
- 날짜 없는 시각은 지금 이후 처음 오는 시각(주인 결정 2026-12-14). 귀가가 도착 이후에 오지 않으면 음성은 되묻기,
  버튼은 VALIDATION_ERROR. 귀가는 도착 이후 처음 오는 시각으로 정한다(자정을 넘겨도 받는다)
- PR #41 검토 반영(6절): 계산 실패 뒤 답한 시각 질문 지우기, 제한 없음, 전각 숫자, 애매한 시각만 묻기, 문장, 지난 시각
"""

import asyncio
import itertools
import json
from datetime import datetime, timedelta, timezone

import pytest

import nlu
import schemas as s
from app import clock, pipeline, times
from app.core import Core
from app.errors import ApiError
from app.events import EventBus
from app.main import fixed_recommend
from app.metrics import MetricStore
from app.pipeline import Pipeline
from app.store import MemoryStore
from app.times import Resolved, label, resolve, resolve_items
from gate_helpers import plan

I = s.IntentType
KST = timezone(timedelta(hours=9))
_ids = itertools.count(1)


def at(hour, minute=0):
    return datetime(2026, 12, 15, hour, minute, tzinfo=KST)


@pytest.fixture
def now(monkeypatch):
    """서버 시계를 고정한다. now(14, 0)처럼 부른다."""
    def set_now(hour, minute=0):
        monkeypatch.setattr(clock, "now", lambda: at(hour, minute))
    set_now(14, 0)
    return set_now


# --- 1. 변환 표 -------------------------------------------------------------------------------


@pytest.mark.parametrize("value,meridiem,expected", [
    ("3:00", "am", "03:00"), ("11:59", "am", "11:59"), ("12:00", "am", "00:00"), ("12:30", "am", "00:30"),
    ("0:00", "am", "00:00"), ("0:45", "am", "00:45"),
    ("3:00", "pm", "15:00"), ("11:59", "pm", "23:59"), ("12:00", "pm", "12:00"), ("12:01", "pm", "12:01"),
    ("13:00", "pm", "13:00"), ("23:59", "pm", "23:59"),
    ("15:00", "none", "15:00"), ("0:30", "none", "00:30"), ("23:00", "none", "23:00"),
])
def test_table_explicit_and_24h(value, meridiem, expected):
    for hour in (0, 9, 14, 23):  # 오전·오후를 말한 시각과 24시간 표기는 시계와 상관없다
        assert resolve(value, meridiem, at(hour)).value == expected


@pytest.mark.parametrize("clock_at,value,expected", [
    ((14, 0), "3:00", "15:00"),    # 지금 이후 가장 가까운 시각
    ((9, 0), "11:00", "11:00"),
    ((10, 0), "11:59", "11:59"),
    ((8, 0), "7:00", "19:00"),     # 오전 7시는 지났다
    ((13, 0), "6:30", "18:30"),
    ((14, 29), "3:00", "15:00"),   # 31분 뒤: 묻지 않는다
    ((5, 0), "9:00", "09:00"),
])
def test_table_none_nearest_after_now(clock_at, value, expected):
    assert resolve(value, "none", at(*clock_at)).value == expected


@pytest.mark.parametrize("value,meridiem", [
    ("13:00", "am"), ("0:00", "pm"), ("24:00", "none"), ("3:60", "pm"), ("3시", "pm"), (None, "pm"),
    ("3:00", "xx"), ("03:00 ", "pm"), ("100:00", "pm"), (300, "pm"),
])
def test_invalid_inputs_are_not_resolved(value, meridiem):
    result = resolve(value, meridiem, at(14))
    assert result.value is None and result.reason == "invalid" and not result.choices


def test_missing_meridiem_is_not_resolved():
    result = resolve("3:00", None, at(14))
    assert (result.value, result.reason, result.choices) == (None, "missing_meridiem", ())


# --- 2. 애매하면 묻는다 ----------------------------------------------------------------------------


@pytest.mark.parametrize("clock_at", [(0, 5), (11, 0), (11, 59), (12, 0), (23, 59)])
@pytest.mark.parametrize("value", ["12:00", "12:01"])
def test_twelve_without_meridiem_is_always_asked(clock_at, value):
    result = resolve(value, "none", at(*clock_at))
    assert result.value is None and result.reason == "noon_or_midnight"
    assert [c.value for c in result.choices] == ["12:" + value[3:], "00:" + value[3:]]


@pytest.mark.parametrize("clock_at,value,reason,choices", [
    ((16, 0), "3:00", "night", ["03:00", "15:00"]),       # 오후 3시는 지났고 가장 가까운 것은 새벽 3시
    ((23, 0), "3:00", "night", ["03:00", "15:00"]),       # 밤 11시에 "세 시까지"
    ((23, 30), "7:00", "next_day", ["07:00", "19:00"]),   # 다음 날 아침
    ((20, 0), "6:30", "next_day", ["06:30", "18:30"]),
    ((14, 40), "3:00", "too_close", ["15:00", "03:00"]),  # 20분 뒤
    ((14, 30), "3:00", "too_close", ["15:00", "03:00"]),  # 정확히 30분 뒤도 묻는다
    ((15, 0), "3:00", "night", ["03:00", "15:00"]),       # 지금과 같은 시각은 하루 뒤로 친다
])
def test_ambiguous_cases_ask(clock_at, value, reason, choices):
    result = resolve(value, "none", at(*clock_at))
    assert result.value is None and result.reason == reason
    assert [c.value for c in result.choices] == choices


def test_labels_come_from_resolved_value():
    assert [label(v) for v in ("15:00", "15:30", "03:05", "00:00", "00:30", "12:00", "12:15", "23:59")] == [
        "오후 3시", "오후 3시 30분", "오전 3시 5분", "자정", "밤 12시 30분", "정오",
        "낮 12시 15분", "오후 11시 59분"]


def test_resolve_items_drops_meridiem_everywhere():
    items = [{"key": "arrive_by", "value": "3:00", "meridiem": "pm"},
             {"key": "place_type", "value": "카페", "meridiem": "pm"},
             {"key": "return_by", "remove": True, "meridiem": "pm"},
             {"key": "return_by", "unlimited": True}]
    out, said, issues = resolve_items(items, at(14))
    assert issues == [] and said == [("arrive_by", "15:00")]
    assert out[0] == {"key": "arrive_by", "value": "15:00"} and out[1] == {"key": "place_type", "value": "카페"}
    assert out[3] == {"key": "return_by", "unlimited": True, "value": None}  # 제한 없음은 값을 버린다
    assert all("meridiem" not in item for item in out)


# --- 3. 음성 경로(파이프라인) -------------------------------------------------------------------------


class M2:
    def __init__(self, intent=None):
        self.intent = intent

    async def understand(self, text, ctx):
        return self.intent if self.intent is not None else await nlu.understand(text, ctx)

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def world(proposals=0, candidates=False):
    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(s.TripCreate(request_id="t-%d" % next(_ids), session_id="s"))
    if candidates or proposals:
        asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % next(_ids), base_version=1),
                                   fixed_recommend))
    for i in range(proposals):
        plan(core, trip, "plan-%d" % next(_ids))
    return core, trip


def say(core, intent=None, text="말", choice=None, question_id=None):
    turn_id = "v-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id,
                                  input_mode="touch" if choice else "voice", text=None if choice else text,
                                  barge_in=False, choice=choice, observed=s.Observed(question_id=question_id)))
    asyncio.run(Pipeline(core, m2=lambda: M2(intent)).run(turn_id))
    return core.turn_record(turn_id)


def time_intent(key, value, meridiem="pm", confidence=1.0, **extra):
    item = {"key": key, "value": value, **extra}
    if meridiem is not None:
        item["meridiem"] = meridiem
    return s.Intent(type=I.SET_CONDITION, slots={"conditions": [item]}, confidence=confidence, source="rule")


def ledger_values(core, trip):
    return {c.key: c.value for c in core.get_ledger(trip.id).conditions}


def session_question(core):
    asked = core.store.get_session("s").question
    return asked.question if asked else None


def test_spoken_pm_time_is_stored_as_24h_and_read_back(now):
    core, trip = world()
    record = say(core, time_intent("arrive_by", "3:00", "pm"))
    assert ledger_values(core, trip) == {"arrive_by": "15:00"}
    assert record.reply.template_id == "cond.applied.time"
    assert record.reply.text == "도착은 오후 3시까지로 할게요."
    ledger = core.get_ledger(trip.id).model_dump(mode="json")
    assert "meridiem" not in json.dumps(ledger)


def test_spoken_time_without_meridiem_uses_the_clock(now):
    now(14, 0)
    core, trip = world()
    record = say(core, time_intent("return_by", "6:00", "none"))
    assert ledger_values(core, trip) == {"return_by": "18:00"}
    assert record.reply.text == "돌아오는 시각은 오후 6시까지로 할게요."


def test_midnight_reading_is_read_back(now):
    core, trip = world()
    record = say(core, time_intent("return_by", "12:00", "am"))
    assert ledger_values(core, trip) == {"return_by": "00:00"}
    assert record.reply.text == "돌아오는 시각은 자정까지로 할게요."


def test_ambiguous_time_asks_with_choices_and_changes_nothing(now):
    now(16, 0)
    core, trip = world()
    record = say(core, time_intent("arrive_by", "3:00", "none"))
    question = record.reply.pending_question
    assert record.reply.template_id == "ask.time_choice" and record.reply.text == "오전 3시요, 오후 3시요?"
    assert question.kind == "condition_value" and question.condition_key == "arrive_by"
    assert question.question_id == "condition_value:%s:arrive_by" % trip.id and question.target_id == trip.id
    assert [(c.value, c.label) for c in question.choices] == [("03:00", "오전 3시"), ("15:00", "오후 3시")]
    assert ledger_values(core, trip) == {} and core.get_ledger(trip.id).version == 1


def test_choice_button_answers_time_question_and_clears_it(now):
    now(16, 0)
    core, trip = world()
    question = say(core, time_intent("arrive_by", "3:00", "none")).reply.pending_question
    record = say(core, choice="15:00", question_id=question.question_id)
    assert ledger_values(core, trip) == {"arrive_by": "15:00"}
    # 16시에 고른 오후 3시: 저장하고 지난 시각임을 덧붙인다(항목 7)
    assert record.reply.text == "도착은 오후 3시까지로 할게요. 이미 지난 시각이라 다음에 오는 그 시각으로 볼게요."
    assert record.reply.pending_question is None
    assert session_question(core) is None


def test_spoken_answer_with_meridiem_answers_time_question(now):
    """시각 질문이 걸렸을 때 "오후 세 시"(규칙: set_condition + pm)도 같은 길로 정해지고 질문이 지워진다."""
    now(16, 0)
    core, trip = world()
    say(core, time_intent("arrive_by", "3:00", "none"))
    record = say(core, text="오후 세 시")  # 진짜 규칙 계층
    assert ledger_values(core, trip) == {"arrive_by": "15:00"}
    assert record.reply.text == "도착은 오후 3시까지로 할게요. 이미 지난 시각이라 다음에 오는 그 시각으로 볼게요."
    assert session_question(core) is None


def test_spoken_ambiguous_answer_asks_again(now):
    now(16, 0)
    core, trip = world()
    first = say(core, time_intent("arrive_by", "3:00", "none"))
    again = say(core, text="세 시")
    assert again.reply.template_id == "ask.time_choice" and again.question_outcome == "reask"
    assert again.reply.pending_question == first.reply.pending_question and ledger_values(core, trip) == {}


def test_stale_time_choice_is_refused(now):
    now(16, 0)
    core, trip = world()
    question = say(core, time_intent("arrive_by", "3:00", "none")).reply.pending_question
    record = say(core, choice="15:00", question_id="condition_value:%s:return_by" % trip.id)
    assert record.reply.template_id == "clarify.question_gone" and ledger_values(core, trip) == {}
    assert session_question(core) == question


def test_choice_not_in_question_is_not_accepted(now):
    now(16, 0)
    core, trip = world()
    question = say(core, time_intent("arrive_by", "3:00", "none")).reply.pending_question
    record = say(core, choice="09:00", question_id=question.question_id)
    assert record.reply.template_id == "clarify.unsupported_answer" and ledger_values(core, trip) == {}


def test_ambiguous_time_with_open_proposal_says_without_question(now):
    now(16, 0)
    core, trip = world(proposals=1)
    record = say(core, time_intent("arrive_by", "3:00", "none"))
    assert record.reply.template_id == "clarify.time_choice" and record.reply.pending_question is None
    assert core.get_ledger(trip.id).version == 1


def test_low_confidence_ambiguous_time_is_clarified_not_asked(now):
    now(16, 0)
    core, trip = world()
    record = say(core, time_intent("arrive_by", "3:00", "none", confidence=0.6))
    assert record.reply.template_id == "clarify.unknown" and ledger_values(core, trip) == {}


@pytest.mark.parametrize("value,meridiem", [("3:00", None), ("3시", "pm"), ("25:00", "none"), ("13:00", "am")])
def test_bad_time_slot_is_clarified(now, value, meridiem):
    core, trip = world()
    record = say(core, time_intent("arrive_by", value, meridiem))
    assert record.reply.template_id == "clarify.unknown" and ledger_values(core, trip) == {}


def test_non_time_key_meridiem_is_ignored(now):
    core, trip = world()
    say(core, time_intent("place_type", "카페", "pm"))
    assert ledger_values(core, trip) == {"place_type": "카페"}
    assert "meridiem" not in json.dumps(core.get_ledger(trip.id).model_dump(mode="json"))


@pytest.mark.parametrize("value", ["2:00", "3:00"])
def test_return_not_after_arrive_is_asked_again(now, value):
    now(10, 0)  # 도착 15:00·귀가 14:00 모두 오늘 처음 온다
    core, trip = world()
    say(core, time_intent("arrive_by", "3:00", "pm"))
    record = say(core, time_intent("return_by", value, "pm"))
    assert record.reply.template_id == "cond.time_order"
    assert record.reply.text == "도착 시각보다 이른 귀가 시각이에요. 다시 말씀해 주세요."
    assert ledger_values(core, trip) == {"arrive_by": "15:00"}


def test_return_after_midnight_with_arrive_is_accepted(now):
    """주인 결정(2026-12-14): 날짜 없는 시각은 지금 이후 처음 오는 시각. 도착 22:00 뒤 귀가 01:00은 자정을 넘긴 정상 순서."""
    now(20, 0)
    core, trip = world()
    say(core, time_intent("arrive_by", "10:00", "pm"))
    record = say(core, time_intent("return_by", "1:00", "am"))
    assert ledger_values(core, trip) == {"arrive_by": "22:00", "return_by": "01:00"}
    assert record.reply.text == "돌아오는 시각은 오전 1시까지로 할게요."


def test_return_after_arrive_is_stored_and_both_read_back(now):
    core, trip = world()
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "arrive_by", "value": "3:00", "meridiem": "pm"},
        {"key": "return_by", "value": "7:00", "meridiem": "pm"}]})
    record = say(core, intent)
    assert ledger_values(core, trip) == {"arrive_by": "15:00", "return_by": "19:00"}
    assert record.reply.text == "도착은 오후 3시까지, 돌아오는 시각은 오후 7시까지로 할게요."


def test_readback_is_added_to_recommend_reply(now):
    core, trip = world(candidates=True)
    record = say(core, time_intent("arrive_by", "3:00", "pm"))
    assert record.reply.template_id == "rec.many.noq.time"
    assert record.reply.text.startswith("도착은 오후 3시까지로 할게요. 가장 잘 맞는 곳은")


def test_same_time_again_is_already_set(now):
    core, trip = world()
    say(core, time_intent("arrive_by", "3:00", "pm"))
    record = say(core, time_intent("arrive_by", "15:00", "pm"))
    assert record.reply.template_id == "ack.already_set" and core.get_ledger(trip.id).version == 2


# --- 4. core 검사(버튼 REST와 음성 반영의 마지막 검사) --------------------------------------------------


def patch(core, trip, *conditions, base=None):
    return core.patch_conditions(trip.id, s.ConditionPatch(
        request_id="p-%d" % next(_ids), base_version=base or core.get_ledger(trip.id).version,
        set=[s.TripConditionInput(key=k, value=v, scope="trip", source="touch") for k, v in conditions]))


@pytest.mark.parametrize("value", ["3:00", "15:0", "25:00", "오후 3시", "1500", None, 15])
def test_rest_rejects_non_hhmm_time(value):
    core, trip = world()
    with pytest.raises(ApiError) as failed:
        patch(core, trip, ("return_by", value))
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR and core.get_ledger(trip.id).version == 1


def test_rest_accepts_hhmm_time():
    core, trip = world()
    assert {c.key: c.value for c in patch(core, trip, ("arrive_by", "15:00")).conditions} == {"arrive_by": "15:00"}


def test_rest_accepts_unlimited_time_without_value():
    core, trip = world()
    ledger = core.patch_conditions(trip.id, s.ConditionPatch(request_id="p-%d" % next(_ids), base_version=1, set=[
        s.TripConditionInput(key="return_by", value=None, scope="trip", source="touch", stated_unlimited=True)]))
    assert ledger.version == 2


@pytest.mark.parametrize("value", ["14:00", "15:00"])
def test_rest_rejects_return_not_after_arrive(now, value):
    now(10, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    with pytest.raises(ApiError) as failed:
        patch(core, trip, ("return_by", value))
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR and core.get_ledger(trip.id).version == 2


def test_rest_time_on_non_time_key_is_not_checked():
    core, trip = world()
    patch(core, trip, ("hours", "3:00"))  # hours·그 밖의 키는 이번 범위 밖(변환·검사 안 함)
    assert ledger_values(core, trip) == {"hours": "3:00"}


def test_voice_commit_also_rejects_non_hhmm():
    """파이프라인을 거치지 않고 반영 연산에 "3:00"을 넣어도 core가 거절한다(음성 반영의 마지막 검사)."""
    core, trip = world()
    turn_id = "v-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    ctx = core.turn_context(turn_id)
    projection = ctx.basis.project(
        [s.TripConditionInput(key="arrive_by", value="3:00", scope="trip", source="utterance")], [], now=ctx.now)
    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, ctx.basis, s.TurnReply(template_id="cond.applied", text="."),
                         lambda ops: ops.patch_conditions(projection), seen=ctx.seen_question)
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR and core.get_ledger(trip.id).version == 1


# --- 5. 변환은 한 곳 ----------------------------------------------------------------------------


def test_time_conversion_happens_only_in_app_times(now, monkeypatch):
    """음성 경로의 시각 값은 app.times.resolve 하나에서만 정해진다(그 함수를 바꾸면 원장 값이 따라 바뀐다)."""
    core, trip = world()
    monkeypatch.setattr(times, "resolve", lambda value, meridiem, now, **bound: Resolved("07:07"))
    say(core, time_intent("arrive_by", "3:00", "pm"))
    assert ledger_values(core, trip) == {"arrive_by": "07:07"}
    assert pipeline.convert_value("arrive_by", "3:00") == "3:00"  # 다른 변환 자리는 값을 바꾸지 않는다


# --- 6. PR #41 검토 반영 ---------------------------------------------------------------------------


def failing_engine(monkeypatch):
    def down(_ledger):
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "down")
    monkeypatch.setattr(pipeline, "m4_recommend", down)


def asked_time(core, key="arrive_by", value="3:00"):
    return say(core, time_intent(key, value, "none")).reply.pending_question


def test_engine_failure_after_time_button_does_not_keep_the_answered_question(now, monkeypatch):
    """[오후 3시]를 누른 턴의 계산이 실패해도 그 질문은 남지 않는다: 이어서 [오전 3시]를 눌러도 값이 또 바뀌지 않는다."""
    now(16, 0)
    core, trip = world(candidates=True)
    question = asked_time(core)
    failing_engine(monkeypatch)
    record = say(core, choice="15:00", question_id=question.question_id)
    assert record.reply.template_id == "cond.engine_failed.provider_unavailable.time.past"
    assert record.reply.pending_question is None and session_question(core) is None
    assert "조건은 반영했어요" not in record.reply.text and record.reply.text.startswith("도착은 오후 3시까지로 할게요.")
    again = say(core, choice="03:00", question_id=question.question_id)
    assert again.reply.template_id == "clarify.question_gone" and ledger_values(core, trip) == {"arrive_by": "15:00"}


def test_engine_failure_after_spoken_time_answer_does_not_keep_the_question(now, monkeypatch):
    now(16, 0)
    core, trip = world(candidates=True)
    question = asked_time(core)
    failing_engine(monkeypatch)
    record = say(core, text="오후 세 시")  # 규칙 계층: set_condition + pm
    assert record.reply.pending_question is None and session_question(core) is None
    again = say(core, choice="03:00", question_id=question.question_id)
    assert again.reply.template_id == "clarify.question_gone" and ledger_values(core, trip) == {"arrive_by": "15:00"}


def test_engine_failure_without_time_answer_still_keeps_question(now, monkeypatch):
    """다른 키를 바꾼 턴의 계산 실패는 걸린 시각 질문을 그대로 둔다(되묻기·사과와 같다)."""
    now(16, 0)
    core, trip = world(candidates=True)
    question = asked_time(core)
    failing_engine(monkeypatch)
    record = say(core, time_intent("parking", True, None))
    assert record.reply.pending_question == question and session_question(core) == question


def test_unlimited_time_drops_value(now):
    core, trip = world()
    record = say(core, time_intent("return_by", "", None, unlimited=True))
    assert record.reply.template_id == "cond.applied" and record.turn.state != "failed"
    stored = core.get_ledger(trip.id).conditions[0]
    assert (stored.key, stored.value, stored.stated_unlimited) == ("return_by", None, True)


def test_return_resolves_to_first_time_after_arrive(now):
    """도착 15:00(지금 10:00)에 "돌아오는 건 열한 시" → 11:00이 아니라 도착 이후 처음 오는 23:00."""
    now(10, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    record = say(core, time_intent("return_by", "11:00", "none"))
    assert ledger_values(core, trip) == {"arrive_by": "15:00", "return_by": "23:00"}
    assert record.reply.text == "돌아오는 시각은 오후 11시까지로 할게요."


def test_return_after_late_arrive_crosses_midnight_without_question(now):
    """도착 22:00(지금 16:00)에 "한 시까지 돌아올게" → 도착 이후 처음 오는 01:00(묻지 않는다)."""
    now(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "22:00"))
    record = say(core, time_intent("return_by", "1:00", "none"))
    assert ledger_values(core, trip)["return_by"] == "01:00" and record.reply.pending_question is None


def test_twelve_after_arrive_is_resolved_without_question(now):
    now(9, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "10:00"))
    say(core, time_intent("return_by", "12:00", "none"))
    assert ledger_values(core, trip)["return_by"] == "12:00"


def test_return_with_no_time_after_arrive_is_refused_without_question(now):
    """도착 15:30(지금 16:00 → 내일 15:30)이면 "세 시"의 두 뜻(03:00·15:00) 모두 도착보다 먼저 온다: 묻지 않고 거절."""
    now(16, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:30"))
    record = say(core, time_intent("return_by", "3:00", "none"))
    assert record.reply.template_id == "cond.time_order" and record.reply.pending_question is None
    assert record.reply.text == "도착 시각보다 이른 귀가 시각이에요. 다시 말씀해 주세요."
    assert ledger_values(core, trip) == {"arrive_by": "15:30"}


def test_arrive_change_breaking_order_says_late_arrive(now):
    """귀가 14:00이 있는데 도착을 15:00으로 바꾸면 "귀가 시각보다 늦은 도착 시각이에요"."""
    now(10, 0)
    core, trip = world()
    patch(core, trip, ("return_by", "14:00"))
    record = say(core, time_intent("arrive_by", "3:00", "pm"))
    assert record.reply.template_id == "cond.time_order.arrive"
    assert record.reply.text == "귀가 시각보다 늦은 도착 시각이에요. 다시 말씀해 주세요."
    assert ledger_values(core, trip) == {"return_by": "14:00"}


def test_arrive_choices_keep_only_times_before_return(now):
    """귀가 05:00(지금 16:00 → 내일 05:00)이면 "세 시 도착"의 보기 중 03:00만 순서를 지킨다: 묻지 않고 그 값."""
    now(16, 0)
    core, trip = world()
    patch(core, trip, ("return_by", "05:00"))
    record = say(core, time_intent("arrive_by", "3:00", "none"))
    assert ledger_values(core, trip)["arrive_by"] == "03:00" and record.reply.pending_question is None


def test_arrive_with_no_choice_before_return_is_refused(now):
    now(16, 0)
    core, trip = world()
    patch(core, trip, ("return_by", "19:00"))
    record = say(core, time_intent("arrive_by", "3:00", "none"))
    assert record.reply.template_id == "cond.time_order.arrive" and record.reply.pending_question is None


@pytest.mark.parametrize("clock_at,arrive,ret,ok", [
    ((16, 0), "22:00", "01:00", True),    # 자정을 넘긴 정상 순서
    ((10, 0), "15:00", "11:00", False),   # 귀가 11:00이 오늘 먼저 온다
    ((14, 30), "15:00", "14:00", True),   # 도착 오늘 15:00, 귀가 내일 14:00(23시간 여행: 받는다. 보고에 질문)
    ((10, 0), "15:00", "15:00", False),
])
def test_rest_order_uses_first_time_after_now(now, clock_at, arrive, ret, ok):
    now(*clock_at)
    core, trip = world()
    patch(core, trip, ("arrive_by", arrive))
    if ok:
        assert patch(core, trip, ("return_by", ret)).version == 3
    else:
        with pytest.raises(ApiError) as failed:
            patch(core, trip, ("return_by", ret))
        assert failed.value.code == s.ErrorCode.VALIDATION_ERROR


def test_order_flipped_by_time_does_not_block_other_changes(now):
    """시간이 흘러 기존 도착·귀가의 순서가 뒤집혀도(지금 17:00: 도착 15:00은 내일) 시각이 아닌 조건 변경은 막지 않는다."""
    now(10, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "19:00"))
    now(17, 0)
    assert patch(core, trip, ("parking", True)).version == 3
    record = say(core, time_intent("parking", False, None))
    assert ledger_values(core, trip)["parking"] is False and record.reply.template_id == "cond.applied"


@pytest.mark.parametrize("value", ["1５:0０", "１5:00", "15:0５"])
def test_full_width_digits_are_refused(value):
    assert not times.is_hhmm(value)
    assert resolve(value, "pm", at(10)).reason == "invalid"
    core, trip = world()
    with pytest.raises(ApiError) as failed:
        patch(core, trip, ("arrive_by", value))
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR


def test_full_width_digits_in_ledger_are_not_compared():
    assert times.time_order_violation({"arrive_by": "1５:00", "return_by": "14:00"}, at(10)) is False


def test_other_conditions_apply_while_ambiguous_time_is_asked(now):
    """16시에 "주차 되는 곳 + 세 시까지": 주차는 반영하고 시각만 묻는다."""
    now(16, 0)
    core, trip = world()
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "parking", "value": True}, {"key": "arrive_by", "value": "3:00", "meridiem": "none"}]})
    record = say(core, intent)
    assert ledger_values(core, trip) == {"parking": True} and core.get_ledger(trip.id).version == 2
    assert record.reply.template_id == "ask.time_choice.applied"
    assert record.reply.text == "조건을 반영했어요. 오전 3시요, 오후 3시요?"
    assert record.reply.pending_question.condition_key == "arrive_by"
    answer = say(core, choice="15:00", question_id=record.reply.pending_question.question_id)
    assert ledger_values(core, trip) == {"parking": True, "arrive_by": "15:00"} and answer.reply.pending_question is None


def test_explicit_return_is_kept_while_arrive_is_asked(now):
    """23시에 "세 시 도착, 오후 일곱 시 귀가": 귀가 19:00은 저장하고 도착만 묻는다(보기 둘 다 귀가 이전)."""
    now(23, 0)
    core, trip = world()
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "arrive_by", "value": "3:00", "meridiem": "none"}, {"key": "return_by", "value": "7:00", "meridiem": "pm"}]})
    record = say(core, intent)
    assert ledger_values(core, trip) == {"return_by": "19:00"}
    assert record.reply.template_id == "ask.time_choice.applied.time.past"
    assert record.reply.text == "돌아오는 시각은 오후 7시까지로 할게요. 이미 지난 시각이라 다음에 오는 그 시각으로 볼게요. 오전 3시요, 오후 3시요?"


def test_return_without_meridiem_waits_for_asked_arrive(now):
    """도착이 애매해 묻는 중이면 오전·오후 없는 귀가 시각은 도착에 따라 달라진다: 아무것도 바꾸지 않고 둘 다 다시 말해 달라고 한다."""
    now(16, 0)
    core, trip = world()
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "parking", "value": True}, {"key": "arrive_by", "value": "3:00", "meridiem": "none"},
        {"key": "return_by", "value": "7:00", "meridiem": "none"}]})
    record = say(core, intent)
    assert record.reply.template_id == "clarify.time_choice" and record.reply.pending_question is None
    assert ledger_values(core, trip) == {}


def test_partial_apply_with_open_proposal_says_without_question(now):
    now(16, 0)
    core, trip = world(proposals=1)
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "parking", "value": True}, {"key": "return_by", "value": "12:00", "meridiem": "none"}]})
    record = say(core, intent)
    assert record.reply.template_id == "clarify.time_choice.noon.applied.closed"
    assert record.reply.text == "조건이 바뀌어 그 안은 닫았어요. 조건을 반영했어요. 낮인지 밤인지 붙여서 다시 말씀해 주세요."
    assert record.reply.pending_question is None and ledger_values(core, trip)["parking"] is True


def test_minutes_take_i_yo(now):
    now(15, 10)
    core, trip = world()
    record = say(core, time_intent("arrive_by", "3:30", "none"))
    assert record.reply.text == "오후 3시 30분이요, 오전 3시 30분이요?"


def test_twelve_on_the_hour_labels(now):
    core, trip = world()
    record = say(core, time_intent("return_by", "12:00", "none"))
    assert record.reply.text == "정오요, 자정이요?"
    assert [c.label for c in record.reply.pending_question.choices] == ["정오", "자정"]
    answer = say(core, choice="00:00", question_id=record.reply.pending_question.question_id)
    assert answer.reply.text == "돌아오는 시각은 자정까지로 할게요."


def test_twelve_with_open_proposal_says_day_or_night(now):
    core, trip = world(proposals=1)
    record = say(core, time_intent("return_by", "12:00", "none"))
    assert record.reply.template_id == "clarify.time_choice.noon"
    assert record.reply.text == "낮인지 밤인지 붙여서 다시 말씀해 주세요."


def test_time_and_other_condition_keep_applied_sentence(now):
    core, trip = world()
    intent = s.Intent(type=I.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": "parking", "value": True}, {"key": "arrive_by", "value": "3:00", "meridiem": "pm"}]})
    record = say(core, intent)
    assert record.reply.template_id == "cond.applied.time_all"
    assert record.reply.text == "도착은 오후 3시까지로 할게요. 조건을 반영했어요."


def test_engine_failed_time_only_drops_applied_phrase_but_keeps_readback(now, monkeypatch):
    core, trip = world(candidates=True)
    failing_engine(monkeypatch)
    record = say(core, time_intent("arrive_by", "3:00", "pm"))
    assert record.reply.text == ("도착은 오후 3시까지로 할게요. 바깥 정보를 지금 가져올 수 없어요. "
                                 "추천은 잠시 뒤 다시 요청해 주세요.")


@pytest.mark.parametrize("clock_at,value,meridiem,past", [
    ((16, 0), "3:00", "pm", True),     # 오늘 이미 지남: 저장하고 덧붙인다
    ((15, 0), "3:00", "pm", True),     # 지금과 같은 시각
    ((16, 0), "5:00", "am", False),    # 06:00 전(새벽)은 덧붙이지 않는다
    ((16, 0), "6:00", "am", True),
    ((10, 0), "3:00", "pm", False),
])
def test_past_time_is_saved_with_notice(now, clock_at, value, meridiem, past):
    now(*clock_at)
    core, trip = world()
    record = say(core, time_intent("arrive_by", value, meridiem))
    assert core.get_ledger(trip.id).version == 2 and record.reply.pending_question is None
    assert ("이미 지난 시각이라 다음에 오는 그 시각으로 볼게요." in record.reply.text) is past
    assert record.reply.template_id.endswith(".past") is past


@pytest.mark.parametrize("text", ["내일 세 시", "내일 오후 세 시", "모레 오후 세 시", "오늘 오후 세 시"])
def test_dated_time_is_not_handled_by_rules(text):
    """날짜가 붙은 시각은 이번 범위 밖: 규칙이 처리하지 않는다(LLM·되묻기로 간다)."""
    from nlu.understand import understand_rules
    question = s.PendingQuestion(question_id="condition_value:t:return_by", kind="condition_value",
                                 condition_key="return_by", choices=[s.QuestionChoice(value="03:00", label="오전 3시"),
                                                                     s.QuestionChoice(value="15:00", label="오후 3시")])
    assert understand_rules(text, s.UnderstandContext(session_id="g", trip_id="gt", mode="travel",
                                                      pending_question=question)) is None
