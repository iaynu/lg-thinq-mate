"""골든셋 자체 검사: 칸 모양, 화면 동작 묶음, 짝 항목, holdout 오염(LLM 지시문 예문과 같은 문장) 방지."""
import re

import pytest

import schemas as s
from nlu import llm_prompt
from scripts.golden_context import golden_ctx, load_golden

GOLDEN = load_golden()


def _plain(text: str) -> str:
    """띄어쓰기·문장부호를 뺀 글자만(한글·영문·숫자)."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text)


def test_holdout_sentences_are_not_quoted_examples_of_the_llm_prompt():
    quoted = {_plain(q) for q in re.findall(r"\"([^\"]+)\"", llm_prompt.SYSTEM_PROMPT)}
    quoted.discard("")
    same = [i["id"] for i in GOLDEN if i["split"] == "holdout" and _plain(i["text"]) in quoted]
    assert same == [], "holdout 문장이 LLM 지시문 예문과 같다(tune으로 옮기고 새 문장으로 채운다): %s" % same


def test_expected_slots_are_valid_for_every_golden_item():
    for item in GOLDEN:
        exp = item["expected"]
        s.validate_slots(s.Intent(type=exp["type"], slots=exp["slots"], confidence=0.0, source="llm"))


def test_ui_actions_context_is_a_realistic_bundle_containing_the_answer():
    seen = set()
    for item in GOLDEN:
        bundle = item["context"].get("ui_actions")
        if bundle is None:
            continue
        assert set(bundle) <= set(s.UI_ACTIONS) and len(bundle) == len(set(bundle)) and len(bundle) >= 5, item["id"]
        if item["expected"]["type"] == "ui_action":
            assert item["expected"]["slots"]["action"] in bundle, item["id"]
            seen.add(item["expected"]["slots"]["action"])
        assert not {"pause_guidance", "resume_guidance"} <= set(bundle), item["id"]  # 둘 다 가능한 화면은 없다
        assert not {"mute_voice", "unmute_voice"} <= set(bundle), item["id"]
    assert seen == set(s.UI_ACTIONS)  # 카탈로그 12개를 모두 한 번 이상 시험한다
    held = {i["expected"]["slots"]["action"] for i in GOLDEN
            if i["split"] == "holdout" and i["expected"]["type"] == "ui_action"}
    assert len(held) >= 7


def test_pair_items_same_sentence_different_context():
    by_text = {}
    for item in GOLDEN:
        by_text.setdefault(_plain(item["text"]), []).append(item)
    for text, want in (("출발하자", {"depart", "unknown"}), ("그걸로가자", {"approve", "unknown"}),
                       ("거기도들렀다가자", {"edit_plan", "approve"})):
        assert {i["expected"]["type"] for i in by_text[text]} == want, text
    nearby = [i for i in GOLDEN if i["context"].get("proposal_kind") == "nearby"]
    assert len(nearby) == 2 and all(i["expected"]["type"] == "approve" for i in nearby)
    assert all(golden_ctx(i).open_proposals[0].trigger == "nearby" for i in nearby)


def test_select_candidate_by_name_uses_names_not_ranks():
    for item_id in ("U-289", "U-290", "U-291", "U-292"):
        slots = next(i for i in GOLDEN if i["id"] == item_id)["expected"]["slots"]
        assert set(slots) == {"names"} and len(slots["names"]) == 1, item_id


def test_ids_are_unique_and_split_counts():
    ids = [i["id"] for i in GOLDEN]
    assert len(ids) == len(set(ids)) == 324
    assert sum(1 for i in GOLDEN if i["split"] == "tune") == 219 and sum(1 for i in GOLDEN if i["split"] == "holdout") == 105
