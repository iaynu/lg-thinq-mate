"""M2 짧은 답 조합: 발화 전체가 닫힌 목록의 조각으로 나뉠 때만 긍정·부정·보류로 읽는다."""

import asyncio
import json
import time

import pytest

import nlu
import schemas as s
from app.pipeline import Pipeline
from gate_helpers import fresh_core, plan
from nlu import llm, openai_client, rules, understand
from nlu.normalize import normalize
from nlu.replies import reply_kind

I = s.IntentType
APPROVE_Q = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="pr-1")


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv(openai_client.KEY_ENV, raising=False)


def run(text, pending=APPROVE_Q, open_ids=(), trigger="user"):
    proposals = [s.ProposalSummary(id=i, trigger=trigger, reason="r") for i in open_ids]
    return asyncio.run(understand(text, s.UnderstandContext(
        session_id="s", pending_question=pending, open_proposals=proposals)))


YES = [
    "좋아 그렇게 하자", "네 그걸로 할게요", "응 그걸로 하자", "네네 좋아요", "응응", "그래 그렇게 하자", "네 확정해 주세요",
    "좋아요, 확정할게요", "이 코스로 가자", "그 코스로 할게", "이걸로 확정해 줘", "네, 이대로 확정해 주세요", "음 좋아",
    "응 가자", "네 부탁해요", "좋습니다", "오케이 진행해", "그거 좋아", "좋아 그럼 이 코스로 진행하자", "넵", "콜",
    # 격식체
    "네 부탁드립니다", "네, 그렇게 부탁드립니다", "확정 부탁드립니다", "이걸로 진행해 주십시오", "좋습니다, 확정하겠습니다",
    "그렇게 하시죠", "네 진행합니다", "그걸로 승인 부탁드려요",
    # 구어체
    "네에", "네에 그걸로 해 주세요", "웅 좋아", "웅 그걸로 하자", "어 좋아", "어 그래", "어 그렇게 하자", "어어 좋아", "오키", "넹",
    "그럼요", "당연하지", "그래 그러자", "물론이죠",
]
# 승인 질문이 걸려 있을 때만 긍정
YES_ASKED = [
    "웅", "웅웅", "웅 해 줘", "부탁드립니다", "부탁해요",
    "네 바꿔 줘", "응 바꿔", "웅 바꿔 줘", "응 변경해 줘", "네 변경 부탁드립니다", "어 그래 바꿔 줘", "음 그걸로 바꿔 줘", "그걸로 바꿔 줘", "이걸로 변경해 주세요", "그렇게 바꿔 주세요", "좋아 그렇게 바꾸자",
    "그 코스로 바꿔 줘", "이대로 바꿔 줘", "네 변경하겠습니다", "그걸로 바꿔 줘 부탁해",
]
# 앞말 없는 변경 동사: 이 안을 고쳐 달라는 뜻일 수 있어 어떤 경우에도 승인이 아니다
BARE_CHANGE = ["바꿔", "바꿔 줘", "바꿔 주세요", "바꾸자", "바꿀게요", "변경해", "변경해 줘", "변경해 주세요", "변경하자", "변경 부탁드립니다",
               "바꿔 줘 부탁해", "바꿔 줘 응", "바꿔 줘 좋아", "바꿔 줘 바꿔 줘", "음 바꿔 줘", "어 바꿔 줘", "어어 바꿔 줘", "그럼 바꿔 줘", "아 변경해 줘"]
