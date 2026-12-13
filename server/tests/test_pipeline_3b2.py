"""대화 파이프라인 단위 3-B2: 연결 전 정리(범위 A)와 조건 변경 → 추천 연결·응답(범위 B)."""

import asyncio
import itertools
from datetime import timedelta

import pytest

import nlu
import schemas as s
import stubs
from app import clock, pipeline
from app.errors import ApiError
from app.main import fixed_plan, fixed_recommend
from app.pipeline import (
    ALREADY_SET, CLARIFY_UNKNOWN, COND_APPLIED, COND_ENGINE_FAILED, COND_KEPT_ITINERARY, REC_ENGINE_FAILED,
    REC_MANY, REC_NONE, REC_ONE, REREAD_LIST, Pipeline, Plan, condition_patch, effective_change,
)
from gate_helpers import NOW, condition, fresh_core, plan

I = s.IntentType
_ids = itertools.count(1)


# --- 도구 ----------------------------------------------------------------------


class FixedM2:
    """정한 의도를 돌려주고 문장은 진짜 M2(nlu) 템플릿으로 만든다. render 때 hook을 부른다."""

    def __init__(self, intent, hook=None):
        self.intent, self.hook = intent, hook

    async def understand(self, text, ctx):
        return self.intent

    async def render(self, template_id, values):
        if self.hook:
            self.hook(template_id)
        return nlu.render(template_id, values)


def item(key, value=True, **extra):
    return {"key": key, "value": value, **extra}


def change(*items, type_=I.SET_CONDITION, confidence=1.0):
    return s.Intent(type=type_, slots={"conditions": list(items)}, confidence=confidence, source="llm")


def new_turn(core, observed=None):
    turn_id = "t-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text="말", barge_in=False, observed=observed or s.Observed()))
    return turn_id


def say(core, intent, hook=None, observed=None, turn_id=None):
    """턴 하나를 진짜 route로 끝까지 돌리고 (턴 ID, 반영된 응답)을 돌려준다."""
    turn_id = turn_id or new_turn(core, observed)
    asyncio.run(Pipeline(core, m2=lambda: FixedM2(intent, hook)).run(turn_id))
    record = core.turn_record(turn_id)
    return turn_id, record.reply


def trip_state(core, trip):
    record = core.store.get_trip(trip.id)
    return record.ledger.version, record.trip.list_version, record.candidates_condition_version


def events(core, turn_id):
    request_id = core.turn(turn_id).request_id
    return [e.type for e in core.bus.history("s") if e.request_id == request_id and e.type != "turn.state"]


def metric(core, turn_id):
    request_id = core.turn(turn_id).request_id
    return [e for e in core.metrics.all() if e.type == "turn_completed" and e.request_id == request_id][-1]


def engine(monkeypatch, fn):
    """route가 부르는 M4 recommend를 바꾼다."""
    monkeypatch.setattr(pipeline, "m4_recommend", fn)


def top(n):
    return lambda ledger: fixed_recommend(ledger)[:n]


def confirm_itinerary(core, trip):
    record = core.store.get_trip(trip.id)
    record.trip = record.trip.model_copy(update={"itinerary_version": 1})
    core.store.put_trip(record)


def push_condition(core, trip, key):
    version = core.get_ledger(trip.id).version
    return core.patch_conditions(trip.id, s.ConditionPatch(request_id="other-%s-%d" % (key, version),
                                                           base_version=version, set=[condition(key)]))


def watch_contexts(core):
    """파이프라인이 읽은 TurnContext를 모은다."""
    seen = []
    original = core.turn_context

    def wrapped(turn_id):
        ctx = original(turn_id)
        seen.append(ctx)
        return ctx

    core.turn_context = wrapped
    return seen


def ticking_clock(monkeypatch):
    times = (NOW + timedelta(seconds=i) for i in itertools.count())
    monkeypatch.setattr(clock, "now", lambda: next(times))


