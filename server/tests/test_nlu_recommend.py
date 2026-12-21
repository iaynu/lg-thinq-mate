"""정해진 짧은 추천 요청("추천해 줘")은 LLM 없이 규칙으로 처리한다. 정보가 더 든 말은 지금 경로로 간다."""

import asyncio
import pytest

import schemas as s
from nlu import openai_client, understand

I = s.IntentType


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    """가짜 키를 두고 LLM 호출을 모은다. 호출은 실패시킨다(실제 연결 없음)."""
    sent = []

    def post(body, key, deadline):
        sent.append(body)
        raise openai_client.LLMError("http_400")

    monkeypatch.setenv(openai_client.KEY_ENV, "test-key-not-real")
    monkeypatch.setenv("NLU_PROVIDER", "openai")  # OpenAI 갈래는 명시 스위치로만 켠다
    monkeypatch.setattr(openai_client, "_post", post)
    return sent


def ctx(pending=None, open_proposals=()):
    return s.UnderstandContext(session_id="s", trip_id="t", pending_question=pending, candidate_ids=["c1", "c2"],
                               open_proposals=list(open_proposals))


def run(text, context=None):
    return asyncio.run(understand(text, context or ctx()))


PLAIN = [
    "추천해 줘", "추천해줘", "추천해 줘요", "추천해 주세요", "추천해주세요.", "추천해!", "추천해 줄래", "추천해 줄래요?",
    "추천 해 줘", "추천 좀 해 줘", "추천 좀 해 줄래", "추천해 주라", "추천해 봐", "추천해 주실래요?", "추천해 줄 수 있어?",
    "추천 부탁해", "추천 부탁드려요", "추천 좀", "좀 추천해 줘", "갈 만한 데 추천해 줘", "갈만한 곳 추천해주세요",
    "가 볼 만한 곳 좀 추천해 줄래?", "놀러 갈 만한 데 추천해 줘", "갈 데 추천해 줘", "어디 추천해 줘",
    "어디 갈 만한 데 좀 추천해 줘", "좋은 데 추천해 줘", "괜찮은 곳 추천해 줘요", "여행지 추천해 줘",
    "음 추천해 줘", "그럼 갈 만한 데 추천해 줘", "혹시 추천해 줄 수 있어요?", "오늘 갈 만한 곳 추천해 줘",
]


@pytest.mark.parametrize("text", PLAIN)
def test_a_plain_request_does_not_call_the_llm(calls, text):
    intent = run(text)
    assert (intent.type, intent.slots, intent.source, intent.needs_clarification) == (I.RECOMMEND, {}, "rule", False)
    assert calls == []


@pytest.mark.parametrize("text", [
    # 조건·장소·분위기
    "비 안 맞는 데 추천해 줘", "실내로 추천해 줘", "맛집 추천해 줘", "카페 추천해 줘", "조용한 데 추천해 줘",
    "분위기 좋은 곳 추천해 줘", "가까운 데 추천해 줘", "근처 갈 만한 데 추천해 줘", "주차 되는 데 추천해 줘",
    "강릉 추천해 줘", "강릉 갈 만한 데 추천해 줘", "아이랑 갈 만한 데 추천해 줘", "여섯 시까지 올 수 있는 데 추천해 줘",
    "추천해 줘, 걷기 편한 데로", "코스 추천해 줘",
    # 부정
    "추천하지 마", "추천해 주지 마", "추천 안 해도 돼", "추천은 됐어", "아니 추천해 줘", "그거 말고 추천해 줘",
    # 비교·다시
    # "다른 데 추천해 줘"·"다시 추천해 줘"·"또 추천해 줘"는 2026-12-21부터 후보 다시 추천 규칙(nlu/recommends.py asks_other_candidates,
    # 질문·열린 초안이 없을 때만)이 받는다. 이 시험은 asks_recommendation 쪽 조각 규칙이 받지 않는지만 본다
    "더 좋은 데 추천해 줘", "더 추천해 줘", "제일 좋은 데 추천해 줘",
    "비슷한 데 추천해 줘",
    # 요청이 아니거나 답이 섞인 말
    "추천해?", "추천해 줬어?", "추천할게", "추천", "추천해 준 데 별로야", "응 추천해 줘", "좋아 추천해 줘",
    "추천해 줘 그리고 1번으로 해 줘",
])
def test_anything_more_is_not_taken_by_the_rule(calls, text):
    intent = run(text)
    assert not (intent.type == I.RECOMMEND and intent.source == "rule")
    assert intent.type not in (I.APPROVE, I.REJECT)


def question(kind="approve_proposal"):
    return s.PendingQuestion(question_id="q", kind=kind, proposal_id="p1" if kind == "approve_proposal" else None)


@pytest.mark.parametrize("kind", ["approve_proposal", "more_candidates", "mode_switch"])
@pytest.mark.parametrize("text", ["추천해 줘", "갈 만한 데 추천해 줘"])
def test_while_a_question_is_pending_nothing_changes(calls, kind, text):
    intent = run(text, ctx(pending=question(kind)))
    assert len(calls) == 1 and intent.source == "fallback"


def test_with_an_open_proposal_and_no_question_it_is_only_a_recommendation(calls):
    proposal = s.ProposalSummary(id="p1", trigger="user", reason="r")
    assert run("추천해 줘", ctx(open_proposals=[proposal])).type == I.RECOMMEND
    assert calls == []


def test_it_works_without_a_key(monkeypatch, calls):
    monkeypatch.delenv(openai_client.KEY_ENV)
    assert run("추천해 줘").type == I.RECOMMEND and calls == []
