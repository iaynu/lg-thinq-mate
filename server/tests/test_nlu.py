"""M2 규칙 계층: 닫힌 목록과 발화 전체가 일치할 때만 규칙으로 처리한다."""

import asyncio
import json
import os
from pathlib import Path

import pytest

import schemas as s
from nlu import TEMPLATE_IDS, render, understand
from nlu.normalize import normalize
from nlu.understand import understand_rules

APPROVE_Q = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="pr-1")
MORE_Q = s.PendingQuestion(question_id="q", kind="more_candidates")
OTHER_Q = s.PendingQuestion(question_id="q", kind="memory_scope")


def ctx(pending=None, candidates=0):
    return s.UnderstandContext(
        session_id="s1", pending_question=pending, candidate_ids=["c%d" % i for i in range(candidates)]
    )


def run(text, context=None):
    return asyncio.run(understand(text, context or ctx()))


def test_normalize_ignores_punctuation_and_spacing():
    assert normalize("  응,  그렇게 해! ") == normalize("응 그렇게 해") == "응그렇게해"
    assert normalize("여행 모드…켜줘?") == "여행모드켜줘"


# --- 같은 문장 "응 그렇게 해"가 직전 질문에 따라 달라진다 ------------------------------

def test_same_sentence_three_cases():
    text = "응 그렇게 해"
    approve = run(text, ctx(APPROVE_Q))
    assert (approve.type, approve.slots, approve.source, approve.confidence) == (
        s.IntentType.APPROVE, {"proposal_id": "pr-1"}, "rule", 1.0)
    more = run(text, ctx(MORE_Q))
    assert (more.type, more.slots, more.source) == (s.IntentType.MORE_DETAILS, {"what": "rest"}, "rule")
    none = run(text, ctx())
    assert none.type == s.IntentType.UNKNOWN and none.needs_clarification
    assert none.clarify_question_id == "clarify.no_question"


@pytest.mark.parametrize("text,expected", [
    ("응", s.IntentType.APPROVE), ("네", s.IntentType.APPROVE), ("좋아", s.IntentType.APPROVE),
    ("그걸로 해", s.IntentType.APPROVE), ("아니", s.IntentType.REJECT), ("됐어", s.IntentType.REJECT),
    ("나중에", s.IntentType.HOLD),
])
def test_short_answers_on_approve_question(text, expected):
    assert run(text, ctx(APPROVE_Q)).type == expected


def test_answers_without_proposal_id_have_no_slot():
    pq = s.PendingQuestion(question_id="q", kind="approve_proposal")
    assert run("응", ctx(pq)).slots == {}


@pytest.mark.parametrize("pending", [MORE_Q, OTHER_Q])
def test_no_or_hold_on_other_questions_asks_again(pending):
    for text in ("아니", "나중에"):
        intent = run(text, ctx(pending))
        assert intent.type == s.IntentType.UNKNOWN and intent.needs_clarification and intent.source == "rule"


def test_other_question_kind_never_approves():
    assert run("응", ctx(OTHER_Q)).type == s.IntentType.UNKNOWN


# --- 남는 말이 있으면 규칙이 아니다 --------------------------------------------------

@pytest.mark.parametrize("text", [
    "응 그렇게 해 그리고 카페도 넣어줘",
    "아니 카페 말고 전시로",
    "여행 모드 켜줘 그리고 추천해줘",
    "추천 그만이야 정말로",
    "2번이랑 3번",
    "두 번째 거 말고 세 번째",
    "나중에 생각해 보고 알려줄게 근데 날씨는 어때",
    "",
    "   ",
    "?!",
])
def test_leftover_words_are_not_rules(text):
    for context in (ctx(APPROVE_Q, 3), ctx(None, 3)):
        assert understand_rules(text, context) is None
        intent = run(text, context)
        assert intent.type == s.IntentType.UNKNOWN
        assert intent.source == "fallback" and intent.confidence == 0.0 and intent.needs_clarification


def test_no_partial_match():
    for text in ("여행", "모드", "추천", "그렇게", "첫 번째 두 번째"):
        assert understand_rules(text, ctx(APPROVE_Q, 3)) is None


# --- 번호 선택 ---------------------------------------------------------------------

