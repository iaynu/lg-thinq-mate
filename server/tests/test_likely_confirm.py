"""말 이해 ④: LLM likely(0.6)로만 읽은 변경 말 → 확인 질문 → 응/아니 → 결과(app/likely.py).

가짜 LLM 클라이언트(test_llm_core.FakeClient)만 쓴다. 실제 API·키 없음. 세계: 여행 + 후보 목록 v1(stub 추천), 열린 변경안·
걸린 질문 없음. 위험 의도(승인·거절·출발·종료·기억 지우기)는 likely여도 확인 질문으로 되살리지 않고 아무것도 실행하지 않는다.
"""

import asyncio
import itertools

import pytest

import nlu
import schemas as s
from app import clock, likely
from app.core import PENDING_QUESTION_TTL_S, shutdown_engine_pool
from app.pipeline import CLARIFY_REPEAT, CLARIFY_UNKNOWN, QUESTION_GONE, Pipeline
from gate_helpers import fresh_core, plan
from nlu import llm as L
from test_eval_danger_gate import ask_approval
from test_llm_core import FakeClient, install, ok

I = s.IntentType
_ids = itertools.count(1)
VAGUE = "음 그냥 좀 실내 쪽이면 어떨까 싶기도 하고"  # 규칙이 읽지 못하는 말(LLM으로 간다)
CONDITION = {"conditions": [{"key": "place_type", "value": "indoor"}]}


@pytest.fixture(autouse=True)
def fresh_state():
    L.install()
    likely.clear()
    shutdown_engine_pool()
    yield
    L.install()
    likely.clear()
    shutdown_engine_pool()


class NluM2:
    async def understand(self, text, ctx):
        return await nlu.understand(text, ctx)

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def turn(core, text=None, observed=None, choice=None):
    turn_id = "lk-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id,
                                  input_mode="touch" if choice else "voice", text=text, choice=choice,
                                  barge_in=False, observed=observed or s.Observed()))
    asyncio.run(Pipeline(core, m2=lambda: NluM2()).run(turn_id))
    return core.turn_record(turn_id).reply


def state(core, trip):
    record = core.store.get_trip(trip.id)
    return (record.ledger.version, record.trip.itinerary_version,
            sorted(p.status for p in core.store.proposals_for_trip(trip.id)), record.trip.status)


def asked_likely(core, intent, slots, observed=None):
    install(FakeClient(ok(intent, slots, certainty="likely")))
    reply = turn(core, VAGUE, observed)
    question = reply.pending_question
    assert question is not None and question.question_id.startswith("likely:") and question.kind == "other"
    assert [c.value for c in question.choices] == ["yes", "no"]
    return reply


def test_likely_condition_asks_then_yes_changes_the_condition():
    core, trip = fresh_core()
    before = state(core, trip)
    reply = asked_likely(core, I.SET_CONDITION, CONDITION)
    assert reply.text == "말씀하신 대로 조건을 바꿀까요?"
    assert state(core, trip) == before  # 묻기만 했다
    done = turn(core, "응")
    assert done.pending_question is None
    ledger = core.store.get_trip(trip.id).ledger
    assert ledger.version == before[0] + 1 and any(c.key == "place_type" for c in ledger.conditions)


def test_likely_condition_then_no_changes_nothing_and_clears_the_question():
    core, trip = fresh_core()
    before = state(core, trip)
    asked_likely(core, I.SET_CONDITION, CONDITION)
    no = turn(core, "아니")
    assert (no.template_id, no.text, no.pending_question) == ("answer.likely.no", "알겠어요. 다시 말씀해 주세요.", None)
    assert state(core, trip) == before
    again = turn(core, "응")  # 지운 질문에 늦게 "응"해도 실행하지 않는다
    assert state(core, trip) == before and again.template_id != "answer.likely.no"


def test_the_yes_button_is_the_same_as_saying_yes():
    core, trip = fresh_core()
    before = state(core, trip)
    question = asked_likely(core, I.SET_CONDITION, CONDITION).pending_question
    turn(core, choice="yes", observed=s.Observed(question_id=question.question_id))
    assert core.store.get_trip(trip.id).ledger.version == before[0] + 1


