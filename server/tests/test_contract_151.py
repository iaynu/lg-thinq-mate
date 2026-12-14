"""계약 1.5.1: 원장 시각의 날짜(due_at)와 순서 검사, 준비 질문 보기 값, 선택 칸(Stop.place), 설명, 엔진 제한 시간,
되돌리기 replan의 current, similar·route 인자 모양.
"""

import asyncio
import inspect
import json
from datetime import datetime

import pytest

import schemas as s
from app import core as core_module, main, pipeline, times
from app.errors import ApiError
from app.main import PREP_QUESTIONS, ask_prep_question
from app.times import due_at, ledger_order_violation
from gate_helpers import fresh_core, plan
from stubs import m4, m5
from test_time_core import KST, at, ledger_values, now, patch, say, time_intent, world  # noqa: F401 (now: 픽스처)


def ledger_due(core, trip):
    return {c.key: c.due_at for c in core.get_ledger(trip.id).conditions}


# --- 1. due_at -------------------------------------------------------------------------------------


@pytest.mark.parametrize("clock_at, value, day, hhmm", [
    ((14, 0), "15:00", 15, "15:00"),     # 오늘
    ((14, 0), "13:00", 16, "13:00"),     # 이미 지났으면 내일
    ((14, 0), "14:00", 16, "14:00"),     # 지금과 같으면 내일(날짜 없는 시각의 뜻과 같다)
    ((14, 0), "00:00", 16, "00:00"),     # 자정 귀가는 다음 날
    ((23, 59), "00:00", 16, "00:00"),
    ((0, 0), "00:30", 15, "00:30"),
])
def test_due_at_is_first_time_after_now(clock_at, value, day, hhmm):
    got = due_at(value, at(*clock_at))
    assert got == datetime(2026, 12, day, int(hhmm[:2]), int(hhmm[3:]), tzinfo=KST)


def test_due_at_ignores_seconds_and_non_hhmm():
    now_ = datetime(2026, 12, 15, 14, 0, 45, 123, tzinfo=KST)
    assert due_at("14:01", now_) == datetime(2026, 12, 15, 14, 1, tzinfo=KST)
    assert due_at("14:00", now_) == datetime(2026, 12, 16, 14, 0, tzinfo=KST)
    for bad in (None, "3:00", "25:00", "오후 3시", 15):
        assert due_at(bad, now_) is None


def test_ledger_fills_due_at_only_for_time_keys(now):
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "00:00"), ("place_type", "공원"))
    due = ledger_due(core, trip)
    assert due["arrive_by"] == datetime(2026, 12, 15, 15, 0, tzinfo=KST)
    assert due["return_by"] == datetime(2026, 12, 16, 0, 0, tzinfo=KST)  # 자정은 다음 날: 도착보다 뒤
    assert due["place_type"] is None


def test_unlimited_time_has_no_due_at(now):
    core, trip = world()
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="u-1", base_version=1, set=[
        s.TripConditionInput(key="return_by", value=None, scope="trip", source="touch", stated_unlimited=True)]))
    assert ledger_due(core, trip) == {"return_by": None}


def test_unchanged_condition_keeps_its_due_at(now):
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    first = ledger_due(core, trip)["arrive_by"]
    now(15, 30)
    patch(core, trip, ("place_type", "공원"))
    assert ledger_due(core, trip)["arrive_by"] == first  # 지나도 다시 정하지 않는다


def margin_patch(core, trip, key, value, margin_min):
    return core.patch_conditions(trip.id, s.ConditionPatch(
        request_id="m-%s-%s" % (key, margin_min), base_version=core.get_ledger(trip.id).version,
        set=[s.TripConditionInput(key=key, value=value, scope="trip", source="touch", margin_min=margin_min)]))


def test_margin_only_change_keeps_due_at(now):
    """18:10에 귀가 18:00의 여유만 바꿔도 날짜는 그대로다(예전에는 "내일 18:00"이 됐다)."""
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("return_by", "18:00"))
    first = ledger_due(core, trip)["return_by"]
    now(18, 10)
    ledger = margin_patch(core, trip, "return_by", "18:00", 20)
    changed = {c.key: c for c in ledger.conditions}["return_by"]
    assert changed.margin_min == 20 and changed.version == 3
    assert changed.due_at == first == datetime(2026, 12, 15, 18, 0, tzinfo=KST)
    # 시각 값을 바꾸면 그때 다시 정한다
    patch(core, trip, ("return_by", "18:00"))
    assert ledger_due(core, trip)["return_by"] == first  # 같은 값으로 다시 써도 그대로
    patch(core, trip, ("return_by", "17:00"))
    assert ledger_due(core, trip)["return_by"] == datetime(2026, 12, 16, 17, 0, tzinfo=KST)


