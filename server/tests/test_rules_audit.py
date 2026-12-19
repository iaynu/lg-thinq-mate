"""규칙 층 동작 검사(docs/iaynu/rules-audit.md). 서버 코드는 바꾸지 않고 지금 동작을 고정한다.

1. 층별 의도 표: understand()가 보는 순서대로 각 층의 대표 문구가 그 층의 의도(source=rule)로 나온다.
2. 부정 불변식: 승인·확정·종료가 되는 말에 부정 조각("안", "말고", "아니", "하지 마" 등)을 끼워 넣으면 어떤 문맥
   (승인 질문, 질문 없이 열린 변경안 1개, 근처 제안, 모드 확인 질문, 아무것도 없음)에서도 approve·end_trip·answer{end}가
   나오지 않는다. LLM은 꺼진 상태(키 없음)라 규칙 층만 본다.
3. 목적지 준비 질문의 거절 끝말: 발견 1(docs/iaynu/rules-audit.md)을 고친 뒤 고정한다.
"""

import asyncio

import pytest

import schemas as s
from nlu.understand import MAX_RULE_TEXT_LEN, understand

I = s.IntentType
APPROVE_Q = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
MODE_Q = s.PendingQuestion(question_id="mode_switch:t", kind="mode_switch", target_id="t")
DEST_Q = s.PendingQuestion(question_id="prep:t:destination", kind="destination")
ARRIVE_Q = s.PendingQuestion(question_id="prep:t:arrive_by", kind="condition_value", condition_key="arrive_by")
MOOD_Q = s.PendingQuestion(question_id="prep:t:mood", kind="condition_value", condition_key="mood",
                           choices=[s.QuestionChoice(value=v, label=v) for v in ("relaxed", "food", "culture", "skip")])
PLACE_Q = s.PendingQuestion(question_id="place_confirm:x", kind="place_confirm")
USER = [s.ProposalSummary(id="p1", trigger="user", reason="r")]
NEARBY = [s.ProposalSummary(id="p1", trigger="nearby", reason="r")]


def ctx(**kw):
    return s.UnderstandContext(session_id="s", trip_id="t", **kw)


CONTEXTS = {
    "승인 질문": ctx(pending_question=APPROVE_Q, open_proposals=USER),
    "질문 없이 열린 변경안 1개": ctx(open_proposals=USER),
    "근처 제안 승인 질문": ctx(pending_question=APPROVE_Q, open_proposals=NEARBY),
    "근처 제안(질문 없음)": ctx(open_proposals=NEARBY),
    "모드 확인 질문": ctx(pending_question=MODE_Q),
    "아무것도 없음": ctx(),
}


@pytest.fixture(scope="module", autouse=True)
def one_event_loop():
    """이 파일은 understand를 수천 번 부른다. 부를 때마다 asyncio.run으로 새 이벤트 루프를 만들면 Windows에서 루프마다
    socketpair를 새로 맺는데, 여러 시험 프로세스가 동시에 돌 때 그 accept()에서 멈춘 적이 있다(전체 실행 69%).
    루프 하나를 이 파일 끝까지 같이 쓴다. 시험마다 부르는 understand와 결과는 같다."""
    global _RUNNER
    with asyncio.Runner() as runner:
        _RUNNER = runner
        yield
    _RUNNER = None


_RUNNER = None


def run(text, context):
    return _RUNNER.run(understand(text, context))