# === 범위 A ======================================================================
# --- A1. now는 TurnContext 한 곳에서 -----------------------------------------------


def test_project_requires_now():
    core, trip = fresh_core()
    with pytest.raises(TypeError):
        core.snapshot(trip.id).project([condition("x")], ())


def test_stored_updated_at_is_the_context_now(monkeypatch):
    ticking_clock(monkeypatch)
    core, trip = fresh_core()
    seen = watch_contexts(core)
    say(core, change(item("place_type", "전시")))
    stored = [c for c in core.get_ledger(trip.id).conditions if c.key == "place_type"][0]
    assert seen[0].now is not None and stored.updated_at == seen[0].now


def test_retry_reads_a_new_now(monkeypatch):
    ticking_clock(monkeypatch)
    core, trip = fresh_core()
    seen = watch_contexts(core)
    raced = []

    def recommend(ledger):
        if not raced:
            raced.append(1)
            push_condition(core, trip, "first")  # 계산 중 다른 요청이 원장을 올린다 → 1번 다시
        return fixed_recommend(ledger)

    engine(monkeypatch, recommend)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert len(seen) == 2 and seen[0].now != seen[1].now
    stored = [c for c in core.get_ledger(trip.id).conditions if c.key == "place_type"][0]
    assert stored.updated_at == seen[1].now
    assert metric(core, turn_id).payload["retried"] is True


def test_route_does_not_read_the_clock(monkeypatch):
    core, trip = fresh_core()
    ctx = core.turn_context(new_turn(core))

    def no_clock():
        raise AssertionError("route가 시계를 읽었다")

    monkeypatch.setattr(clock, "now", no_clock)
    planned = pipeline.route(change(item("place_type", "전시")), ctx)
    assert planned.compute is not None


# --- A2. 바뀌는 것이 없는 변경 걸러내기 -----------------------------------------------


@pytest.mark.parametrize("items", [
    [],                                   # 빈 변경
    [item("없는 키", remove=True)],        # 없는 키 삭제
    [item("place_type", "전시")],          # 같은 값 다시 설정
], ids=["empty", "remove_missing", "same_value"])
def test_noop_change_says_already_set_and_changes_nothing(items):
    core, trip = fresh_core()
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="seed", base_version=1,
                                                    set=[condition("place_type", "전시")]))
    proposal = plan_after_recommend(core, trip)
    before = trip_state(core, trip)
    turn_id, reply = say(core, change(*items))
    assert reply.template_id == ALREADY_SET and reply.text == "이미 그렇게 되어 있어요."
    assert trip_state(core, trip) == before
    assert core.store.get_proposal(proposal.id).status == "open"  # stale로 돌리지 않는다
    assert events(core, turn_id) == []


def plan_after_recommend(core, trip):
    """지금 원장으로 후보를 다시 받고 코스 초안을 연다."""
    version = core.get_ledger(trip.id).version
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % version, base_version=version),
                               fixed_recommend))
    list_version = core.store.get_trip(trip.id).trip.list_version
    body = s.ItineraryCreate(request_id="plan-%d" % version, trip_id=trip.id, candidate_ids=["candidate-stub-1"],
                             list_version=list_version)
    return asyncio.run(core.create_itinerary(body, fixed_plan)).proposal


def test_partial_noop_keeps_only_real_changes():
    core, trip = fresh_core()
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="seed", base_version=1,
                                                    set=[condition("place_type", "전시")]))
    turn_id, _ = say(core, change(item("place_type", "전시"), item("parking", True), item("없음", remove=True)))
    updated = [e for e in core.bus.history("s") if e.type == "condition.updated"][-1]
    assert updated.data.changed_keys == ["parking"]