def test_rest_margin_change_after_arrive_passed_is_accepted(now):
    """도착 15:00·귀가 18:00(14:00에 정함), 지금 15:30에 도착 여유만 바꿔도 도착이 내일로 밀려 거절되지 않는다."""
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "18:00"))
    now(15, 30)
    ledger = margin_patch(core, trip, "arrive_by", "15:00", 15)
    assert ledger.version == 3 and {c.key: c.margin_min for c in ledger.conditions}["arrive_by"] == 15
    assert ledger_due(core, trip)["arrive_by"] == datetime(2026, 12, 15, 15, 0, tzinfo=KST)


def test_voice_margin_change_after_arrive_passed_is_accepted(now):
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "18:00"))
    now(15, 30)
    record = say(core, time_intent("arrive_by", "3:00", "pm", margin_min=15))
    assert record.reply.template_id != "cond.time_order" and record.reply.pending_question is None
    ledger = core.get_ledger(trip.id)
    assert ledger.version == 3 and {c.key: c.margin_min for c in ledger.conditions}["arrive_by"] == 15
    assert ledger_due(core, trip)["arrive_by"] == datetime(2026, 12, 15, 15, 0, tzinfo=KST)


def test_due_at_is_in_contract_and_client_cannot_send_it():
    assert "due_at" in s.TripCondition.model_fields and not s.TripCondition.model_fields["due_at"].is_required()
    with pytest.raises(ValueError):
        s.TripConditionInput(key="arrive_by", value="15:00", scope="trip", source="touch",
                             due_at="2026-12-15T15:00:00+09:00")


# --- 2. 지금 서버 문제 재현 방지: 도착이 지난 뒤 귀가 변경 ----------------------------------------------


def test_rest_return_change_after_arrive_passed(now):
    """도착 15:00·귀가 18:00(14:00에 정함)이고 지금 15:30. 예전에는 도착을 "내일 15:00"으로 읽어 거절했다."""
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "18:00"))
    now(15, 30)
    ledger = patch(core, trip, ("return_by", "19:00"))
    assert {c.key: c.value for c in ledger.conditions} == {"arrive_by": "15:00", "return_by": "19:00"}
    assert ledger_due(core, trip)["return_by"] == datetime(2026, 12, 15, 19, 0, tzinfo=KST)


def test_voice_return_change_after_arrive_passed(now):
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "18:00"))
    now(15, 30)
    record = say(core, time_intent("return_by", "7:00", "pm"))
    assert record.reply.template_id == "cond.applied.time"
    assert ledger_values(core, trip)["return_by"] == "19:00"


def test_voice_return_without_meridiem_after_arrive_passed(now):
    """오전·오후 없는 "일곱 시"도 도착(오늘 15:00, 지남) 이후 처음 오는 19:00으로 정한다(예전에는 순서 위반)."""
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"), ("return_by", "18:00"))
    now(15, 30)
    record = say(core, time_intent("return_by", "7:00", "none"))
    assert record.reply.template_id == "cond.applied.time" and record.reply.pending_question is None
    assert ledger_values(core, trip)["return_by"] == "19:00"


def test_midnight_return_after_arrive_is_accepted(now):
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    now(15, 30)
    assert patch(core, trip, ("return_by", "00:00")).version == 3
    assert ledger_due(core, trip)["return_by"] == datetime(2026, 12, 16, 0, 0, tzinfo=KST)
    say(core, time_intent("return_by", "12:00", "am"))  # 말로도 자정
    assert ledger_values(core, trip)["return_by"] == "00:00"


def test_return_before_arrive_is_still_refused(now):
    """날짜로 비교해도 거꾸로 된 순서는 막는다(도착 오늘 15:00, 귀가 오늘 14:30은 지금 14:00에 위반)."""
    now(14, 0)
    core, trip = world()
    patch(core, trip, ("arrive_by", "15:00"))
    with pytest.raises(ApiError) as failed:
        patch(core, trip, ("return_by", "14:30"))
    assert failed.value.code == s.ErrorCode.VALIDATION_ERROR
    record = say(core, time_intent("return_by", "2:30", "pm"))
    assert record.reply.template_id == "cond.time_order"