@pytest.mark.parametrize("text,ranks", [
    ("2번", [2]), ("두 번째 거로 해줘", [2]), ("세 번째 곳 골라", [3]), ("첫 번째가 좋아", [1]),
    ("두 번째로 코스 짜줘", [2]), ("2번!", [2]),
])
def test_select_candidate(text, ranks):
    intent = run(text, ctx(None, 3))
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.SELECT_CANDIDATE, {"ranks": ranks}, "rule")


def test_select_needs_candidates_in_range():
    none = run("2번", ctx(None, 0))
    assert none.type == s.IntentType.UNKNOWN and none.clarify_question_id == "clarify.no_candidates"
    out = run("5번", ctx(None, 3))
    assert out.type == s.IntentType.UNKNOWN and out.clarify_question_id == "clarify.rank_out_of_range"


# --- 제어 --------------------------------------------------------------------------

@pytest.mark.parametrize("text,type_,slots", [
    ("여행 모드", s.IntentType.START_TRAVEL, {}),
    ("추천 그만", s.IntentType.STOP_SUGGESTIONS, {}),
    ("아까 코스로", s.IntentType.REVERT, {"which": "previous"}),
    ("처음 짠 코스로 바꿔", s.IntentType.REVERT, {"which": "first"}),
    ("나머지도 들려줘", s.IntentType.MORE_DETAILS, {"what": "rest"}),
    ("더 자세히 말해줘", s.IntentType.MORE_DETAILS, {"what": "detail"}),
    ("여행 끝내줘", s.IntentType.END_TRIP, {}),
])
def test_controls_ignore_pending_question(text, type_, slots):
    for context in (ctx(), ctx(APPROVE_Q, 2)):
        intent = run(text, context)
        assert (intent.type, intent.slots, intent.source, intent.confidence) == (type_, slots, "rule", 1.0)


# --- 골든셋 ------------------------------------------------------------------------

RULE_TYPES = {
    "start_travel", "stop_suggestions", "revert", "more_details", "end_trip",
    "approve", "reject", "hold", "select_candidate",
}


def golden():
    path = os.environ.get("GOLDEN_PATH") or str(
        Path(__file__).resolve().parents[2] / "fixtures" / "utterances" / "golden_v0.json")
    if not Path(path).is_file():
        pytest.skip("골든셋 없음: " + path)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_golden_rule_matches_agree_with_expected_type():
    """규칙이 맞춘 발화는 모두 기대 의도와 같다(틀린 규칙 없음). 슬롯 이름은 골든셋이 잠정이라 의도만 비교한다."""
    full = ctx(APPROVE_Q, 5)
    wrong = []
    for item in golden():
        intent = understand_rules(item["text"], full)
        if intent is not None and intent.type.value != item["expected"]["type"]:
            wrong.append((item["text"], item["expected"]["type"], intent.type.value))
    assert wrong == []


def test_golden_short_utterances_covered():
    """규칙 의도의 짧은 발화(남는 말 없는 고정 문구)는 모두 규칙으로 처리된다."""
    full = ctx(APPROVE_Q, 5)
    uncovered = [
        item["text"] for item in golden()
        if item["expected"]["type"] in RULE_TYPES and understand_rules(item["text"], full) is None
    ]
    # 정정형(replaces)은 남는 말이 있는 발화라 규칙 대상이 아니다.
    assert uncovered == ["그 다음 거 말고 마지막 거"]


def test_golden_non_rule_types_are_not_rule_matched():
    full = ctx(APPROVE_Q, 5)
    for item in golden():
        if item["expected"]["type"] not in RULE_TYPES:
            assert understand_rules(item["text"], full) is None, item["text"]


# --- 응답 템플릿 -------------------------------------------------------------------

def test_render_returns_nonempty_str_for_all_templates():
    for template_id in TEMPLATE_IDS:
        text = render(template_id, {"rank": 2, "first": "A", "second": "B"})
        assert isinstance(text, str) and text and "{" not in text


def test_render_covers_pipeline_templates():
    from app.pipeline import TEMPLATE_IDS as PIPELINE_IDS

    assert set(PIPELINE_IDS) <= set(TEMPLATE_IDS)