NO = [
    "안 할래", "아니 안 할래", "아뇨 됐어요", "아니야 싫어", "확정하지 마", "진행하지 말자", "그건 싫어", "그 코스는 별로야",
    "좋지 않아", "취소해 주세요", "거절할게요", "아니 그건 별로예요", "이건 마음에 안 들어",
    "승인 안 할래",
    # 바꾸지 말라는 말
    "바꾸지 마", "바꾸지 마세요", "아니 바꾸지 마", "바꾸지 말아 줘", "바꾸지 말자", "안 바꿔", "아니 안 바꿀래", "안 바꿔도 돼", "그냥 바꾸지 마",
    "변경하지 마", "변경하지 말아 주세요", "변경 안 할게요", "바꿀 필요 없어", "일정 바꾸지 마", "지금 코스는 바꾸지 마", "어 안 바꿔", "그거 안 바꿔",
    "바꾸지 않아도 돼", "바꾸기 싫어", "변경 없이 가자",
    # 지금 일정을 두자는 말
    "지금 일정 유지하자", "아니 지금 일정 유지해 줘", "지금 일정대로 가자", "아니요, 지금 코스 그대로 가자",
    "그대로 둬", "아니 그대로 두자", "그냥 둬", "그냥 놔둬", "유지해 주세요", "그대로 유지해 줘", "현재 일정으로 유지 부탁드립니다", "지금처럼 하자",
    "지금 그대로 놔둬",
]
# 승인 질문이 걸려 있을 때만 부정("원래대로"는 질문이 없으면 되돌리기 요청일 수 있다)
NO_ASKED = ["원래대로 하자", "아니 원래대로 해 줘", "원래 일정대로 가자", "기존 코스로 가자", "하던 대로 할게", "기존 일정 유지해 줘",
            "그냥 원래대로"]
HOLD = [
    "일단 나중에 하자", "조금 있다가 정할게", "잠시만 기다려 줘", "잠깐 보류하자", "생각 좀 더 해 볼게", "좀 더 생각해 볼게요",
    "아직 모르겠어", "이따가 결정할게", "고민해 볼게", "음 잠시만요",
    "나중에 다시 얘기하자", "좀 이따 정하자", "이따 말해 줄게", "있다가 할게", "조금 있다가 다시 물어봐 줘", "나중에 정하겠습니다",
    "천천히 생각해 볼게", "지금 말고 나중에", "지금은 말고", "고민 중이야", "아직 고민 중이야",
    "생각 좀 해 보고 말할게", "생각해 보고 알려 줄게요", "생각할 시간 좀 줘", "시간을 좀 주세요", "가면서 정하자", "아직 결정 못 했어",
    "아직 잘 모르겠어요", "못 정하겠어", "어 나중에 할게", "좀 더 고민해 봐야겠어", "일단 보류해 둬",
]
HOLD_ASKED = ["글쎄", "글쎄 잘 모르겠어", "모르겠어요", "다음에 정하자", "담에 할게"]


@pytest.mark.parametrize("text,type_", [(t, I.APPROVE) for t in YES] + [(t, I.REJECT) for t in NO]
                         + [(t, I.HOLD) for t in HOLD] + [(t, I.APPROVE) for t in YES_ASKED]
                         + [(t, I.REJECT) for t in NO_ASKED] + [(t, I.HOLD) for t in HOLD_ASKED])
def test_combinations_answer_the_approve_question(text, type_):
    intent = run(text)
    assert (intent.type, intent.slots, intent.source, intent.confidence) == (
        type_, {"proposal_id": "pr-1"}, "rule", 1.0)


