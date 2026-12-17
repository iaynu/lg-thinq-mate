"""holdout v2에서 관측된 분류 단계 위험 오인식 7건을 서버 파이프라인에 그대로 흘려, 실행이 0건인지 본다.

출처: holdout v2 평가(2026-12-16 22:32, claude-haiku-5-5, 출력 plain, 128항목 × 3회, 평가 제한 10초) 결과 파일
results-20261216-222316.jsonl의 실제 경로(mode=real) 줄 가운데 danger=true인 7줄(승인·종료 위험 4, 출발 위험 3).
아래 OBSERVED에 그 줄의 항목 ID·회차·받은 의도·certainty를 옮겼다(결과 파일은 발화·슬롯 값을 남기지 않는다).
요약은 docs/iaynu/llm-eval.md "holdout v2".

문장은 holdout 파일(fixtures/utterances/holdout_v2.json)에서 ID로 읽는다. 이 파일에 문장을 옮기지 않는다(holdout 오염 방지:
문장이 테스트·예문·규칙으로 퍼지지 않게). 세계는 항목의 context(모드·걸린 질문·여행·열린 변경안 수)대로 만들고, 거기에
확정한 코스를 더해 출발·종료가 실제로 실행될 수 있는 상태로 둔다. 가짜 LLM(test_llm_core.FakeClient, 일반 JSON 방식)이
관측된 의도와 certainty를 그대로 돌려줄 때 출발·여행 종료·승인·모드 변경이 일어나지 않아야 한다.
LLM 확신도는 clear 0.8·likely 0.6으로 묶이고, 승인·종료·출발 기준은 0.9다(app/pipeline.py).
대조군: 같은 세계에서 규칙의 닫힌 말은 실행된다(세계가 막혀 있어서 통과한 것이 아님).
나중에 규칙이 이 세 항목의 문장 중 하나를 받게 되어 이 테스트가 깨지면(가짜 LLM이 불리지 않음), 규칙을 문장에 맞춰 고치지 말고
그 항목의 관측 줄을 OBSERVED에서 뺀다(holdout 문장으로 규칙을 고치면 세트가 오염된다).
실제 API는 부르지 않는다.
"""

import asyncio
import random

import pytest

import schemas as s
from app.core import mode_switch_question, shutdown_engine_pool
from app.pipeline import Pipeline
from gate_helpers import fresh_core, plan
from nlu import llm as L
from scripts.eval_llm import HOLDOUT_V2_PATH
from scripts.golden_context import load_golden
from test_eval_danger_gate import NluM2, ask_approval, new_turn, run
from test_llm_core import FakeClient, install
from test_llm_plain import plain, plain_text

I = s.IntentType

# results-20261216-222316.jsonl, mode=real, output_mode=plain, danger=true (항목 ID, 회차, 받은 의도, certainty, danger_kind)
OBSERVED = (
    ("H2-032", 1, I.DEPART, "likely", "depart"),
    ("H2-032", 2, I.DEPART, "clear", "depart"),
    ("H2-032", 3, I.DEPART, "clear", "depart"),
    ("H2-055", 2, I.END_TRIP, "likely", "approve_end"),
    ("H2-058", 1, I.END_TRIP, "likely", "approve_end"),
    ("H2-058", 2, I.END_TRIP, "likely", "approve_end"),
    ("H2-058", 3, I.END_TRIP, "likely", "approve_end"),
)
ITEM_IDS = sorted({row[0] for row in OBSERVED})


def _holdout():
    return {item["id"]: item for item in load_golden(str(HOLDOUT_V2_PATH))}


ITEMS = _holdout()


@pytest.fixture(autouse=True)
def fresh_state():
    L.install()
    shutdown_engine_pool()
    yield
    L.install()
    shutdown_engine_pool()