def test_ledger_order_violation_uses_due_at_and_falls_back_for_old_values():
    now_ = at(15, 30)

    def cond(key, value, due=None):
        return s.TripCondition(key=key, value=value, scope="trip", source="touch", updated_at=now_, version=1,
                               due_at=due)
    arrive = cond("arrive_by", "15:00", at(15, 0))
    assert ledger_order_violation([arrive, cond("return_by", "18:00", at(18, 0))], now_) is False
    assert ledger_order_violation([arrive, cond("return_by", "14:00", at(14, 0))], now_) is True
    # due_at이 없는 옛 값은 지금 이후 처음 오는 시각(예전 규칙): 도착이 내일 15:00이 되어 위반
    assert ledger_order_violation([cond("arrive_by", "15:00"), cond("return_by", "18:00")], now_) is True
    assert ledger_order_violation([arrive], now_) is False
    assert ledger_order_violation([arrive, cond("return_by", None)], now_) is False


def test_resolve_takes_dated_bounds():
    """after·before에 날짜까지 정한 시각을 주면 그 날짜로 비교한다(문자열이면 예전처럼 지금 이후 처음 오는 시각)."""
    now_ = at(15, 30)
    assert times.resolve("7:00", "none", now_, after=at(15, 0)).value == "19:00"
    # 문자열이면 도착 = 내일 15:00: 07:00·19:00 모두 그 전이라 순서 위반(예전 동작, 원장 값에는 due_at을 넘긴다)
    assert times.resolve("7:00", "none", now_, after="15:00").reason == times.ORDER


# --- 3. 준비 질문 보기 값 ------------------------------------------------------------------------------


def test_prep_question_values_are_fixed():
    def values(key):
        return [v for v, _label in PREP_QUESTIONS[key][3]]
    assert values("companions") == ["solo", "friends", "family", "skip"]
    assert values("mood") == ["relaxed", "food", "culture", "skip"]  # UI 기준본 3개. view는 말로만
    for key in ("companions", "mood"):
        result = asyncio.run(ask_prep_question("tr-1", s.AskRequest(request_id="a-" + key, key=key)))
        assert [c.value for c in result.reply.pending_question.choices] == values(key)
    assert "alone" not in json.dumps(PREP_QUESTIONS, ensure_ascii=False)
    assert '"rest"' not in json.dumps(PREP_QUESTIONS["mood"], ensure_ascii=False)


def test_schema_documents_the_values():
    import schemas
    source = inspect.getsource(schemas)
    assert "relaxed(휴식)·food(맛집)·culture(문화: 전시·역사)·view(경치: 산책·공원·해변)" in source
    assert "view는 말로만 받는다" in source
    assert "solo(혼자)·friends(친구·연인)·family(가족)" in source


# --- 4. 계약 칸과 설명 ---------------------------------------------------------------------------------


def test_contract_version_and_descriptions():
    assert s.CONTRACT_VERSION >= "1.5.1-draft"  # 1.5.2부터는 test_contract_152
    detour = s.Candidate.model_fields["detour_min"].description
    assert "늘어나는 주행 시간(분, 올림)" in detour and "머무는 시간은 넣지 않는다" in detour
    assert "다음 지점이 목적지가 아니면 비운다" in detour
    fetched = s.ConditionCheck.model_fields["fetched_at"]
    assert fetched.is_required() and "가장 오래된 시각" in fetched.description and "계산 시각" in fetched.description


def test_stop_place_is_optional():
    base = {"place_id": "p1", "arrive": "2026-12-15T15:00:00+09:00", "depart": "2026-12-15T16:00:00+09:00",
            "dwell": {"min": 30, "max": 60, "source": "estimate"}}
    assert s.Stop.model_validate(base).place is None
    stop = s.Stop.model_validate({**base, "place": {"name": "첨성대", "data_source": "kakao"}})
    assert stop.place.name == "첨성대"
    with pytest.raises(ValueError):
        s.Stop.model_validate({**base, "place": "첨성대"})


def test_generated_contracts_have_new_fields():
    root = core_module.__file__.replace("\\", "/").rsplit("/server/", 1)[0]
    types = open(root + "/contracts/types.ts", encoding="utf-8").read()
    assert "due_at?:" in types and s.CONTRACT_VERSION in types
    openapi = json.load(open(root + "/contracts/openapi.json", encoding="utf-8"))
    schemas_ = openapi["components"]["schemas"]
    assert "due_at" in schemas_["TripCondition"]["properties"] and "place" in schemas_["Stop"]["properties"]


# --- 5. 엔진 제한 시간 --------------------------------------------------------------------------------


def test_engine_timeouts_defaults():
    assert core_module.env_seconds("NOPE_X", 2.0, 0.5, 5.5, {}) == 2.0
    assert pipeline.ENGINE_TIMEOUT_S == 2.0 and core_module.REST_ENGINE_TIMEOUT_S == 3.0
    assert pipeline.TURN_TIMEOUT_S == 6.0 and pipeline.ENGINE_RESERVE_S == 0.5
    assert main.core.engine_timeout_s == core_module.REST_ENGINE_TIMEOUT_S