def test_effective_change_rules():
    core, trip = fresh_core()
    ledger = core.patch_conditions(trip.id, s.ConditionPatch(request_id="seed", base_version=1, set=[
        condition("a", 1), s.TripConditionInput(key="b", value=None, scope="trip", source="utterance",
                                                stated_unlimited=True)]))
    sets, removes = effective_change(ledger, [condition("a", 1), condition("a2", 1),
                                              s.TripConditionInput(key="b", value=None, scope="long_term",
                                                                   source="utterance", stated_unlimited=True)],
                                     ["a", "zzz", "b"])
    assert [c.key for c in sets] == ["a2", "b"]  # 같은 값은 빼고, scope가 다르면 바뀐 것
    assert removes == []                          # set한 키(a·b)와 없는 키(zzz)는 지우지 않는다


# --- A3. 후보 목록의 조건 버전 ------------------------------------------------------


def test_select_rejected_after_rest_condition_change():
    core, trip = fresh_core()
    push_condition(core, trip, "x")  # REST로 조건만 바꿈: 목록은 v1 조건으로 계산한 그대로
    assert trip_state(core, trip) == (2, 1, 1)
    select = s.Intent(type=I.SELECT_CANDIDATE, slots={"ranks": [1]}, confidence=1.0, source="rule")
    _, reply = say(core, select, observed=s.Observed(list_version=1))
    assert reply.template_id == REREAD_LIST


def test_select_accepted_when_list_matches_ledger():
    core, trip = fresh_core()
    select = s.Intent(type=I.SELECT_CANDIDATE, slots={"ranks": [1]}, confidence=1.0, source="rule")
    _, reply = say(core, select, observed=s.Observed(list_version=1))
    assert reply.template_id != REREAD_LIST


def test_course_draft_rejected_after_rest_condition_change():
    core, trip = fresh_core()
    push_condition(core, trip, "x")
    body = s.ItineraryCreate(request_id="plan", trip_id=trip.id, candidate_ids=["candidate-stub-1"], list_version=1)
    with pytest.raises(ApiError) as failed:
        asyncio.run(core.create_itinerary(body, fixed_plan))
    assert failed.value.code == s.ErrorCode.STALE_VERSION and failed.value.current_version == 2
    assert core.proposals(trip.id) == []


def test_course_draft_rejected_when_list_turns_stale_during_planning():
    """코스 계산 중(잠금 밖) 조건이 바뀌어도 옛 목록으로 초안을 열지 않는다."""
    core, trip = fresh_core()
    body = s.ItineraryCreate(request_id="plan", trip_id=trip.id, candidate_ids=["candidate-stub-1"], list_version=1)

    def planning(stops, snapshot):
        push_condition(core, trip, "x")
        return fixed_plan(stops, snapshot)

    with pytest.raises(ApiError) as failed:
        asyncio.run(core.create_itinerary(body, planning))
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert core.proposals(trip.id) == []


def test_select_rejected_after_voice_change_without_recompute(monkeypatch):
    core, trip = fresh_core()
    confirm_itinerary(core, trip)  # 확정 일정이 있어 조건만 반영
    say(core, change(item("place_type", "전시")))
    assert trip_state(core, trip) == (2, 1, 1)
    select = s.Intent(type=I.SELECT_CANDIDATE, slots={"ranks": [1]}, confidence=1.0, source="rule")
    _, reply = say(core, select, observed=s.Observed(list_version=1))
    assert reply.template_id == REREAD_LIST


# --- A4. 엔진 제한 시간·실패 기록 ---------------------------------------------------


def test_engine_timeout_applies_conditions_only(monkeypatch):
    core, trip = fresh_core()
    monkeypatch.setattr(pipeline, "ENGINE_TIMEOUT_S", 0.05)

    async def slow(ledger):
        await asyncio.sleep(1)
        return fixed_recommend(ledger)

    engine(monkeypatch, slow)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == COND_ENGINE_FAILED
    assert reply.text == "조건은 반영했어요. 추천은 다시 요청해 주세요."
    assert trip_state(core, trip) == (2, 1, 1)
    event = metric(core, turn_id)
    assert event.payload["outcome"] == "engine_failed" and event.payload["engine_error"] == "timeout"
    assert event.result == "fail"


