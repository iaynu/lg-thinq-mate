"""rules-more: 흔한 문장의 닫힌 규칙. 골든 라벨과 같은 의도·슬롯을 내고, 부정·물음·섞인 말은 규칙이 아니다."""

import pytest

import schemas as s
from nlu import common_rules
from nlu.understand import understand_rules
from test_nlu import golden, rule_result

TUNE_IDS = {"U-017", "U-022", "U-183", "U-184", "U-273", "U-294", "U-295"}


def rule(text, **ctx):
    return understand_rules(text, s.UnderstandContext(session_id="s", mode="travel", **ctx))


def test_new_rules_give_the_golden_intent_and_slots():
    items = [i for i in golden() if i["id"] in TUNE_IDS]
    assert {i["id"] for i in items} == TUNE_IDS and all(i.get("split") != "holdout" for i in items)
    for item in items:
        got = rule_result(item)
        assert got is not None and got.source == "rule", item["id"]
        slots = {k: v for k, v in got.slots.items() if k != "proposal_id"}  # 보류는 문맥의 열린 변경안을 가리킨다
        assert (got.type.value, slots) == (item["expected"]["type"], item["expected"]["slots"]), item["id"]


@pytest.mark.parametrize("text", ["주차 조건 빼지 마", "주차 되는 데로 짤까?", "출발할까?", "출발하지 마", "나중에 볼게 그리고 끝내줘",
                                  "돌봄으로 바꿀까?"])
def test_negative_question_and_mixed_phrases_are_not_rules(text):
    intent = rule(text)
    assert intent is None or intent.source != "rule" or intent.type in (s.IntentType.UNKNOWN,)


def test_no_approve_or_end_phrase_was_added():
    types = {t for t, _ in common_rules.PHRASES.values()}
    assert not types & {s.IntentType.APPROVE, s.IntentType.END_TRIP, s.IntentType.REJECT}