@pytest.mark.parametrize("raw, expected, warned", [
    ("2.5", 2.5, False), (" 4 ", 4.0, False), ("0.5", 0.5, False), ("10", 10.0, False), ("", 3.0, False),
    ("0.4", 3.0, True), ("10.1", 3.0, True), ("0", 3.0, True), ("-1", 3.0, True), ("nan", 3.0, True),
    ("inf", 3.0, True), ("abc", 3.0, True),
])
def test_rest_env_seconds_range(caplog, raw, expected, warned):
    with caplog.at_level("WARNING", logger="app.core"):
        got = core_module.env_seconds("REST_ENGINE_TIMEOUT_S", 3.0, 0.5, 10.0, {"REST_ENGINE_TIMEOUT_S": raw})
    assert got == expected
    lines = [r.getMessage() for r in caplog.records]
    assert bool(lines) is warned
    if warned:
        assert lines == ["REST_ENGINE_TIMEOUT_S 값이 0.5~10.0초 밖이라 기본값 3.0초를 쓴다"]


@pytest.mark.parametrize("raw, expected", [("5.5", 5.5), ("0.5", 0.5), ("5.6", 2.0), ("0.49", 2.0), ("6", 2.0)])
def test_voice_env_seconds_range(raw, expected):
    assert core_module.env_seconds("ENGINE_TIMEOUT_S", 2.0, 0.5, 5.5, {"ENGINE_TIMEOUT_S": raw}) == expected


def test_engine_timeout_env_is_read_at_import():
    import os
    import sys
    import subprocess
    code = ("from app import pipeline, core; print(pipeline.ENGINE_TIMEOUT_S, core.REST_ENGINE_TIMEOUT_S)")
    env = dict(os.environ, ENGINE_TIMEOUT_S="2.5", REST_ENGINE_TIMEOUT_S="4")
    root = core_module.__file__.replace("\\", "/").rsplit("/app/", 1)[0]
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["2.5", "4.0"]
    env.update(ENGINE_TIMEOUT_S="9", REST_ENGINE_TIMEOUT_S="20")  # 범위 밖: 기본값 + 시작 로그
    code = ("import logging; logging.basicConfig(); " + code)
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["2.0", "3.0"]
    assert "ENGINE_TIMEOUT_S 값이 0.5~5.5초 밖이라 기본값 2.0초를 쓴다" in out.stderr
    assert "REST_ENGINE_TIMEOUT_S 값이 0.5~10.0초 밖이라 기본값 3.0초를 쓴다" in out.stderr


def test_engine_limit_still_capped_by_remaining_turn_time(monkeypatch):
    """턴 전체 6초와 안전장치 min(제한, 남은 시간 − 0.5)는 그대로다."""
    monkeypatch.setattr(pipeline, "remaining_s", lambda: 1.2)
    assert pipeline.engine_limit() == pytest.approx(0.7)
    monkeypatch.setattr(pipeline, "remaining_s", lambda: 10.0)
    assert pipeline.engine_limit() == 2.0


# --- 6. 엔진 인자 모양 --------------------------------------------------------------------------------


def test_revert_event_carries_current_confirmed_itinerary():
    local, trip = fresh_core()
    for n in range(3):
        p = plan(local, trip, "plan-%d" % n)
        local.decide(p.id, "ok-%d" % n, n, "approve", "touch", "fp-%d" % n)
    seen = {}

    def replan(event, itinerary, snapshot):
        seen.update(event=event, itinerary=itinerary.version)
        return {"proposed": itinerary.model_copy(update={"condition_version": snapshot.version}), "reason": "r",
                "diff": {}, "violations": []}

    asyncio.run(local.revert(trip.id, s.RevertRequest(request_id="rv", base_version=3, target_version=1), replan))
    event = seen["event"]
    assert set(event) == {"kind", "target_version", "current"}
    assert (event["kind"], event["target_version"], seen["itinerary"]) == ("revert", 1, 1)
    assert (event["current"].version, event["current"].status) == (3, "confirmed")
    stored = local.store.get_trip(trip.id).itineraries[3]
    assert event["current"] is not stored  # 엔진은 깊은 복사본을 받는다(통합 규칙 13)


def test_stub_signatures_take_snapshot():
    assert list(inspect.signature(m4.similar).parameters) == ["place", "keep_attrs", "snapshot"]
    assert list(inspect.signature(m5.route).parameters) == ["itinerary", "snapshot"]
