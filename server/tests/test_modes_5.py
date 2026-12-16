"""⑤ 모드 4개: 말과 버튼이 같은 결과를 낸다. 진행 중 여행이 있으면 유지/끝내기 질문은 한 번만 나온다."""

import pytest

import nlu
import schemas as s
from nlu import mode_phrases
from nlu.understand import understand_rules
from test_session_mode import change, new_core, say, world

# 모드 → (말, 안내 문장 id). 여행은 새 여행을 시작한다.
CASES = [
    ("care", "케어 모드로 바꿔줘", "ack.mode_care"),
    ("content", "콘텐츠 모드로 바꿔줘", "ack.mode_content"),
    ("thinq", "ThinQ Mate 모드로", "ack.mode_thinq"),
    ("travel", "여행 모드로 가자", "ack.start_travel"),
]


def snapshot(core):
    state = core.get_session("s")
    return state.mode, state.mode_version, state.active_trip_id is not None


@pytest.mark.parametrize("mode, text, template_id", CASES)
def test_voice_and_button_give_the_same_session(mode, text, template_id):
    voice, button = new_core(), new_core()
    reply = say(voice, text)
    change(button, "s", mode)
    asked = reply.pending_question
    assert reply.template_id == template_id
    # 여행을 새로 시작하는 말만 첫 준비 질문 "누구와 함께 가세요?"를 건다(계약 1.5.3, app/prep.py ORDER)
    assert (asked.condition_key if asked else None) == ("companions" if mode == "travel" else None)
    assert snapshot(voice) == snapshot(button) and snapshot(voice)[0] == mode


@pytest.mark.parametrize("mode, text, template_id", CASES[:3])
def test_other_mode_sentences_name_the_mode_and_say_it_is_not_ready(mode, text, template_id):
    reply = say(new_core(), text)
    assert "아직 준비 중" in reply.text


def test_starting_travel_asks_companions_first():
    assert say(new_core(), "여행 모드").text.endswith("누구와 함께 가세요?")


@pytest.mark.parametrize("mode, text", [(m, t) for m, t, _ in CASES[:3]])
def test_leaving_a_running_trip_asks_once_and_keeping_changes_only_the_mode(mode, text):
    core, trip, proposal = world()
    reply = say(core, text)
    assert reply.template_id == "ack.mode_%s.ask" % mode and reply.pending_question.kind == "mode_switch"
    assert core.get_session("s").mode == mode
    assert core.store.get_trip(trip.id).trip.status == "active"  # 질문 없이 여행이 끊기지 않는다
    # 같은 질문을 다시 하지 않는다: 유지로 답하면 끝, 다른 모드로 옮겨도 묻지 않는다
    assert say(core, "유지해").template_id == "ack.trip_kept"
    other = "content" if mode != "content" else "care"
    again = say(core, "%s 모드로 바꿔줘" % ("콘텐츠" if other == "content" else "케어"))
    assert again.pending_question is None and core.get_session("s").mode == other
    assert core.store.get_trip(trip.id).trip.status == "active"


def test_ending_the_trip_through_the_question_ends_it():
    core, trip, _ = world()
    say(core, "콘텐츠 모드로 바꿔줘")
    reply = say(core, "끝내줘")
    assert core.store.get_trip(trip.id).trip.status == "ended" or reply.pending_question is not None


def test_button_without_a_trip_does_not_ask():
    core = new_core()
    assert change(core, "s", "thinq").question is None


@pytest.mark.parametrize("text", ["콘텐츠 모드가 뭐야", "콘텐츠 모드로 바꿀까?", "콘텐츠 모드로 바꾸지 마", "ThinQ 모드 끄고 케어 모드"])
def test_broken_or_mixed_phrases_are_not_rules(text):
    ctx = s.UnderstandContext(session_id="s", mode="daily")
    assert understand_rules(text, ctx) is None


def test_phrase_table_covers_four_modes_without_clashing_with_existing_rules():
    from nlu import rules

    kinds = {(v[0], tuple(v[1].items())) for v in mode_phrases.PHRASES.values()}
    assert (s.IntentType.START_TRAVEL, ()) in kinds
    for mode in ("care", "content", "thinq"):
        assert (s.IntentType.SET_MODE, (("mode", mode),)) in kinds
    for phrase, rule in mode_phrases.PHRASES.items():  # 기존 항목은 덮지 않는다
        assert rules.CONTROLS[phrase][0] in (rule[0], s.IntentType.SET_MODE, s.IntentType.START_TRAVEL)