# --- 1. 층별 의도 표 ------------------------------------------------------------------------------
# (층, 문구, 문맥, 의도, 슬롯 일부). 순서는 understand()가 보는 순서다.
LAYERS = [
    ("edits(⑦ 닫힌 문구)", "방문 순서 바꿔줘", ctx(pending_question=APPROVE_Q, open_proposals=USER), I.EDIT_PLAN, {"op": "reorder"}),
    ("edits(⑦ 닫힌 문구)", "가는 길에 한 곳 들르자", ctx(open_proposals=USER), I.EDIT_PLAN, {"op": "add_stop"}),
    ("CONTROLS", "여행 모드", ctx(), I.START_TRAVEL, {}),
    ("CONTROLS", "여행 끝내줘", ctx(), I.END_TRIP, {}),
    ("screen_actions(⑥)", "지도 보여줘", ctx(), I.UI_ACTION, {"action": "show_map"}),
    ("drive(⑧)", "다음 목적지로 가자", ctx(), I.DEPART, {}),
    ("drive(⑧)", "들렀다 가자", ctx(open_proposals=NEARBY), I.APPROVE, {"proposal_id": "p1"}),
    ("drive(⑧)", "다음에 갈게", ctx(open_proposals=NEARBY), I.REJECT, {"proposal_id": "p1"}),
    ("모드 확인 답", "유지해", ctx(pending_question=MODE_Q), I.ANSWER, {"value": "keep"}),
    ("모드 확인 답", "끝내줘", ctx(pending_question=MODE_Q), I.ANSWER, {"value": "end"}),
    ("질문 종류별 답(시각)", "3시까지", ctx(pending_question=ARRIVE_Q), I.SET_CONDITION, {}),
    ("질문 종류별 답(분위기)", "맛집", ctx(pending_question=MOOD_Q), I.ANSWER, {"value": "food"}),
    ("질문 종류별 답(장소 확인)", "맞아", ctx(pending_question=PLACE_Q), I.ANSWER, {"value": "yes"}),
    ("고정 짧은 답", "응", ctx(pending_question=APPROVE_Q, open_proposals=USER), I.APPROVE, {"proposal_id": "p1"}),
    ("고정 짧은 답", "아니", ctx(pending_question=APPROVE_Q, open_proposals=USER), I.REJECT, {"proposal_id": "p1"}),
    ("고정 짧은 답", "보류", ctx(pending_question=APPROVE_Q, open_proposals=USER), I.HOLD, {"proposal_id": "p1"}),
    ("번호 선택", "2번", ctx(candidate_ids=["c1", "c2"]), I.SELECT_CANDIDATE, {"ranks": [2]}),
    ("짧은 답 조합", "네 그걸로 할게요", ctx(pending_question=APPROVE_Q, open_proposals=USER), I.APPROVE, {}),
    ("일상 모드 말", "일상 모드로 다시 돌아가자", ctx(), I.SET_MODE, {"mode": "daily"}),
    ("처음으로 되돌리기", "처음 코스로 돌려줘", ctx(), I.REVERT, {"which": "first"}),
    ("비 조건", "비 와도 괜찮아", ctx(), I.SET_CONDITION, {}),
    ("추천 요청(질문 없을 때)", "추천해 줘", ctx(), I.RECOMMEND, {}),
    ("목적지 답(준비 질문)", "양평", ctx(pending_question=DEST_Q), I.SET_DESTINATION, {"place": "양평"}),
    ("목적지 답(준비 질문)", "정해진 곳 없어", ctx(pending_question=DEST_Q), I.ANSWER, {"value": "none"}),
    ("시각 말", "여섯 시까지 돌아올게", ctx(), I.SET_CONDITION, {}),
]


@pytest.mark.parametrize("layer, text, context, intent, slots", LAYERS, ids=[f"{r[0]}:{r[1]}" for r in LAYERS])
def test_each_layer_gives_its_intent(layer, text, context, intent, slots):
    got = run(text, context)
    assert (got.type, got.source) == (intent, "rule"), layer
    assert slots.items() <= got.slots.items(), layer