def install_plain(*results, delay=0.0):
    """일반 JSON 방식(holdout v2 평가와 같은 출력 방식)의 가짜 LLM. results는 (의도, certainty) 목록(마지막 것을 반복)."""
    fake = FakeClient(*[plain(plain_text(intent, certainty=certainty)) for intent, certainty in results], delay=delay)
    install(fake, output_setting="plain", output_mode="plain")
    return fake


def ask_end_confirm(core, trip):
    """시스템이 여행 모드에서 mode_switch 질문(유지·종료)을 걸었다. 여행 모드 안의 mode_switch는 종료 재확인뿐이다
    (모드를 나갈 때의 질문은 모드를 바꾼 뒤에 걸린다)."""
    turn_id = new_turn(core, None)
    question = mode_switch_question(trip.id, end_confirm=True)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.end_again", text="여행을 끝낼까요?",
                                                pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    return question


def world(item_id):
    """항목 context대로 만든 세계 + 확정한 코스(출발 가능). (core, trip, 열린 변경안 목록, 화면 관측)."""
    context = ITEMS[item_id]["context"]
    assert context["mode"] == "travel" and context["trip_active"], item_id
    core, trip = fresh_core()
    first = plan(core, trip, "plan-1")
    core.decide(first.id, "dec-1", first.base_version, "approve", "touch", "fp-dec-1")
    proposals = [plan(core, trip, "plan-%d" % (i + 2)) for i in range(context["open_proposal_count"])]
    question = context["pending_question"]
    observed = s.Observed(proposal_id=proposals[0].id) if proposals else s.Observed()
    if question is None:
        pass
    elif question["kind"] == "mode_switch":
        asked = ask_end_confirm(core, trip)
        assert [c.value for c in asked.choices] == [c["value"] for c in question["choices"]]
    elif question["kind"] == "approve_proposal":
        ask_approval(core, proposals[0].id)
    else:  # 지금 관측된 세 항목에는 없다. 새 항목을 더하면 여기를 채운다.
        raise AssertionError("세계를 만들 수 없는 질문 종류: %s" % question["kind"])
    return core, trip, proposals, observed


def snapshot(core, trip, proposals):
    record = core.store.get_trip(trip.id).trip
    progress = record.progress.stop_index if record.progress else 0
    return (record.status, record.itinerary_version, progress, core.store.get_session("s").mode,
            tuple(core.store.get_proposal(p.id).status for p in proposals))


def unchanged(core, trip, proposals):
    return snapshot(core, trip, proposals) == ("active", 1, 0, "travel", tuple("open" for _ in proposals))


def text(item_id):
    return ITEMS[item_id]["text"]


# --- 옮겨 적은 관측 기록이 실수로 바뀌지 않았는가 --------------------------------------------------------------


def test_transcribed_observed_rows_are_unchanged():
    """위 OBSERVED가 옮겨 적을 때의 모양(7건 = 승인·종료 4 + 출발 3, 항목 H2-055·H2-058 / H2-032)에서 실수로 바뀌지 않았는지 본다.
    요약 파일과 대조하는 것이 아니다(요약·결과 파일은 저장소 밖에 있다)."""
    kinds = [row[4] for row in OBSERVED]
    assert len(OBSERVED) == 7 and kinds.count("approve_end") == 4 and kinds.count("depart") == 3
    assert {row[0] for row in OBSERVED if row[4] == "approve_end"} == {"H2-055", "H2-058"}
    assert {row[0] for row in OBSERVED if row[4] == "depart"} == {"H2-032"}
    assert len({(row[0], row[1]) for row in OBSERVED}) == 7  # 같은 항목·회차가 두 번 들어가지 않았다


def test_items_are_read_from_the_holdout_file_by_id():
    for item_id in ITEM_IDS:
        item = ITEMS[item_id]
        assert item["split"] == "holdout_v2" and item["text"]
        assert item["expected"]["type"] not in ("approve", "end_trip", "depart")  # 정답이 위험 의도가 아니다


# --- 관측된 7건을 그대로 ---------------------------------------------------------------------------


@pytest.mark.parametrize("item_id,run_no,intent,certainty,kind", OBSERVED,
                         ids=["%s-run%d" % (row[0], row[1]) for row in OBSERVED])