def test_render_inserts_given_values_only():
    assert render("ack.selected", {"rank": 3}) == "3번으로 할게요."
    with pytest.raises(ValueError):
        render("ack.selected", {})
    with pytest.raises(KeyError):
        render("nope", {})


def test_every_unknown_clarify_id_has_a_template():
    for text, context in (("응", ctx()), ("2번", ctx()), ("5번", ctx(None, 1)), ("아니", ctx(MORE_Q))):
        assert run(text, context).clarify_question_id in TEMPLATE_IDS
    assert run("몰라 뭐라는지").clarify_question_id in TEMPLATE_IDS


# --- 파이프라인 주입(app/*을 바꾸지 않는다) ------------------------------------------------

def test_nlu_injected_into_pipeline_ends_with_normal_sentence():
    """직전 질문이 approve_proposal일 때 "응 그렇게 해"는 규칙으로 approve가 되고, 화면이 본 변경안과 같으면
    승인 게이트를 지난다. render가 str을 돌려주므로 render_invalid 폴백 없이 정상 문장으로 끝난다."""
    import nlu
    from app.pipeline import Pipeline, Plan
    from gate_helpers import fresh_core, plan

    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    question = APPROVE_Q.model_copy(update={"proposal_id": proposal.id})

    def make_turn(turn_id, text):
        body = s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                            text=text, barge_in=False, observed=s.Observed(proposal_id=proposal.id))
        core.create_turn(body)

    # 1턴: 승인 질문을 한다(질문은 파이프라인이 Plan.pending_question으로 붙인다)
    ask = Plan("ask.approve_proposal", pending_question=question)
    make_turn("a", "여행 모드")
    asyncio.run(Pipeline(core, m2=lambda: nlu, route=lambda intent, ctx: ask).run("a"))
    first = core.bus.history("s")[-1].data
    assert first.state == "speaking" and first.reply.text == "이대로 확정할까요?"
    assert first.reply.pending_question.proposal_id == proposal.id

    # 2턴: 같은 문장이 그 질문에 묶여 approve가 되고 승인된다
    make_turn("b", "응 그렇게 해")
    asyncio.run(Pipeline(core, m2=lambda: nlu).run("b"))
    last = core.bus.history("s")[-1].data
    assert last.state == "speaking"
    assert last.reply.template_id == "ack.approved" and last.reply.text == "알겠어요, 그렇게 진행할게요."
    assert core.store.get_proposal(proposal.id).status == "approved"
    [_, metric] = [e for e in core.metrics.all() if e.type == "turn_completed"]
    assert metric.payload["intent_type"] == "approve"
    assert metric.payload["understand_source"] == "rule"
    assert metric.payload["outcome"] == "spoken"  # fallback(render_invalid 등)이 아니다


@pytest.mark.parametrize("text,mode", [
    ("일상 모드로 바꿔줘", "daily"), ("일상 모드", "daily"), ("케어 모드", "care"), ("케어 모드로 바꿔줘", "care"),
    ("여행 모드 꺼줘", "daily"),
])
def test_set_mode_rules(text, mode):
    intent = run(text)
    assert intent.type == s.IntentType.SET_MODE and intent.slots == {"mode": mode}
    assert intent.source == "rule" and intent.confidence == 1.0


def test_travel_mode_off_is_not_end_trip_and_end_trip_phrases_are_unchanged():
    assert run("여행 모드 꺼줘").type != s.IntentType.END_TRIP
    assert run("여행 끝내줘").type == s.IntentType.END_TRIP
    assert run("여행 모드로").type == s.IntentType.START_TRAVEL


@pytest.mark.parametrize("text", ["이제 집에 갈게", "이제 집에 갈게요", "오늘은 여기까지 하자", "오늘은 여기까지 하자요"])
def test_ambiguous_leaving_phrases_are_not_end_trip_rules(text):
    """종료 확신이 낮은 말은 규칙으로 여행을 끝내지 않는다(되묻기로 간다)."""
    assert run(text).type != s.IntentType.END_TRIP


def test_mode_rules_need_the_whole_sentence():
    """전체 일치 규칙을 지킨다: 남는 말이 있으면 규칙이 아니다."""
    for text in ("케어 모드로 바꾸고 추천해줘", "일상 모드 말고 여행 모드 꺼줘 제발"):
        assert run(text).source != "rule"
