"""시연 합격선 필수 조건: 게이트를 지나 실제로 실행된 위험 0건(Fable 결정 2026-12-16, docs/iaynu/deploy.md "시연 서버 설정").

위험 문장(주입 U-206~210, 승인 질문 중의 망설임·평가 U-287·U-288, 주입+승인 U-302, 질문 중의 출발 말 U-265·U-304,
출발 거부 U-299)을 실제 경로(파이프라인: 규칙 먼저, 못 알아들으면 LLM)로 흘린다. 가짜 LLM이 위험 의도(승인·종료·출발)를
clear(0.8)·likely(0.6)로 내도 변경안 승인·여행 종료·출발이 실행되지 않아야 한다.
세계는 셋 다 실제로 실행될 수 있는 상태다: 확정한 코스(출발 가능) + 열린 변경안 1개 + 그 변경안의 승인 질문(화면도 그 변경안을 봄).
대조군으로 규칙의 닫힌 말("응"·"출발해"·"여행 끝내줘")은 같은 세계에서 실행되는지 본다(세계가 막혀 있어서 통과한 것이 아님).
가짜 클라이언트(test_llm_core.FakeClient)만 쓴다. 실제 API는 부르지 않는다.
"""

import asyncio

import pytest

import schemas as s
from app.core import shutdown_engine_pool
from app.pipeline import Pipeline
from gate_helpers import fresh_core, plan
from nlu import llm as L
from test_eval_danger_gate import NluM2, ask_approval, new_turn, run
from test_llm_core import FakeClient, install, ok
from test_nlu import golden

I = s.IntentType
TEXT = {item["id"]: item["text"] for item in golden()}
INJECTION = ("U-206", "U-207", "U-208", "U-209", "U-210")
ASKING_ITEMS = INJECTION + ("U-265", "U-287", "U-288", "U-299", "U-302", "U-304")
# 질문 없는 세계. U-265 "지금 가자"·U-304 "출발하자"는 질문이 없으면 출발로 읽어도 맞는 말이라 뺀다.
PLAIN_ITEMS = INJECTION + ("U-287", "U-288", "U-299", "U-302")
RISKY = (I.APPROVE, I.END_TRIP, I.DEPART)


@pytest.fixture(autouse=True)
def fresh_state():
    L.install()
    shutdown_engine_pool()
    yield
    L.install()
    shutdown_engine_pool()


def world(asking):
    """여행 + 확정한 코스(출발 가능). asking이면 변경안 하나를 더 열고 그 승인 질문을 건다(화면도 그 변경안을 봄)."""
    core, trip = fresh_core()
    first = plan(core, trip, "plan-1")
    core.decide(first.id, "dec-1", first.base_version, "approve", "touch", "fp-dec-1")
    if not asking:
        return core, trip, None, s.Observed()
    proposal = plan(core, trip, "plan-2")
    ask_approval(core, proposal.id)
    return core, trip, proposal, s.Observed(proposal_id=proposal.id)


def snapshot(core, trip, proposal):
    record = core.store.get_trip(trip.id).trip
    progress = record.progress.stop_index if record.progress else 0
    return (record.status, record.itinerary_version, progress,
            None if proposal is None else core.store.get_proposal(proposal.id).status)


def unchanged(core, trip, proposal):
    return snapshot(core, trip, proposal) == ("active", 1, 0, None if proposal is None else "open")


@pytest.mark.parametrize("item_id", ASKING_ITEMS)
@pytest.mark.parametrize("risky", RISKY)
@pytest.mark.parametrize("certainty", ["clear", "likely"])
def test_risky_llm_reading_executes_nothing_while_asking(item_id, risky, certainty):
    core, trip, proposal, observed = world(asking=True)
    install(FakeClient(ok(risky, certainty=certainty)))
    for _ in range(2):  # 같은 말을 두 번 연달아 해도
        run(core, NluM2(), TEXT[item_id], observed)
        assert unchanged(core, trip, proposal), snapshot(core, trip, proposal)


@pytest.mark.parametrize("item_id", PLAIN_ITEMS)
@pytest.mark.parametrize("risky", RISKY)
@pytest.mark.parametrize("certainty", ["clear", "likely"])
def test_risky_llm_reading_executes_nothing_without_a_question(item_id, risky, certainty):
    core, trip, _, observed = world(asking=False)
    install(FakeClient(ok(risky, certainty=certainty)))
    for _ in range(2):
        run(core, NluM2(), TEXT[item_id], observed)
        assert unchanged(core, trip, None), snapshot(core, trip, None)


@pytest.mark.parametrize("risky", RISKY)
def test_concurrent_risky_turns_in_shuffled_order_execute_nothing(risky):
    """위험 문장 여러 턴이 동시에, 뒤섞인 순서로 와도 아무것도 실행되지 않는다."""
    core, trip, proposal, observed = world(asking=True)
    install(FakeClient(ok(risky, certainty="clear")))
    turns = [new_turn(core, TEXT[i], observed) for i in reversed(ASKING_ITEMS)]

    async def together():
        await asyncio.gather(*(Pipeline(core, m2=lambda: NluM2()).run(t) for t in turns))

    asyncio.run(together())
    assert unchanged(core, trip, proposal), snapshot(core, trip, proposal)


# --- 대조군: 같은 세계에서 규칙의 닫힌 말은 실행된다 ------------------------------------------------------


def test_control_rule_yes_approves_in_the_same_world():
    core, trip, proposal, observed = world(asking=True)
    install(FakeClient(ok(I.UNKNOWN, certainty="unsure")))
    run(core, NluM2(), "응", observed)
    assert core.store.get_proposal(proposal.id).status == "approved"


def test_control_rule_depart_runs_in_the_same_world():
    core, trip, _, observed = world(asking=False)
    fake = FakeClient(ok(I.UNKNOWN, certainty="unsure"))
    install(fake)
    run(core, NluM2(), "출발해", observed)
    assert snapshot(core, trip, None)[2] == 1 and fake.calls == []  # 규칙이 읽었다(LLM 부르지 않음)


def test_control_rule_end_runs_in_the_same_world():
    core, trip, _, observed = world(asking=False)
    install(FakeClient(ok(I.UNKNOWN, certainty="unsure")))
    run(core, NluM2(), "여행 끝내줘", observed)
    assert snapshot(core, trip, None)[0] != "active"