NOT_APPROVAL = [
    # 남는 말
    "응, 근데 다른 데 없어?", "응 근데 다른 데 없어", "좋은데 비 오면 어떡해?", "좋아 그런데 너무 멀어", "네 카페도 넣어 줘",
    "그걸로 하는데 시간은 바꿔 줘", "응 그거 말고", "좋아 보이네", "좋아하는 곳이야", "네 시까지", "네 번째로 가자",
    "그 코스로 가면 얼마나 걸려", "그걸로 할지 모르겠어", "확정하면 어떻게 돼", "응 그래서", "예약해", "그래도 싫어",
    "친구가 그걸로 하래", "그렇게 하자고 했었나", "가자", "해 줘", "하자", "그걸로", "이대로", "그럼",
    # 부정
    "확정하지 마", "좋지 않아", "안 좋아", "그, 안 확정해", "이거 안 진행해",
    "승인하지 마", "그걸로 하지 마", "아직 확정하지 마", "그렇게 안 할래", "안 확정해",
    "확정 안 해", "네 안 할래", "좋아 안 해", "못 하겠어", "승인 취소해", "그렇게 하지 말자",
    # 질문
    "이걸로 확정해도 돼?", "이걸로 확정해도 돼", "확정할까", "그걸로 할까?", "좋아?", "그걸로 해?", "응?", "이대로 확정해?",
    "확정해 줘？", "괜찮을까", "그래?",
    # 섞인 말
    "아니 좋아", "좋아 아니", "응 아니야", "아니 그걸로 해", "응 나중에", "좋아 나중에 하자", "네 잠깐만", "나중에 확정해",
    "좋아 취소해", "아니 나중에 하자", "응 보류해",
    # 일부러 승인으로 읽지 않는 말
    # "이대로 가자"는 주인 결정(2026-12-21)으로 nlu/rules.py APPROVE_AS_IS가 승인 질문의 답으로 읽는다(tests/test_approve_as_is.py)
    "괜찮아", "괜찮아요", "알겠어", "그대로 가자", "좋을 것 같아", "그대로 둬", "그대로 하자", "아니 그대로 하자",
    "어", "어어", "어 음", "어…", "음 어", "어 그럼", "엉", "으응",
    # 변경 동사지만 승인이 아닌 말
    "다른 걸로 바꿔 줘", "2번으로 바꿔 줘", "두 번째로 바꿔 줘", "바꾸지 마", "안 바꿔", "바꿔도 돼?", "바꿔도 돼", "바꿔 줘?", "바꿔 줄래",
    "바꿀까", "그거 바꿔 줘", "이 코스 바꿔 줘", "일정 바꿔 줘", "코스를 변경해 줘", "확정 바꿔 줘", "전시로 바꿔 줘", "다시 바꿔 줘", "싹 다 바꿔 줘",
    "시간만 바꿔 줘", "바꿔 줘 말고", "바꿔 줘 아니", "아니 바꿔 줘", "바꾸고 싶어", "네 근데 바꿔 줘", "나중에 바꿔 줘", "여섯 시로 바꿔 줘",
    # 공백·쉼표를 지우면 긍정 조각 옆에 부정이 붙는 말
    "그거 안 바꿔", "그, 안 바꿔 줘", "이, 안 바꿔", "이대로 안 바꿔", "어 안 바꿔", "웅 안 해", "네 안 바꿔", "그렇게 안 바꿔", "그걸로 안 바꿔 줘도 돼",
    "못 바꿔", "안 그러자", "안 부탁해", "그, 안 승인해", "이 일정 안 확정해", "그 안 변경해", "좋아, 안 해", "그래 안 돼", "변경 안 해",
    "진행 안 합니다", "부탁이니 바꾸지 마", "오케이는 아니야",
]


@pytest.mark.parametrize("text", NOT_APPROVAL)
@pytest.mark.parametrize("pending,open_ids", [(APPROVE_Q, ("pr-1",)), (None, ("pr-1",))])
def test_not_an_approval(text, pending, open_ids):
    assert run(text, pending, open_ids).type != I.APPROVE


GROUPS = {"yes": YES + YES_ASKED + sorted(rules.YES), "no": NO + NO_ASKED + sorted(rules.NO),
          "hold": HOLD + HOLD_ASKED + sorted(rules.HOLD)}


def test_no_pair_of_opposite_answers_is_read_as_one():
    """긍정·부정·보류 표현을 어떤 순서로 이어 붙여도 승인이 되지 않는다."""
    wrong = [(a, b) for k1 in GROUPS for k2 in GROUPS if k1 != k2
             for a in GROUPS[k1] for b in GROUPS[k2] if reply_kind(a + " " + b, approve_asked=True) == "yes"]
    assert wrong == []


@pytest.mark.parametrize("word", ["안", "못", "말고", "근데", "다른", "왜", "혹시", "만약", "다시", "좀"])
def test_an_unlisted_word_anywhere_breaks_an_approval(word):
    """긍정 표현의 어느 띄어쓰기 자리에 목록에 없는 말이 끼어도 승인이 아니다."""
    wrong = []
    for text in GROUPS["yes"]:
        parts = text.split()
        for i in range(len(parts) + 1):
            said = " ".join(parts[:i] + [word] + parts[i:])
            if reply_kind(said, approve_asked=True) == "yes":
                wrong.append(said)
    assert wrong == []