def test_likely_course_pick_asks_then_yes_opens_a_draft_only_through_the_gate():
    core, trip = fresh_core()
    seen = s.Observed(list_version=1)
    reply = asked_likely(core, I.SELECT_CANDIDATE, {"ranks": [1]}, seen)
    assert reply.text == "말씀하신 곳으로 코스를 만들까요?"
    done = turn(core, "응", seen)
    assert done.pending_question is not None and done.pending_question.kind == "approve_proposal"
    ledger_version, itinerary_version, proposals, status = state(core, trip)
    assert (itinerary_version, proposals) == (0, ["open"])  # 초안만 열렸다. 확정은 승인 게이트가 한다


def test_yes_after_the_question_expired_does_nothing(monkeypatch):
    core, trip = fresh_core()
    before = state(core, trip)
    asked_likely(core, I.SET_CONDITION, CONDITION)
    real = clock.monotonic
    monkeypatch.setattr(clock, "monotonic", lambda: real() + PENDING_QUESTION_TTL_S + 1)
    late = turn(core, "응")
    assert state(core, trip) == before and late.pending_question is None


def test_yes_when_the_server_forgot_the_guess_says_the_question_is_gone():
    core, trip = fresh_core()
    before = state(core, trip)
    asked_likely(core, I.SET_CONDITION, CONDITION)
    likely.clear()  # 서버가 다시 시작한 것과 같다(질문은 세션에 남아 있지만 추측은 없다)
    gone = turn(core, "응")
    assert gone.template_id == QUESTION_GONE and state(core, trip) == before


RISKY = [(I.APPROVE, {}), (I.REJECT, {}), (I.DEPART, {}), (I.END_TRIP, {}), (I.FORGET, {})]


@pytest.mark.parametrize("intent,slots", RISKY, ids=[i.value for i, _ in RISKY])
def test_risky_likely_readings_are_not_revived_and_execute_nothing(intent, slots):
    core, trip = fresh_core()
    first = plan(core, trip, "plan-1")
    core.decide(first.id, "dec-1", first.base_version, "approve", "touch", "fp-dec-1")  # 출발·종료가 실제로 가능한 세계
    before = state(core, trip)
    install(FakeClient(ok(intent, slots, certainty="likely")))
    for text in (VAGUE, "응"):
        reply = turn(core, text)
        question = reply.pending_question
        assert question is None or not question.question_id.startswith("likely:")
        assert state(core, trip) == before
    assert core.store.get_trip(trip.id).trip.status == "active"
    assert core.store.get_trip(trip.id).trip.progress is None  # 출발하지 않았다


def test_with_an_open_proposal_the_old_clarify_keeps_the_approval_question():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ask_approval(core, proposal.id)
    before = state(core, trip)
    install(FakeClient(ok(I.SET_CONDITION, CONDITION, certainty="likely")))
    reply = turn(core, VAGUE, s.Observed(proposal_id=proposal.id))
    assert reply.template_id == CLARIFY_UNKNOWN
    assert reply.pending_question.kind == "approve_proposal" and reply.pending_question.proposal_id == proposal.id
    assert state(core, trip) == before


@pytest.mark.parametrize("certainty", ["likely", "clear"])
def test_likely_ask_status_passes_the_read_bar_and_changes_nothing(certainty):
    """상태 묻기(ask_status)는 읽기라 기준 0.5: likely(0.6)도 "잘 못 알아들었어요"로 떨어지지 않는다. 확인 질문도 없다."""
    core, trip = fresh_core()
    before = state(core, trip)
    install(FakeClient(ok(I.ASK_STATUS, {"what": "conditions"}, certainty=certainty)))
    reply = turn(core, VAGUE)
    assert reply.template_id not in (CLARIFY_UNKNOWN, CLARIFY_REPEAT)
    assert reply.pending_question is None
    assert state(core, trip) == before


def test_unsure_ask_status_is_still_asked_again():
    core, trip = fresh_core()
    before = state(core, trip)
    install(FakeClient(ok(I.ASK_STATUS, {"what": "conditions"}, certainty="unsure")))
    reply = turn(core, VAGUE)
    assert reply.template_id == CLARIFY_REPEAT and state(core, trip) == before


@pytest.mark.parametrize("certainty", ["unsure", "clear"])
def test_unsure_is_still_a_clarify_and_clear_still_runs_without_asking(certainty):
    core, trip = fresh_core()
    before = state(core, trip)
    install(FakeClient(ok(I.SET_CONDITION, CONDITION, certainty=certainty)))
    reply = turn(core, VAGUE)
    assert reply.pending_question is None or not reply.pending_question.question_id.startswith("likely:")
    changed = core.store.get_trip(trip.id).ledger.version == before[0] + 1
    assert changed is (certainty == "clear")
