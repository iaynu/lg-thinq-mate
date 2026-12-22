"""음성 점검 2차(2026-12-22): 점검 파일의 모든 줄 + 이번에 더한 말이 적힌 길(규칙/LLM/되묻기)로 가는지 고정한다.
서버·외부 호출 없음(LLM 꺼짐, understand()만 부른다). 사례표: tests/voice_audit2_cases.py, 결과표: docs/iaynu/course-voice-audit.md.
"""

import asyncio
from pathlib import Path

import pytest

import schemas as s
from nlu.understand import understand

from voice_audit2_cases import CASES

I = s.IntentType
DOC = Path(__file__).resolve().parents[2] / "docs" / "iaynu" / "course-voice-audit.md"
IRREVERSIBLE = {I.APPROVE, I.END_TRIP}


def _q(kind, key=None):
    return s.PendingQuestion(question_id="q:" + (key or kind), kind=kind, condition_key=key)


APPROVE_P1 = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
APPROVE_P2 = s.PendingQuestion(question_id="ask.confirm_rain", kind="approve_proposal", proposal_id="p2")
DRAFT = [s.ProposalSummary(id="p1", trigger="user", reason="r")]
RAIN = [s.ProposalSummary(id="p2", trigger="rain", reason="r")]


def _ctx(trip="t", **kw):
    return s.UnderstandContext(session_id="s", trip_id=trip, **kw)


CONTEXTS = {
    "홈": _ctx(None, mode="daily"),
    "동행": _ctx(mode="travel", pending_question=_q("condition_value", "companions")),
    "분위기": _ctx(mode="travel", pending_question=_q("condition_value", "mood")),
    "귀가": _ctx(mode="travel", pending_question=_q("condition_value", "return_by")),
    "목록": _ctx(mode="travel", candidate_ids=["a", "b", "c", "d", "e"], course_pick=["a", "b", "c"]),
    "확정": _ctx(mode="travel", pending_question=APPROVE_P1, open_proposals=DRAFT),
    "주행": _ctx(mode="travel"),
    "변경안": _ctx(mode="travel", pending_question=APPROVE_P2, open_proposals=RAIN),
}


def read(text, name):
    return asyncio.run(understand(text, CONTEXTS[name]))


def subset(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and subset(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(subset(e, a) for e, a in zip(expected, actual))
    return expected == actual


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.mark.parametrize("ctx, text, expected", CASES, ids=["%s|%s" % (c, t) for c, t, _ in CASES])
def test_every_audit_line_goes_the_way_the_table_says(ctx, text, expected):
    intent = read(text, ctx)
    if expected == "LLM":
        assert intent.source != "rule" and intent.type not in IRREVERSIBLE
    elif expected[0] == "CLARIFY":
        assert intent.source == "rule" and intent.type == I.UNKNOWN and intent.clarify_question_id == expected[1]
    else:
        _, kind, slots = expected
        assert intent.source == "rule" and intent.type.value == kind, (intent.source, intent.type)
        assert slots is None or subset(slots, intent.slots), intent.slots


def test_two_of_us_phrase_with_an_ending_is_the_couple_answer():
    assert read("둘이서 가고 싶어", "동행").slots == {"value": "friends"}  # 예전 시험은 규칙이 아니라고 했으나 "둘이서"를 답으로 더했다


def test_the_audit_file_lines_are_all_cases():
    assert len(CASES) >= 130 and len({(c, t) for c, t, _ in CASES}) == len(CASES)


def test_correction_takes_the_later_time_only_when_both_are_times():
    value = lambda text: read(text, "귀가").slots["conditions"][0]["value"]  # noqa: E731
    assert value("6시 아니 7시") == "7:00" and value("6시 아니 8시") == "8:00" and value("6시, 아니 7시요") == "7:00"
    # 뒤가 시각이 아니면 보정하지 않는다(앞 시각을 그대로 읽거나 규칙이 아니다)
    later = read("6시 아니 그냥 상관없어", "귀가")
    assert later.source != "rule" or later.slots["conditions"][0].get("value") != "7:00"


def test_home_start_only_at_the_mode_home():
    for text in ("여행 가자", "여행 가고 싶어", "놀러 가고 싶어"):
        assert read(text, "홈").type == I.START_TRAVEL
        for other in ("주행", "확정", "동행", "목록", "변경안"):
            assert read(text, other).type != I.START_TRAVEL, (text, other)
    assert read("드라이브 가자", "홈").source != "rule"


def test_no_added_phrase_approves_or_ends_anything():
    """추가한 말은 승인·종료가 아니다. 출발 계열은 "다음 장소로 출발"(버튼 이름)뿐이고 그것도 depart(여행 끝이 아님)다."""
    for text in ("출발", "가자", "고고", "바꿔 줘", "아니 그거 말고", "다른 거", "아니 그냥 가", "월정교도 가자", "화장실 가고 싶어"):
        for name in ("확정", "변경안", "주행"):
            assert read(text, name).type not in IRREVERSIBLE, (text, name)
    assert read("다음 장소로 출발", "주행").type == I.DEPART


def test_the_document_has_the_second_audit_table():
    body = DOC.read_text(encoding="utf-8")
    assert "음성 점검 2차" in body
    missing = [t for _, t, _ in CASES if t not in body]
    assert missing == []