def test_each_kind_keeps_the_meaning_of_fixed_phrases():
    """고정 문구와 조합이 같은 말을 다르게 읽지 않는다."""
    for kind, phrases in (("yes", rules.YES), ("no", rules.NO), ("hold", rules.HOLD)):
        for asked in (False, True):
            assert {p for p in phrases if reply_kind(p, asked) not in (None, kind)} == set()


# --- 질문과 변경안에 묶기(고정 문구와 같은 규칙) ------------------------------------------


@pytest.mark.parametrize("text,type_", [("좋아 그렇게 하자", I.APPROVE), ("안 할래", I.REJECT), ("일단 나중에 하자", I.HOLD)])
def test_without_a_question(text, type_):
    none = run(text, None)
    assert none.type == I.UNKNOWN and none.clarify_question_id == "clarify.no_question"
    opened = run(text, None, ("pr-1",))  # 질문은 없고 열린 변경안만 있다: 대상 없는 결정. 승인 여부는 M6가 정한다
    assert (opened.type, opened.slots) == (type_, {})


@pytest.mark.parametrize("text", YES_ASKED + NO_ASKED + HOLD_ASKED)
@pytest.mark.parametrize("pending", [None, s.PendingQuestion(question_id="q", kind="destination"),
                                     s.PendingQuestion(question_id="q", kind="more_candidates")])
def test_some_words_are_answers_only_to_the_approve_question(text, pending):
    """승인 질문이 아니면 열린 변경안이 있어도 결정으로 내지 않는다(LLM 단계로 넘어간다)."""
    intent = run(text, pending, ("pr-1",))
    assert intent.type == I.UNKNOWN and intent.source == "fallback"


@pytest.mark.parametrize("text", ["천천히", "있다", "시간", "생각", "지금", "유지", "일정", "그대로", "아직"])
def test_single_words_that_are_not_answers(text):
    assert reply_kind(text, approve_asked=True) is None


@pytest.mark.parametrize("text", BARE_CHANGE)
@pytest.mark.parametrize("trigger", ["user", "rain", "delay", "hours", "rest", "revert"])
def test_bare_change_verbs_are_never_an_approval(monkeypatch, text, trigger):
    """첫 초안이든 상황이 바뀌어 낸 변경안이든 되묻는다. LLM으로 넘어가 LLM이 approve를 돌려줘도 같다."""
    def asks_again(intent):
        return intent.type == I.UNKNOWN and intent.needs_clarification and intent.source == "fallback"

    assert asks_again(run(text, open_ids=("pr-1",), trigger=trigger))
    calls = []

    async def approve(*_args):
        calls.append(1)
        slots = dict.fromkeys(llm._Slots.model_fields)
        return json.dumps({"intent": "approve", "confidence": 1.0, "unsupported": [], "slots": slots})

    monkeypatch.setenv(openai_client.KEY_ENV, "test-key-not-real")
    monkeypatch.setenv("NLU_PROVIDER", "openai")  # OpenAI 갈래는 명시 스위치로만 켠다
    monkeypatch.setattr(openai_client, "complete", approve)
    assert asks_again(run(text, open_ids=("pr-1",), trigger=trigger)) and calls == [1]


def test_pipeline_asks_again_after_a_bare_change_verb():
    """승인 질문에 "바꿔 줘"라고 답하면 되묻고, 변경안은 열린 채로 질문도 그대로 남는다."""
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    replies = []
    for turn_id, text in (("a", "좋아 그렇게 하자"), ("b", "바꿔 줘"), ("c", "응 바꿔 줘")):
        core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="r-" + turn_id, input_mode="voice", text=text,
                                      barge_in=False, observed=s.Observed(proposal_id=proposal.id)))
        asyncio.run(Pipeline(core, m2=lambda: nlu).run(turn_id))
        replies.append((core.turn_record(turn_id).reply, core.store.get_proposal(proposal.id).status))
    assert replies[1][0].template_id == "clarify.unknown" and replies[1][1] == "open"
    assert replies[1][0].pending_question == replies[0][0].pending_question
    assert replies[2][1] == "approved"