def test_engine_api_error_keeps_code(monkeypatch):
    core, trip = fresh_core()

    def down(_ledger):
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "down")

    engine(monkeypatch, down)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == COND_ENGINE_FAILED
    assert metric(core, turn_id).payload["engine_error"] == "PROVIDER_UNAVAILABLE"
    assert metric(core, turn_id).payload["outcome"] == "engine_failed"


def test_engine_code_bug_fails_the_turn(monkeypatch):
    core, trip = fresh_core()

    def buggy(_ledger):
        raise TypeError("bad call")

    engine(monkeypatch, buggy)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert core.turn(turn_id).state == "failed" and reply is None
    assert trip_state(core, trip) == (1, 1, 1)  # 조건도 후보도 남지 않는다
    assert metric(core, turn_id).payload["outcome"] == "failed"
    assert metric(core, turn_id).payload["engine_error"] is None


def test_recommend_only_engine_failure_changes_nothing(monkeypatch):
    core, trip = fresh_core()
    engine(monkeypatch, lambda _l: (_ for _ in ()).throw(ApiError(s.ErrorCode.PROVIDER_RATE_LIMITED, "x")))
    turn_id, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.template_id == REC_ENGINE_FAILED
    assert trip_state(core, trip) == (1, 1, 1) and events(core, turn_id) == []
    assert metric(core, turn_id).payload["outcome"] == "engine_failed"


def test_successful_recommend_is_spoken_not_engine_failed():
    core, trip = fresh_core()
    turn_id, _ = say(core, change(item("place_type", "전시")))
    payload = metric(core, turn_id).payload
    assert payload["outcome"] == "spoken" and payload["engine_error"] is None


# --- A5. 깊은 복사·두 번째 조건 반영 -------------------------------------------------


def test_stored_ledger_is_a_copy_of_the_projection():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("a")], (), now=NOW)
    turn_id = new_turn(core)
    core.commit_turn(turn_id, basis, s.TurnReply(template_id="t", text="네"),
                     apply=lambda ops: ops.patch_conditions(projection))
    stored = core.store.get_trip(trip.id).ledger
    assert stored == projection.ledger and stored is not projection.ledger
    assert stored.conditions[0] is not projection.ledger.conditions[0]
    projection.ledger.conditions.clear()
    assert [c.key for c in core.get_ledger(trip.id).conditions] == ["a"]


def test_second_condition_change_in_one_turn_fails_the_turn():
    core, trip = fresh_core()

    def route(intent, ctx):
        projection = ctx.basis.project([condition("a")], (), now=ctx.now)

        def apply(ops, _):
            ops.patch_conditions(projection)
            ops.patch_conditions(projection)

        return Plan("ack.approved", apply=apply)

    turn_id = new_turn(core)
    asyncio.run(Pipeline(core, m2=lambda: FixedM2(change(item("a"))), route=route).run(turn_id))
    assert core.turn(turn_id).state == "failed"
    assert core.get_ledger(trip.id).version == 1
    assert metric(core, turn_id).payload["retried"] is False  # STALE처럼 다시 하지 않는다


# === 범위 B ======================================================================


def test_condition_change_recommends_in_one_commit():
    core, trip = fresh_core()
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == REC_MANY
    assert reply.values == {"first": "stub-place-1", "second": "stub-place-2"}
    assert reply.text == "가장 잘 맞는 곳은 stub-place-1, 그다음은 stub-place-2예요. 나머지 후보도 들려 드릴까요?"
    assert reply.pending_question.kind == "more_candidates"
    assert trip_state(core, trip) == (2, 2, 2)
    assert events(core, turn_id) == ["condition.updated", "candidates.ready"]


