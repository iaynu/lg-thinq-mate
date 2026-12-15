"""⑥ 화면 동작: 닫힌 문구가 buttons와 같은 ui_action을 화면에 넘긴다. 상태는 바꾸지 않고, 화면에 없는 동작은 하지 않는다."""

import pytest

import schemas as s
from nlu import screen_actions
from nlu.understand import understand_rules
from test_session_mode import new_core, say, world

ALL = list(s.UI_ACTIONS)

SAID = {
    "show_current_location": "내 위치 보여줘", "show_overview": "전체 코스 보여줘", "pause_guidance": "안내 멈춰",
    "resume_guidance": "안내 다시 시작", "show_all_places": "후보 전체 보여줘",
    "show_recommended": "추천 화면으로 돌아가", "next_recommendation": "다음 추천 보여줘",
    "prev_recommendation": "이전 추천 보여줘", "show_map": "지도 보여줘", "mute_voice": "소리 꺼",
    "unmute_voice": "소리 켜",
}


def observed(*names):
    return s.Observed(ui_actions=list(names))


def rule(text):
    return understand_rules(text, s.UnderstandContext(session_id="s", mode="travel"))


def test_every_catalog_action_except_search_has_a_phrase():
    assert set(SAID) | {"search_places"} == set(ALL)
    assert {a for a in screen_actions.TABLE.values()} == set(SAID)


@pytest.mark.parametrize("action, text", SAID.items())
def test_phrase_is_a_rule_for_that_action(action, text):
    intent = rule(text)
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.UI_ACTION, {"action": action}, "rule")


def test_search_phrase_passes_the_text_as_said():
    intent = rule("목록에서 카페 찾아줘")
    assert intent.slots == {"action": "search_places", "text": "카페"}
    assert rule("목록에서 <b>카페</b> 찾아줘").slots["text"] == "<b>카페</b>"


@pytest.mark.parametrize("text", ["안내 멈추지 마", "지도 보여줄까?", "소리 꺼도 돼?", "전체 코스 보여줘 그리고 끝내줘",
                                  "목록에서 찾아줘", "안내가 뭐야"])
def test_broken_or_mixed_phrases_are_not_screen_rules(text):
    intent = rule(text)
    assert intent is None or intent.type != s.IntentType.UI_ACTION


@pytest.mark.parametrize("action, text", SAID.items())
def test_voice_passes_the_action_to_the_screen_when_it_is_available(action, text):
    core, trip, _ = world()
    reply = say(core, text, observed=observed(*ALL))
    assert reply.template_id == "ack.screen" and reply.ui_action == s.UiActionSlots(action=action)
    assert core.get_session("s").mode == "travel"  # 서버 상태는 그대로


def test_search_reaches_the_screen_with_the_text():
    core, _, _ = world()
    reply = say(core, "목록에서 카페 찾아줘", observed=observed("search_places"))
    assert reply.ui_action == s.UiActionSlots(action="search_places", text="카페")


@pytest.mark.parametrize("visible", [None, [], ["show_map"]])
def test_action_not_on_the_screen_is_refused(visible):
    core, _, _ = world()
    reply = say(core, "안내 멈춰", observed=s.Observed(ui_actions=visible))
    assert reply.template_id == "error.screen_unavailable" and reply.ui_action is None


def test_works_outside_travel_mode_and_keeps_a_pending_question():
    core = new_core()
    reply = say(core, "지도 보여줘", observed=observed("show_map"))
    assert reply.template_id == "ack.screen" and core.get_session("s").mode == "daily"
    core, trip, proposal = world()
    asked = say(core, "케어 모드로 바꿔줘")
    assert asked.pending_question.kind == "mode_switch"
    reply = say(core, "소리 꺼", observed=observed("mute_voice"))
    assert reply.ui_action.action == "mute_voice" and reply.pending_question == asked.pending_question
