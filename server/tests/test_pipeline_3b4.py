"""3-B4: 질문 유효 시간은 처음 물은 시각부터(되묻기가 연장하지 않음), 목적지 보기 질문은 조건 버전에 묶임,
계약 1.4의 새 질문 종류(destination, destination_choice, condition_value)의 유효 조건."""

import asyncio
import itertools

import pytest

import schemas as s
from app import clock
from app.core import PENDING_QUESTION_TTL_S, QUESTION_RULES
from app.main import fixed_recommend, fixed_summary
from app.pipeline import CONFIRM_COURSE, PRESS_CONFIRM
from test_pipeline_approve import seen, say, status, world

_ids = itertools.count(1)
TTL = PENDING_QUESTION_TTL_S


@pytest.fixture
def at(monkeypatch):
    """at(초): 단조 시계를 기준 시각 + 초로 고정한다."""
    base = clock.monotonic()

    def move(seconds):
        monkeypatch.setattr(clock, "monotonic", lambda: base + seconds)
    move(0)
    return move


def new_turn(core, barge_in=False):
    turn_id = "b4-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=barge_in))
    return turn_id


def asked(core, kind, turn_id=None, question_id=None, **fields):
    """질문을 실은 턴을 반영한다. turn_id를 주면 그 (처리 중) 턴으로 반영한다."""
    turn_id = turn_id or new_turn(core)
    question = s.PendingQuestion(question_id=question_id or "ask." + kind, kind=kind, **fields)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask", text="?", pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return turn_id, question


def no_question(core, turn_id=None):
    turn_id = turn_id or new_turn(core)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ack", text="네."), seen=core.turn_context(turn_id).seen_question)
    return turn_id


def context(core, barge_in=False):
    return core.turn_context(new_turn(core, barge_in))


def change_conditions(core, trip):
    version = core.get_ledger(trip.id).version
    core.patch_conditions(trip.id, s.ConditionPatch(request_id="cond-%d" % next(_ids), base_version=version, set=[
        s.TripConditionInput(key="parking", value="주차 쉬운 곳", scope="trip", source="touch")]))


def recommend_again(core, trip):
    version = core.get_ledger(trip.id).version
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % next(_ids), base_version=version),
                               fixed_recommend))


def new_trip(core, trip):
    core.end_trip(trip.id, s.TripEnd(request_id="end-%d" % next(_ids)), fixed_summary)
    return core.create_trip(s.TripCreate(request_id="trip-%d" % next(_ids), session_id="s"))


def destination_choice(core, turn_id=None):
    turn_id = turn_id or new_turn(core)
    return asked(core, "destination_choice", turn_id=turn_id, question_id="destination_choice:" + turn_id,
                 choices=[{"value": "kakao:1", "label": "양평역"}, {"value": "kakao:2", "label": "양평시장"}])


# --- 질문 종류별 유효 조건 표 --------------------------------------------------------


def test_rules_table_has_new_kinds():
    assert QUESTION_RULES["destination_choice"] == ("trip", "conditions", "mode")
    assert QUESTION_RULES["destination"] == ("trip", "mode")
    assert QUESTION_RULES["condition_value"] == ("trip", "mode")
    # 기존 종류는 그대로
    assert QUESTION_RULES["approve_proposal"] == ("proposal", "trip", "mode")
    assert QUESTION_RULES["more_candidates"] == QUESTION_RULES["keep_attrs"] == ("trip", "list", "mode")


# --- ① 유효 시간은 처음 물은 시각부터 ----------------------------------------------------


def test_reasking_same_question_does_not_restart_ttl(at):
    core, trip, [p] = world()
    _, question = asked(core, "approve_proposal", proposal_id=p.id)
    at(TTL - 10)
    asked(core, "approve_proposal", proposal_id=p.id)  # 같은 질문을 다시 묻는다
    at(TTL - 1)
    assert context(core).pending_question == question
    at(TTL + 1)  # 처음 물은 때부터 60초 초과(다시 물은 때부터는 11초)
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "expired"


def test_pipeline_reconfirm_does_not_restart_ttl(at):
    """실제 재확인 흐름: "응"인데 화면이 다른 걸 보고 있어 다시 물어도 시간은 이어진다."""
    core, trip, [p] = world()
    asked(core, "approve_proposal", question_id=CONFIRM_COURSE, proposal_id=p.id)
    at(30)
    first = say(core, observed=s.Observed()).reply  # 이미 확정할지 물은 뒤라 "화면에서 확정을" 안내, 질문은 유지
    assert first.template_id == PRESS_CONFIRM and first.pending_question.proposal_id == p.id
    at(50)
    assert say(core, observed=s.Observed()).reply.template_id == PRESS_CONFIRM  # 질문 유지, 시간은 이어짐
    at(TTL + 1)
    assert context(core).dropped_question == "expired"
    # 질문이 없어진 뒤의 "응"은 승인이 아니다: 열린 1개를 보고 있으니 처음부터 다시 묻는다(새 질문, 새 시간)
    reply = say(core, observed=seen(p)).reply
    assert reply.template_id == CONFIRM_COURSE and status(core, p) == "open"
    at(TTL + 1 + TTL - 1)
    assert context(core).pending_question == reply.pending_question


