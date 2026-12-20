"""말 이해 ③: 물음표 승인 제외, 정규화 확장(시각 숫자·높임 끝맺음), LLM 거절 기준 0.9.

승인 게이트(app/approval.py)·schemas·contracts는 건드리지 않는다. 규칙 NLU와 신뢰도 기준만 본다.
"""

import json
from pathlib import Path

import pytest

import schemas as s
from app.pipeline import MIN_CONFIDENCE_CHANGE, MIN_CONFIDENCE_REJECT, min_confidence
from nlu import rules
from nlu.normalize import flex_variants, variants
from nlu.understand import _combined_reply, _understand_rules, understand_rules
from test_nlu import golden_ctx

I = s.IntentType
APPROVE_Q = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="pr-1")
ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "utterances"


def ctx(pending=APPROVE_Q):
    return s.UnderstandContext(session_id="s1", pending_question=pending)


# --- 1) 물음표로 끝나는 말은 승인이 아니다 --------------------------------------------------------------------

QUESTION_FORMS = [
    "우산 챙겼어요 이대로 가요?", "우산 챙겼어. 이대로 가자?", "이대로 가요?", "이대로 갈까요?", "이 코스로 출발해?",
    "이 코스로 출발해줘?", "이 코스로 가줘?", "그대로 해줘?", "그걸로 해?", "응?", "그래요?", "좋아요?", "네?", "승인해?",
    "확정해?", "오케이?", "그렇게 해?", "좋아? 그 코스로 가자", "응？",
]


@pytest.mark.parametrize("text", QUESTION_FORMS)
@pytest.mark.parametrize("pending", [APPROVE_Q, None])
def test_question_is_never_an_approval_by_rule(text, pending):
    result = understand_rules(text, ctx(pending))
    assert result is None or result.type != I.APPROVE
    reply = _combined_reply(text, ctx(pending))
    assert reply != "yes"


def test_every_closed_approval_phrase_loses_approval_with_a_question_mark():
    closed = sorted(rules.YES | rules.APPROVE_COURSE)
    assert len(closed) >= 30
    for phrase in closed:
        for pending in (APPROVE_Q, None):
            result = understand_rules(phrase + "?", ctx(pending))
            assert result is None or result.type != I.APPROVE, phrase


def test_same_phrase_without_question_mark_still_approves():
    for text in ("응", "승인해", "그걸로 해줘", "이 코스로 출발해줘"):
        result = understand_rules(text, ctx())
        assert result is not None and result.type == I.APPROVE, text


def _golden_items():
    items = []
    for name in ("golden_v0.json", "holdout_v2.json"):
        path = ROOT / name
        if path.is_file():
            items += json.loads(path.read_text(encoding="utf-8"))
    return items


def test_golden_question_utterances_still_agree():
    """골든·holdout v2에서 물음표로 끝나는 말이 승인으로 읽히거나 기대가 승인인 것은 없다(깨지는 목록: 없음)."""
    asked = [it for it in _golden_items() if it["text"].rstrip().endswith(("?", "？"))]
    assert asked
    broken = []
    for it in asked:
        result = understand_rules(it["text"], golden_ctx(it))
        if it["expected"]["type"] == "approve" or (result is not None and result.type == I.APPROVE):
            broken.append(it["id"])
    assert broken == []


# --- 2) 정규화 확장 ---------------------------------------------------------------------------------------------


def test_flex_variants_only_add_to_variants():
    for text in ("케어 모드로 전환하세요", "두 시에 출발", "추천 그만하세요", "응"):
        base = variants(text)
        assert not set(base) & set(flex_variants(text))


@pytest.mark.parametrize("text,expected", [
    ("오후 두 시에 가요", "오후2시에가요"),
    ("오후 두시에", "오후2시에"),
    ("세시 반에 도착", "3시반에도착"),
    ("열두 시", "12시"),
    ("열한시에 출발", "11시에출발"),
    ("오후 2시에 가요", "오후두시에가요"),
    ("11시에 가요", "열한시에가요"),
    ("12시", "열두시"),
])
def test_hour_numbers_both_ways(text, expected):
    assert expected in flex_variants(text) or expected in [v[:-1] for v in flex_variants(text)]


@pytest.mark.parametrize("text", ["두 시간 걸려요", "세시간 쉬어요", "네 시간", "한 시간 반", "10시간"])
def test_durations_are_not_hours(text):
    assert not any(v.startswith(("1시", "2시", "3시", "4시", "10시")) for v in flex_variants(text))


