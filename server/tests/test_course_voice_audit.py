"""코스 추천 구간 음성 점검(2026-12-22, docs/iaynu/course-voice-audit.md). 서버·외부 호출 없이 understand()만 부른다(LLM 꺼짐).

표(course_voice_audit_cases.CASES)의 모든 줄이 적힌 대로 나오는지 고정한다: 규칙으로 처리되는 말은 의도·슬롯까지, "LLM"은 규칙이
아니고(source != rule) 승인·확정·종료·출발이 되지 않으며, "OPUS"(Opus 진행 중)는 지금 동작이 승인·종료·출발이 아닌 것만 본다.
"""

import asyncio
import os
from pathlib import Path

import pytest

import schemas as s
from nlu.understand import understand

from course_voice_audit_cases import CASES, CONTEXTS

DOC = Path(__file__).resolve().parents[2] / "docs" / "iaynu" / "course-voice-audit.md"
IRREVERSIBLE = {s.IntentType.APPROVE, s.IntentType.END_TRIP, s.IntentType.DEPART}
ROWS = [(f, t, c, e) for f, t, ctxs, e in CASES for c in ctxs]


def read(text, name):
    return asyncio.run(understand(text, CONTEXTS[name]))


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.mark.parametrize("feature, text, ctx, expected", ROWS, ids=["%s|%s|%s" % (f, t, c) for f, t, c, _ in ROWS])
def test_every_audited_phrase_goes_the_way_the_table_says(feature, text, ctx, expected):
    intent = read(text, ctx)
    if expected == "LLM":
        assert intent.source != "rule" and intent.type not in IRREVERSIBLE
    elif expected == "OPUS":
        assert intent.type not in IRREVERSIBLE  # 이 표는 건드리지 않는다
    else:
        _, kind, slots = expected
        assert intent.source == "rule" and intent.type == kind, (intent.source, intent.type)
        for key, value in slots.items():
            assert intent.slots.get(key) == value, (key, intent.slots)


def test_no_new_phrase_is_an_approval_or_start_or_end():
    rules_added = [t for f, t, ctxs, e in CASES if e != "LLM" and e != "OPUS" and e[1] in IRREVERSIBLE and ctxs != ("draft",)]
    assert rules_added == []  # 승인은 승인 질문이 걸린 문맥(draft)에서만 규칙이다


def test_the_document_lists_every_audited_phrase():
    body = DOC.read_text(encoding="utf-8")
    missing = [t for _, t, _, _ in CASES if t not in body]
    assert missing == []