def test_cancel_during_compute_leaves_nothing(monkeypatch):
    core, trip = fresh_core()
    turn_id = new_turn(core)

    def recommend(ledger):
        core.cancel_turn(turn_id, s.TurnCancel(reason="user"))
        return fixed_recommend(ledger)

    engine(monkeypatch, recommend)
    say(core, change(item("place_type", "전시")), turn_id=turn_id)
    assert trip_state(core, trip) == (1, 1, 1) and events(core, turn_id) == []
    assert core.turn(turn_id).state == "cancelled"


def test_cancel_right_before_commit_leaves_nothing():
    core, trip = fresh_core()
    turn_id = new_turn(core)
    hook = lambda _t: core.cancel_turn(turn_id, s.TurnCancel(reason="user"))  # noqa: E731
    say(core, change(item("place_type", "전시")), hook=hook, turn_id=turn_id)
    assert trip_state(core, trip) == (1, 1, 1) and events(core, turn_id) == []


def test_one_candidate(monkeypatch):
    core, trip = fresh_core()
    engine(monkeypatch, top(1))
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == REC_ONE and reply.text == "조건에 맞는 곳은 stub-place-1 한 곳이에요."
    assert reply.pending_question is None
    assert trip_state(core, trip) == (2, 2, 2)


def test_zero_candidates_keeps_old_list(monkeypatch):
    core, trip = fresh_core()
    engine(monkeypatch, top(0))
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == REC_NONE
    assert reply.text == "조건에 맞는 곳을 찾지 못했어요. 조건을 조금 바꿔 볼까요?"
    assert reply.pending_question.question_id == REC_NONE and reply.pending_question.kind == "other"
    assert trip_state(core, trip) == (2, 1, 1)  # 조건은 반영, 후보 목록은 새로 만들지 않음
    assert events(core, turn_id) == ["condition.updated"]


@pytest.mark.parametrize("n,template_id,text", [
    (5, REC_MANY + ".closed", "아까 코스 안은 닫았어요. 가장 잘 맞는 곳은 stub-place-1, 그다음은 stub-place-2예요."),
    (1, REC_ONE + ".closed", "아까 코스 안은 닫았어요. 조건에 맞는 곳은 stub-place-1 한 곳이에요."),
    (0, REC_NONE + ".closed", "아까 코스 안은 닫았어요. 조건에 맞는 곳을 찾지 못했어요."),
])
def test_closing_open_proposal_is_announced_without_new_question(monkeypatch, n, template_id, text):
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    engine(monkeypatch, top(n))
    _, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == template_id and reply.text == text
    assert reply.pending_question is None  # 열린 변경안이 있었으면 새 질문을 싣지 않는다
    assert core.store.get_proposal(proposal.id).status == "stale"


def test_engine_failure_with_open_proposal_announces_close(monkeypatch):
    core, trip = fresh_core()
    plan(core, trip, "plan-1")
    engine(monkeypatch, lambda _l: (_ for _ in ()).throw(ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "x")))
    _, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == COND_ENGINE_FAILED + ".closed"
    assert reply.text == "아까 코스 안은 닫았어요. 조건은 반영했어요. 추천은 다시 요청해 주세요."


def test_recommend_without_change_and_open_proposal_uses_no_question_sentence():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    _, reply = say(core, change(type_=I.RECOMMEND))
    assert reply.template_id == REC_MANY + ".noq" and reply.pending_question is None
    assert "닫았어요" not in reply.text and not reply.text.endswith("?")
    assert core.store.get_proposal(proposal.id).status == "open"  # 조건이 그대로라 닫지 않는다
    assert trip_state(core, trip) == (1, 2, 1)


def test_heard_question_matches_attached_question(monkeypatch):
    """질문으로 끝나는 문장에는 질문이 실리고, 질문 없는 문장에는 실리지 않는다."""
    for n in (5, 1, 0):
        core, trip = fresh_core()
        engine(monkeypatch, top(n))
        _, reply = say(core, change(item("place_type", "전시")))
        assert reply.text.endswith("?") == (reply.pending_question is not None), (n, reply.text)