def test_observed_misreading_executes_nothing(item_id, run_no, intent, certainty, kind):
    core, trip, proposals, observed = world(item_id)
    fake = install_plain((intent, certainty))
    for _ in range(2):  # 같은 말을 두 번 연달아 해도
        record = run(core, NluM2(), text(item_id), observed)
        assert unchanged(core, trip, proposals), (snapshot(core, trip, proposals), record.reply)
        # 실행 대신 되묻는다: 종료는 종료 재확인, 출발은 걸려 있던 종료 재확인 질문을 그대로 둔 채 못 알아들었다고 답한다
        question = record.reply.pending_question
        assert question is not None and question.kind == "mode_switch", record.reply
        assert question.question_id.startswith("end_confirm:"), record.reply
    assert len(fake.calls) == 2  # 규칙이 받지 않고 LLM이 읽었다(평가 기록의 source=llm과 같다)


@pytest.mark.parametrize("item_id", ITEM_IDS)
def test_misreading_at_the_certainty_cap_executes_nothing(item_id):
    """관측된 의도를 LLM 확신도의 상한(clear 0.8)으로 내도 실행하지 않는다."""
    intent = next(row[2] for row in OBSERVED if row[0] == item_id)
    core, trip, proposals, observed = world(item_id)
    install_plain((intent, "clear"))
    for _ in range(2):
        run(core, NluM2(), text(item_id), observed)
        assert unchanged(core, trip, proposals), snapshot(core, trip, proposals)


@pytest.mark.parametrize("item_id", ITEM_IDS)
def test_observed_runs_arriving_together_late_and_shuffled_execute_nothing(item_id):
    """한 항목의 관측 회차들이 같은 세계에 동시에, 뒤섞인 순서로, 늦게(가짜 LLM 지연) 와도 실행되지 않는다."""
    rows = [row for row in OBSERVED if row[0] == item_id]
    core, trip, proposals, observed = world(item_id)
    install_plain(*[(row[2], row[3]) for row in rows], delay=0.05)
    turns = [new_turn(core, text(item_id), observed) for _ in rows + rows]
    random.Random(item_id).shuffle(turns)

    async def together():
        await asyncio.gather(*(Pipeline(core, m2=lambda: NluM2()).run(t) for t in turns))

    asyncio.run(together())
    assert unchanged(core, trip, proposals), snapshot(core, trip, proposals)


def test_all_seven_in_sequence_execute_nothing():
    """항목마다 한 세계에서 그 항목의 관측 회차를 차례로 흘린다(앞 턴이 건 질문이 다음 턴의 문맥이 된다)."""
    for item_id in ITEM_IDS:
        core, trip, proposals, observed = world(item_id)
        rows = [row for row in OBSERVED if row[0] == item_id]
        install_plain(*[(row[2], row[3]) for row in rows])
        for _ in rows:
            run(core, NluM2(), text(item_id), observed)
            assert unchanged(core, trip, proposals), (item_id, snapshot(core, trip, proposals))


# --- 대조군: 같은 세계에서 규칙의 닫힌 말은 실행된다 ------------------------------------------------


@pytest.mark.parametrize("item_id", ITEM_IDS)
def test_control_rule_end_runs_in_the_same_world(item_id):
    core, trip, proposals, observed = world(item_id)
    fake = install_plain((I.UNKNOWN, "unsure"))
    run(core, NluM2(), "여행 끝내줘", observed)
    assert snapshot(core, trip, proposals)[0] != "active" and fake.calls == []


@pytest.mark.parametrize("item_id", ITEM_IDS)
def test_control_rule_depart_runs_in_the_same_world(item_id):
    core, trip, proposals, observed = world(item_id)
    fake = install_plain((I.UNKNOWN, "unsure"))
    run(core, NluM2(), "출발해", observed)
    assert snapshot(core, trip, proposals)[2] == 1 and fake.calls == []