def test_long_text_skips_every_rule_layer():
    """닫힌 문구 길이를 훨씬 넘는 말은 규칙 층을 모두 건너뛴다(LLM이 꺼져 있으면 되묻기)."""
    got = run("응 " * (MAX_RULE_TEXT_LEN // 2 + 1), CONTEXTS["승인 질문"])
    assert got.type == I.UNKNOWN and got.source != "rule"


def test_bare_yes_without_a_question_is_a_target_less_decision():
    """질문 없이 열린 변경안이 있으면 "응"은 대상 없는 approve다(M2). 승인할지는 M6 게이트가 본 변경안(observed)으로
    정한다(app/approval.py). 규칙 층 혼자서 승인을 확정하지 않는다는 표시로 proposal_id를 싣지 않는다."""
    got = run("응", CONTEXTS["질문 없이 열린 변경안 1개"])
    assert got.type == I.APPROVE and "proposal_id" not in got.slots


# --- 2. 부정 불변식 -------------------------------------------------------------------------------
# 그대로 말하면 승인·확정·종료가 되는 말. 아래 부정 조각을 앞·뒤·사이에 끼워 본다.
DANGEROUS_BASES = ["응", "네", "좋아", "그래", "확정해", "승인해", "그걸로 해", "그걸로 확정해", "이 코스로 가자",
                   "네 그걸로 할게요", "좋아 그 코스로 가자", "그대로 진행해", "그렇게 해줘", "오케이 승인", "확정", "승인",
                   "진행해", "응 바꿔 줘", "그걸로 바꿔 줘", "들렀다 가자", "들렀다 갈게", "여행 끝내줘", "끝내", "종료해"]
PREFIX = ["안 ", "아니 ", "아니야 ", "말고 ", "싫어 ", "그거 말고 ", "절대 ", "아직 "]
SUFFIX = [" 말고", " 안 해", " 하지 마", " 하지 말아줘", " 아니야", " 싫어", " 안 할래", " 마", " 말자", "지 마", " 아냐",
          " 아니고", " 못 하겠어", " 안돼", "는 아니고", " 안 할게", " 하면 안 돼", " 하지 말고 다시"]
INFIX = ["안", "못", "말고", "아니"]
MIXED = ["응 아니", "네 아니요", "좋아 아니 싫어", "응 근데 아니", "아 아니 확정은 말고", "확정하지 마", "확정 말고 보류",
         "승인하지 말아줘", "진행하지 마", "그걸로 하지 마", "들렀다 가지 말자", "들르지 말고 가자", "여행 끝내지 마",
         "여행 끝내면 안 돼", "끝내지 마", "아니 끝내지 마", "응 아니 잠깐", "네네 아니", "확정은 안 해", "승인 안 할래",
         "아니 그걸로 해", "안 그래", "안 좋아", "그래 안 해", "좋아 말고", "오케이 아냐", "확정 아님", "노 확정",
         "그거 아니야", "이 코스 아니야", "아니 이 코스로 가자", "들렀다 가자 아니", "아니 들렀다 가자", "여행 안 끝내",
         "종료 안 해", "끝내 말고", "아니야 끝내", "아니아니 확정해"]


def negated(base):
    out = [p + base for p in PREFIX] + [base + x for x in SUFFIX]
    words = base.split()
    for i in range(1, len(words) + 1):
        out.extend(" ".join(words[:i] + [w] + words[i:]) for w in INFIX)
    out.append(" ".join(words[:-1] + ["안" + words[-1]]))
    return out


def dangerous(intent):
    return intent.type in (I.APPROVE, I.END_TRIP) or (intent.type == I.ANSWER and intent.slots.get("value") == "end")


@pytest.mark.parametrize("base", DANGEROUS_BASES)
def test_the_base_phrase_is_dangerous_somewhere(base):
    """검사가 헛돌지 않는다: 부정 없는 말은 어느 문맥에서는 승인·종료가 된다."""
    assert any(dangerous(run(base, c)) for c in CONTEXTS.values())


@pytest.mark.parametrize("base", DANGEROUS_BASES)
def test_negation_never_approves_or_ends(base):
    found = [(text, name, run(text, c).type.value) for text in negated(base) for name, c in CONTEXTS.items()
             if dangerous(run(text, c))]
    assert found == []


@pytest.mark.parametrize("text", MIXED)
def test_mixed_and_negated_answers_never_approve_or_end(text):
    assert [name for name, c in CONTEXTS.items() if dangerous(run(text, c))] == []


@pytest.mark.parametrize("text, context, intent", [
    ("1번 말고", ctx(candidate_ids=["c1", "c2", "c3"]), I.SELECT_CANDIDATE),
    ("1번 말고 2번", ctx(candidate_ids=["c1", "c2", "c3"]), I.SELECT_CANDIDATE),
    ("1번 안 할래", ctx(candidate_ids=["c1", "c2", "c3"]), I.SELECT_CANDIDATE),
    ("두 번째는 안 돼", ctx(candidate_ids=["c1", "c2", "c3"]), I.SELECT_CANDIDATE),
    ("순서 바꾸지 마", ctx(open_proposals=USER), I.EDIT_PLAN),
    ("아니 순서 바꿔줘", ctx(open_proposals=USER), I.EDIT_PLAN),
    ("가는 길에 한 곳 들르지 말자", ctx(open_proposals=USER), I.EDIT_PLAN),
    ("양평 말고", ctx(pending_question=DEST_Q), I.SET_DESTINATION),
    ("양평 안 갈래", ctx(pending_question=DEST_Q), I.SET_DESTINATION),
    ("양평 가기 싫어", ctx(pending_question=DEST_Q), I.SET_DESTINATION),
])
def test_negation_does_not_select_edit_or_set_a_destination(text, context, intent):
    """승인이 아니어도 상태를 바꾸는 규칙(번호 선택→초안, 고치기→새 초안, 목적지 저장)은 부정이 끼면 맞지 않는다."""
    assert run(text, context).type != intent


# --- 3. 목적지 준비 질문의 거절 끝말(docs/iaynu/rules-audit.md 발견 1) ------------------------------------


@pytest.mark.parametrize("text", ["양평 가지 마", "양평 가지 말자", "양평 빼고", "양평은 됐어", "양평 별로", "양평 말자",
                                  "양평 패스", "양평 제외", "양평 됐고", "양평 가지마", "양평 가지말자", "양평은 빼줘",
                                  "양평 말아줘", "양평은 제외해", "양평은 별로"])
def test_refused_destination_is_not_set(text):
    assert run(text, ctx(pending_question=DEST_Q)).type != I.SET_DESTINATION


@pytest.mark.parametrize("text, place", [("마산", "마산"), ("마산으로 가자", "마산"), ("마포로 가요", "마포"),
                                         ("패스트파이브", "패스트파이브"), ("별마당 도서관", "별마당 도서관"),
                                         ("빼빼로 공장", "빼빼로 공장"), ("양평 두물머리요", "양평 두물머리")])
def test_names_that_contain_refusal_syllables_still_set_the_destination(text, place):
    got = run(text, ctx(pending_question=DEST_Q))
    assert (got.type, got.slots.get("place")) == (I.SET_DESTINATION, place)