def test_reasking_many_times_still_expires(at):
    core, trip, [p] = world()
    asked(core, "approve_proposal", proposal_id=p.id)
    for second in range(10, 60, 10):
        at(second)
        asked(core, "approve_proposal", proposal_id=p.id)
    at(TTL + 0.5)
    assert context(core).dropped_question == "expired"


@pytest.mark.parametrize("change", [
    {"kind": "approve_proposal", "proposal": "other"},        # 같은 question_id, 다른 변경안
    {"kind": "more_candidates"},                               # 다른 종류
])
def test_different_question_starts_new_ttl(at, change):
    core, trip, [p, q] = world(n_open=2)
    asked(core, "approve_proposal", proposal_id=p.id)
    at(TTL - 10)
    proposal_id = q.id if change.get("proposal") else (p.id if change["kind"] == "approve_proposal" else None)
    _, second = asked(core, change["kind"], question_id=change.get("question_id"), proposal_id=proposal_id)
    at(TTL + 30)  # 처음 질문 기준으로는 지났지만 새 질문 기준으로는 40초
    assert context(core).pending_question == second


def test_approval_question_with_other_question_id_same_proposal_is_the_same_question(at):
    """승인 질문은 (종류, 변경안)이 같으면 같은 질문이다. "이대로 확정할까요?" 뒤의 "이 코스로 확정할까요?"는
    시간을 새로 얻지 않는다(Fable 검토: 낮은 확신 "응"의 첫 재확인이 60초를 더 얻던 문제)."""
    core, trip, [p] = world()
    asked(core, "approve_proposal", proposal_id=p.id)
    at(TTL - 10)
    _, second = asked(core, "approve_proposal", question_id=CONFIRM_COURSE, proposal_id=p.id)
    at(TTL - 1)
    assert context(core).pending_question == second
    at(TTL + 1)
    assert context(core).dropped_question == "expired"


def test_same_target_with_different_target_id_is_a_new_question(at):
    core, trip, _ = world(n_open=0)
    asked(core, "condition_value", question_id="condition_value:t", condition_key="arrive_by")
    at(TTL - 5)
    _, second = asked(core, "condition_value", question_id="condition_value:t", condition_key="return_by")
    at(TTL + 5)
    assert context(core).pending_question == second


def test_reasking_after_expiry_starts_new_ttl(at):
    core, trip, [p] = world()
    asked(core, "approve_proposal", proposal_id=p.id)
    at(TTL + 1)
    _, question = asked(core, "approve_proposal", proposal_id=p.id)  # 앞 질문은 이미 버려졌다
    at(TTL + 1 + TTL - 1)
    assert context(core).pending_question == question


def test_reasking_after_a_turn_without_question_starts_new_ttl(at):
    core, trip, [p] = world()
    asked(core, "approve_proposal", proposal_id=p.id)
    at(20)
    no_question(core)  # 사이에 질문 없는 응답: 질문이 끝났다
    at(40)
    _, question = asked(core, "approve_proposal", proposal_id=p.id)
    at(40 + TTL - 1)
    assert context(core).pending_question == question


def test_reask_by_interrupting_turn_keeps_first_time(at):
    """끊긴 질문을 끊은 턴(barge_in)이 다시 물어도 처음 시각을 이어받는다."""
    core, trip, [p] = world()
    first_turn, question = asked(core, "approve_proposal", proposal_id=p.id)
    at(30)
    core.cancel_turn(first_turn, s.TurnCancel(reason="barge_in"))
    asked(core, "approve_proposal", turn_id=new_turn(core, barge_in=True), proposal_id=p.id)
    at(TTL + 1)
    assert context(core).dropped_question == "expired"


def test_reask_after_cancelled_question_by_other_turn_is_new(at):
    """끊긴 질문은 끊지 않은 턴에게는 이미 버려진 질문이라, 그 턴이 다시 물으면 새 질문이다."""
    core, trip, [p] = world()
    first_turn, _ = asked(core, "approve_proposal", proposal_id=p.id)
    at(30)
    core.cancel_turn(first_turn, s.TurnCancel(reason="barge_in"))
    _, question = asked(core, "approve_proposal", proposal_id=p.id)
    at(30 + TTL - 1)
    assert context(core).pending_question == question