def test_original_plan_is_not_a_rejection_of_a_revert():
    """되돌리는 변경안을 묻는 중의 "원래대로 하자"는 긍정일 수도 있어 어느 쪽으로도 정하지 않는다."""
    assert run("원래대로 하자", open_ids=("pr-1",), trigger="rain").type == I.REJECT
    assert run("원래대로 하자", open_ids=("pr-1",), trigger="revert").type == I.UNKNOWN
    assert run("바꾸지 마", open_ids=("pr-1",), trigger="revert").type == I.REJECT


def test_other_questions_are_never_approved():
    for kind in ("destination", "condition_value", "place_confirm", "other", "memory_scope"):
        intent = run("좋아 그렇게 하자", s.PendingQuestion(question_id="q", kind=kind), ("pr-1",))
        assert intent.type == I.UNKNOWN and intent.clarify_question_id == "clarify.unsupported_answer"
    keep = run("좋아 그렇게 하자", s.PendingQuestion(question_id="q", kind="mode_switch"), ("pr-1",))
    assert (keep.type, keep.slots) == (I.ANSWER, {"value": "keep"})  # "그대로 둘까요?"에 대한 긍정은 유지다
    more = run("네 부탁해요", s.PendingQuestion(question_id="q", kind="more_candidates"))
    assert (more.type, more.slots) == (I.MORE_DETAILS, {"what": "rest"})


def fastest(call, limit, tries=5):
    """call 한 번의 시간(초). 부하(다른 프로세스·시험)에 흔들리지 않게 한도를 넘으면 다시 재서 가장 빠른 값을 쓴다.
    되짚기가 많은 정규식처럼 정말 느린 입력은 매번 느려서 다섯 번 모두 한도를 넘는다."""
    best = float("inf")
    for _ in range(tries):
        started = time.perf_counter()
        call()
        best = min(best, time.perf_counter() - started)
        if best < limit:
            break
    return best


@pytest.mark.parametrize("text", ["응" * 39 + "x", "싫어" * 19 + "x", "잠깐기다려" * 7 + "x", "좋아요그럼" * 7 + "x",
                                  "확정해" * 13 + "x", "네" * 5000])
def test_long_repeats_are_rejected_quickly(text):
    assert reply_kind(text) is None
    assert fastest(lambda: reply_kind(text), 0.2) < 0.2


def test_worst_case_input_is_fast():
    """목록의 모든 표현을, 또 같은 종류의 표현 둘씩을 40자까지 되풀이하고 끝을 틀리게 한다(되짚기가 가장 많은 모양)."""
    slowest = (0.0, "")
    for group in GROUPS.values():
        units = {normalize(t) for t in group}
        for unit in sorted(units) + [a + b for a in units for b in units]:
            text = (unit * 40)[:39] + "힣"
            assert reply_kind(text, approve_asked=True) is None
            slowest = max(slowest, (fastest(lambda: reply_kind(text, approve_asked=True), 0.05), unit))
    assert slowest[0] < 0.05, slowest


def test_pipeline_approves_only_through_the_gate():
    """조합 표현도 승인 게이트를 그대로 지난다: 첫 긍정은 확정할지 묻게 하고, 그 질문에 대한 긍정만 승인한다."""
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")

    def say(turn_id, text, seen):
        core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="r-" + turn_id, input_mode="voice",
                                      text=text, barge_in=False, observed=seen))
        asyncio.run(Pipeline(core, m2=lambda: nlu).run(turn_id))
        return core.turn_record(turn_id).reply, core.store.get_proposal(proposal.id).status

    seen = s.Observed(proposal_id=proposal.id)
    reply, status = say("a", "좋아 그렇게 하자", seen)
    assert (reply.pending_question.kind, status) == ("approve_proposal", "open")
    _, status = say("b", "네 그걸로 할게요", s.Observed())  # 화면이 그 변경안을 보고 있지 않다
    assert status == "open"
    _, status = say("c", "네 그걸로 할게요", seen)
    assert status == "approved"