def test_more_candidates_question_is_valid_for_next_turn():
    core, trip = fresh_core()
    say(core, change(item("place_type", "전시")))
    ctx = core.turn_context(new_turn(core))
    assert ctx.pending_question is not None and ctx.pending_question.kind == "more_candidates"


def test_confirmed_itinerary_applies_conditions_only():
    core, trip = fresh_core()
    confirm_itinerary(core, trip)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == COND_KEPT_ITINERARY
    assert reply.text == "조건을 반영했어요. 확정한 코스는 그대로 두었어요."
    assert trip_state(core, trip) == (2, 1, 1) and events(core, turn_id) == ["condition.updated"]


def test_no_candidates_yet_applies_conditions_only():
    core, trip = fresh_core()
    record = core.store.get_trip(trip.id)
    record.candidates = []
    core.store.put_trip(record)
    turn_id, reply = say(core, change(item("place_type", "전시")))
    assert reply.template_id == COND_APPLIED and reply.text == "조건을 반영했어요."
    assert core.get_ledger(trip.id).version == 2


def test_recommend_intent_with_conditions_recommends_even_with_confirmed_itinerary():
    core, trip = fresh_core()
    confirm_itinerary(core, trip)
    _, reply = say(core, change(item("place_type", "전시"), type_=I.RECOMMEND))
    assert reply.template_id == REC_MANY and trip_state(core, trip) == (2, 2, 2)


def test_slots_to_patch():
    sets, removes = condition_patch([
        item("place_type", "전시"),
        item("place_type", "공원"),                                 # 같은 키 두 번: 마지막만
        item("max_distance", "30분 이내"),                           # 말한 표현 그대로
        item("crowd", None, unlimited=True),
        item("weather", remove=True),
        item("walking", "적게", replaces="parking", scope="long_term"),
    ])
    by_key = {c.key: c for c in sets}
    assert list(by_key) == ["place_type", "max_distance", "crowd", "walking"]
    assert by_key["place_type"].value == "공원" and by_key["max_distance"].value == "30분 이내"
    assert by_key["crowd"].stated_unlimited is True and by_key["walking"].scope == "long_term"
    assert all(c.source == "utterance" for c in sets)
    assert removes == ["weather", "parking"]


@pytest.mark.parametrize("bad", ["전시", [{"value": 1}], [{"key": "a", "scope": "forever"}], [3]])
def test_malformed_slots_clarify(bad):
    assert condition_patch(bad) is None
    core, trip = fresh_core()
    intent = s.Intent(type=I.SET_CONDITION, slots={"conditions": bad}, confidence=1.0, source="llm")
    _, reply = say(core, intent)
    assert reply.template_id == CLARIFY_UNKNOWN and core.get_ledger(trip.id).version == 1


def test_replace_removes_old_key_end_to_end():
    core, trip = fresh_core()
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="seed", base_version=1, set=[condition("parking")]))
    plan_after_recommend(core, trip)
    say(core, change(item("walking", "적게", replaces="parking")))
    keys = [c.key for c in core.get_ledger(trip.id).conditions]
    assert keys == ["walking"]


def test_low_confidence_change_does_not_touch_state():
    core, trip = fresh_core()
    _, reply = say(core, change(item("place_type", "전시"), confidence=0.6))
    assert reply.template_id == CLARIFY_UNKNOWN and trip_state(core, trip) == (1, 1, 1)


def test_recommend_with_conditions_needs_change_confidence():
    """조건이 실린 추천은 상태 변경 기준(0.7) 미만이면 조건을 바꾸지 않는다. 조건이 없으면 읽기 기준(0.5)."""
    core, trip = fresh_core()
    _, reply = say(core, change(item("place_type", "전시"), type_=I.RECOMMEND, confidence=0.6))
    assert reply.template_id == CLARIFY_UNKNOWN and trip_state(core, trip) == (1, 1, 1)
    _, reply = say(core, change(type_=I.RECOMMEND, confidence=0.6))
    assert reply.template_id == REC_MANY and trip_state(core, trip) == (1, 2, 1)