def test_late_reask_after_other_turn_answered_is_new(at):
    """동시 도착: 턴 A가 질문을 본 뒤, 다른 턴 B가 질문 없는 응답을 먼저 반영하고, A가 같은 질문을 다시 물으며
    늦게 반영되면 이어받지 않는다(직전 반영 턴 B에는 질문이 없다)."""
    core, trip, [p] = world()
    asked(core, "approve_proposal", proposal_id=p.id)
    at(20)
    turn_a = new_turn(core)
    assert core.turn_context(turn_a).pending_question is not None
    no_question(core)  # B
    at(40)
    _, question = asked(core, "approve_proposal", turn_id=turn_a, proposal_id=p.id)
    at(40 + TTL - 1)
    assert context(core).pending_question == question


def test_reasking_turn_cancelled_before_commit_leaves_nothing(at):
    """반영 전 취소된 되묻기 턴은 아무것도 남기지 않는다: 처음 질문과 그 시각이 그대로다."""
    core, trip, [p] = world()
    _, question = asked(core, "approve_proposal", proposal_id=p.id)
    at(30)
    turn_id = new_turn(core)
    core.cancel_turn(turn_id, s.TurnCancel(reason="new_request"))
    with pytest.raises(Exception):
        asked(core, "approve_proposal", turn_id=turn_id, proposal_id=p.id)
    at(TTL - 1)
    assert context(core).pending_question == question
    at(TTL + 1)
    assert context(core).dropped_question == "expired"


# --- ② 새 질문 종류의 유효 조건 --------------------------------------------------------


@pytest.mark.parametrize("kind", ["destination", "destination_choice", "condition_value"])
def test_new_kinds_kept_while_conditions_hold(kind):
    core, trip, _ = world(n_open=0)
    _, question = destination_choice(core) if kind == "destination_choice" else asked(core, kind)
    assert context(core).pending_question == question


@pytest.mark.parametrize("kind", ["destination", "destination_choice", "condition_value"])
def test_new_kinds_of_cancelled_turn_are_dropped(kind):
    core, trip, _ = world(n_open=0)
    turn_id, _ = destination_choice(core) if kind == "destination_choice" else asked(core, kind)
    core.cancel_turn(turn_id, s.TurnCancel(reason="barge_in"))
    assert context(core).dropped_question == "turn_cancelled"


@pytest.mark.parametrize("kind", ["destination", "destination_choice", "condition_value"])
def test_new_kinds_expire_after_ttl(at, kind):
    core, trip, _ = world(n_open=0)
    _, question = destination_choice(core) if kind == "destination_choice" else asked(core, kind)
    at(TTL - 0.5)
    assert context(core).pending_question == question
    at(TTL + 0.5)
    assert context(core).dropped_question == "expired"


@pytest.mark.parametrize("kind", ["destination", "destination_choice", "condition_value"])
def test_new_kinds_from_previous_trip_are_dropped(kind):
    core, trip, _ = world(n_open=0)
    destination_choice(core) if kind == "destination_choice" else asked(core, kind)
    new_trip(core, trip)
    assert context(core).dropped_question == "other_trip"


def test_destination_choice_dropped_when_conditions_change():
    """보기 장소는 그때 조건으로 찾은 것이다. 조건 버전이 바뀌면(버튼으로 바꿔도) 질문을 버린다."""
    core, trip, _ = world(n_open=0)
    destination_choice(core)
    change_conditions(core, trip)
    ctx = context(core)
    assert ctx.pending_question is None and ctx.dropped_question == "condition_version_changed"


def test_destination_choice_asked_by_condition_changing_turn_is_bound_to_new_version():
    """조건을 바꾸면서 보기 질문을 실은 턴은 바뀐 뒤의 조건 버전에 묶인다(반영 뒤의 버전을 기록)."""
    core, trip, _ = world(n_open=0)
    change_conditions(core, trip)  # 같은 턴 안의 반영을 흉내: 조건 반영 뒤 질문을 싣는 턴
    _, question = destination_choice(core)
    assert context(core).pending_question == question


def test_destination_choice_kept_when_only_list_changes():
    core, trip, _ = world(n_open=0)
    _, question = destination_choice(core)
    recommend_again(core, trip)
    assert context(core).pending_question == question


@pytest.mark.parametrize("kind", ["destination", "condition_value"])
def test_destination_and_condition_value_survive_condition_change(kind):
    """destination·condition_value는 여행만 본다(조건이 바뀌어도 묻는 내용이 그대로라서)."""
    core, trip, _ = world(n_open=0)
    _, question = asked(core, kind)
    change_conditions(core, trip)
    recommend_again(core, trip)
    assert context(core).pending_question == question


def test_destination_choice_question_id_names_its_turn():
    core, trip, _ = world(n_open=0)
    turn_id, question = destination_choice(core)
    assert question.question_id == "destination_choice:" + turn_id


def test_reasking_destination_choice_keeps_first_time(at):
    core, trip, _ = world(n_open=0)
    first_turn, question = destination_choice(core)
    at(40)
    asked(core, "destination_choice", question_id=question.question_id, choices=question.choices)
    at(TTL + 1)
    assert context(core).dropped_question == "expired"