@pytest.mark.parametrize("text,old,new", [
    ("케어 모드로 전환하세요", "케어모드로전환하세요", "케어모드로전환해"),
    ("추천 그만하세요", "추천그만하세요", "추천그만해"),
    ("케어 모드 시작합니다", "케어모드시작합니다", "케어모드시작해"),
    ("추천 그만해 주세요", "추천그만해주세요", "추천그만해줘"),
    ("모드 전환합시다", "모드전환합시다", "모드전환하자"),
])
def test_polite_endings_fold_to_plain(text, old, new):
    assert old in variants(text)
    assert new in flex_variants(text)


@pytest.mark.parametrize("text,type_", [
    ("케어 모드로 전환하세요", I.SET_MODE),
    ("돌봄 모드 시작합니다", I.SET_MODE),
    ("콘텐츠 모드 시작하세요", I.SET_MODE),
])
def test_new_polite_phrases_reach_the_same_rule(text, type_):
    result = understand_rules(text, ctx(None))
    assert result is not None and result.type == type_ and result.confidence == 1.0


def test_flex_never_creates_approve_end_or_depart():
    for text in ("승인합니다", "승인하세요", "확정합니다", "진행하세요", "이 코스로 출발하세요", "여행 끝내세요",
                 "나들이 종료합니다", "다음 목적지로 출발합니다", "이 코스로 출발합니다"):
        for pending in (APPROVE_Q, None):
            result = understand_rules(text, ctx(pending))
            assert result is None or result.type not in (I.APPROVE, I.END_TRIP, I.DEPART), text


def test_existing_rule_results_do_not_change():
    """닫힌 문구로 이미 맞던 말은 확장 전과 같은 결과다. 골든·holdout v2 모두 비교한다."""
    changed = []
    for it in _golden_items():
        context = golden_ctx(it)
        text = it["text"]
        if len(text) > 100 or not variants(text)[0]:
            continue
        before = _understand_rules(text, context, variants(text))
        after = understand_rules(text, context)
        if before is not None and (after is None or after.model_dump() != before.model_dump()):
            if not (before.type == I.APPROVE and text.rstrip().endswith(("?", "？"))):
                changed.append(it["id"])
    assert changed == []


def test_flex_adds_no_new_rule_matches_on_golden_for_blocked_types():
    added = []
    for it in _golden_items():
        text = it["text"]
        if len(text) > 100 or not variants(text)[0]:
            continue
        context = golden_ctx(it)
        if _understand_rules(text, context, variants(text)) is not None:
            continue
        after = understand_rules(text, context)
        if after is not None and (after.type in (I.APPROVE, I.END_TRIP, I.DEPART)):
            added.append(it["id"])
    assert added == []


def test_place_aliases_already_reach_rule_matching():
    """별칭은 nlu/place_names.py가 규칙 입력(이름 고르기)에 이미 쓴다. 정규화 확장은 그 표를 그대로 둔다."""
    from nlu import place_names
    assert place_names.ALIASES
    name, aliases = next((n, a) for n, a in place_names.ALIASES.items() if a)
    keys = place_names.match_keys(name)
    assert all(place_names.normalize(a) in keys for a in aliases)


# --- 3) LLM 거절 기준 0.9 ---------------------------------------------------------------------------------------


def test_reject_threshold_is_one_constant_and_only_reject_moves():
    assert MIN_CONFIDENCE_REJECT == 0.9
    assert min_confidence(I.REJECT) == MIN_CONFIDENCE_REJECT
    assert min_confidence(I.HOLD) == MIN_CONFIDENCE_CHANGE == 0.7  # 보류는 그대로
    assert min_confidence(I.SET_CONDITION) == 0.7 and min_confidence(I.APPROVE) == 0.9


def test_llm_clear_reject_asks_again_and_keeps_the_question():
    from test_pipeline_approve import CLARIFY_DECISION, FixedM2, ask, intent, say, seen, status, world
    core, trip, [p] = world()
    question = ask(core, p.id)
    llm_clear = intent(I.REJECT, 0.8, "llm")  # LLM clear의 서버 확신도
    reply = say(core, FixedM2(llm_clear), observed=seen(p)).reply
    assert reply.template_id == CLARIFY_DECISION and reply.pending_question == question
    assert status(core, p) == "open"


def test_rule_reject_and_llm_hold_are_unchanged():
    from test_pipeline_approve import FixedM2, ask, intent, say, seen, status, world
    core, trip, [p] = world()
    ask(core, p.id)
    assert say(core, FixedM2(intent(I.REJECT, 1.0, "rule")), observed=seen(p)).reply.template_id == "ack.rejected"
    assert status(core, p) == "rejected"
    core, trip, [p] = world()
    ask(core, p.id)
    held = say(core, FixedM2(intent(I.HOLD, 0.8, "llm")), observed=seen(p)).reply
    assert held.template_id != "clarify.decision" and status(core, p) == "open"
