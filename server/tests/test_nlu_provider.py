"""말 이해의 OpenAI 갈래는 명시 스위치(NLU_PROVIDER=openai)가 있을 때만 부른다(Fable 검토, 개발 C 병합).
OPENAI_API_KEY는 음성 인식(STT) 전용이라, 키만 있어서는 발화가 OpenAI로 나가지 않는다.
"""

import asyncio
import json

import pytest

import nlu
from nlu import llm, openai_client
from schemas import IntentType, UnderstandContext

TEXT = "어디 갈지 골라 줘"  # 규칙이 처리하지 못해 LLM까지 가는 말(tests/test_nlu_llm.py의 ASK)


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def post(body, key, deadline):
        sent.append(1)
        return json.dumps({"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": "{}"}]}]}).encode("utf-8")

    monkeypatch.setattr(openai_client, "_post", post)
    monkeypatch.setenv(openai_client.KEY_ENV, "test-key-not-real")
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    llm.install(enabled=False, client=None)  # Anthropic 꺼짐
    return sent


def ctx():
    return UnderstandContext(session_id="s")


@pytest.mark.parametrize("switch", [None, "", "anthropic", "off"])
def test_openai_key_alone_never_sends_speech(monkeypatch, calls, switch):
    if switch is None:
        monkeypatch.delenv("NLU_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("NLU_PROVIDER", switch)
    intent = asyncio.run(nlu.understand(TEXT, ctx()))
    assert intent.type == IntentType.UNKNOWN and intent.source == "fallback"
    assert asyncio.run(llm.understand_llm(TEXT, ctx())).source == "fallback"
    assert calls == []  # 호출 0회


def test_switch_turns_the_openai_branch_on(monkeypatch, calls):
    monkeypatch.setenv("NLU_PROVIDER", "OpenAI ")
    asyncio.run(llm.understand_llm(TEXT, ctx()))
    assert calls == [1]


def test_switch_reader():
    assert llm.openai_selected({"NLU_PROVIDER": "openai"})
    assert not llm.openai_selected({})
    assert not llm.openai_selected({"NLU_PROVIDER": "claude"})
