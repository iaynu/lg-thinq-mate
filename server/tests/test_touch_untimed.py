"""일정을 바꾸지 않는 질문의 보기 버튼은 60초가 지나도 받는다(core.TOUCH_UNTIMED: 직행 확인 direct:, 회고 rating:).

발표에서 설명하느라 1분이 넘어도 [직행 경로 확정]·[월정교 또 가고 싶어요] 버튼이 죽지 않게 한다. 그 밖은 그대로다:
승인 질문·mode_switch(나가기·종료 재확인)의 버튼, 말로 한 답, 세션 상태(GET 세션)의 질문은 60초가 지나면 버린다.
확정본은 여전히 승인 게이트로만 바뀐다(Watch). 흐름은 test_spec_flow와 같다(TRAVEL_DEMO_SCENARIO=spec).
"""

import random

import pytest

from app import clock, main
from app.core import PENDING_QUESTION_TTL_S
from test_mvp_demo import new_id
from test_spec_flow import (WOLJEONG, at_four, cafe_offer, confirmed_with_rain_reconfirm, end_by_button, http,  # noqa: F401
                            press, proposal, record, say, session_question, spoken, visited_trip)
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline

GONE = ("clarify.question_gone", "그 질문은 이미 지나갔어요.")


def later(monkeypatch, seconds=PENDING_QUESTION_TTL_S + 1):
    """단조 시계를 앞으로 민다(질문을 처음 물은 지 61초 뒤)."""
    real = clock.monotonic
    monkeypatch.setattr(clock, "monotonic", lambda: real() + seconds)


def direct_asked(http):
    """S12까지: 카페 안을 "다음에 가자"로 거절하고 직행 확인(direct:)이 걸린 상태."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    question = say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id).pending_question
    assert (question.kind, question.question_id) == ("other", "direct:" + demo.trip_id)
    watch.same()
    return demo, watch, question


def rating_asked(http):
    """S13: 들른 뒤 버튼으로 끝내 회고 질문(rating:)이 걸린 상태."""
    demo = visited_trip(http)
    question = end_by_button(demo)["reply"]["pending_question"]
    assert question["question_id"] == "rating:" + demo.trip_id
    return demo, question["question_id"]


def session_shows(demo):
    response = demo.http.get("/v1/sessions/%s" % demo.session)
    assert response.status_code == 200, response.text
    return response.json()["pending_question"]


def post_touch(demo, choice, question_id):
    """보기 버튼 터치 턴을 보내기만 한다(기다리지 않는다). 턴 ID를 돌려준다."""
    turn_id = new_id("touch")
    demo.post("/v1/turns", id=turn_id, session_id=demo.session, input_mode="touch", choice=choice,
              barge_in=False, observed={"question_id": question_id})
    return turn_id


# --- 받는 것: 직행 확인·회고의 보기 버튼 -------------------------------------------------------------------


def test_direct_button_61_seconds_later_is_still_the_direct_answer(http, monkeypatch):
    demo, watch, question = direct_asked(http)
    later(monkeypatch)
    assert session_shows(demo) is None  # 세션 상태의 질문은 60초 그대로(말로는 받지 않는다)
    direct = press(demo, "direct", question.question_id)
    assert (direct.template_id, direct.text) == ("answer.direct", "바로 돌아갈게요. 오후 5시 20분에 도착해요.")
    assert direct.pending_question is None and session_question(demo) is None
    watch.same()  # 직행은 아무것도 바꾸지 않는다
    again = press(demo, "direct", question.question_id)  # 이미 답한 질문의 버튼
    assert (again.template_id, again.text) == GONE
    watch.same()
    watch.check_events()


def test_cancel_button_61_seconds_later_is_still_the_cancel_answer(http, monkeypatch):
    demo, watch, question = direct_asked(http)
    later(monkeypatch)
    cancel = press(demo, "cancel", question.question_id)
    assert cancel.template_id == "answer.direct.cancel" and cancel.pending_question is None
    watch.same()


def test_rating_button_61_seconds_later_is_saved_once(http, monkeypatch):
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    saved = press(demo, "again:" + WOLJEONG, question_id)
    assert (saved.template_id, saved.text) == ("answer.rating", "기억해 둘게요.")
    assert record(demo).ratings == {WOLJEONG: "again"} and session_question(demo) is None
    again = press(demo, "good:" + WOLJEONG, question_id)
    assert (again.template_id, again.text) == GONE and record(demo).ratings == {WOLJEONG: "again"}


def test_rating_skip_button_61_seconds_later_saves_nothing(http, monkeypatch):
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    skipped = press(demo, "skip", question_id)
    assert skipped.template_id == "answer.rating.skip" and record(demo).ratings == {}
    assert session_question(demo) is None


def test_hours_later_the_rating_button_still_works(http, monkeypatch):
    """유효 시간을 늘린 것이 아니라 보지 않는다(시연 중 몇 분을 설명해도 된다)."""
    demo, question_id = rating_asked(http)
    later(monkeypatch, 3 * 3600)
    assert press(demo, "good:" + WOLJEONG, question_id).template_id == "answer.rating"
    assert record(demo).ratings == {WOLJEONG: "good"}


# --- 그대로인 것: 말로 한 답, 다른 질문의 버튼, 승인·mode_switch ------------------------------------------------


def test_spoken_direct_answer_61_seconds_later_is_still_not_taken(http, monkeypatch):
    demo, watch, question = direct_asked(http)
    later(monkeypatch)
    heard = say(demo, "응, 바로 돌아가자.")
    assert heard.template_id != "answer.direct"
    watch.same()


def test_spoken_rating_61_seconds_later_is_still_not_saved(http, monkeypatch):
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    heard = say(demo, "월정교")
    assert heard.template_id != "answer.rating" and record(demo).ratings == {}


def test_a_button_for_another_question_is_not_taken_61_seconds_later(http, monkeypatch):
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    stale = press(demo, "again:" + WOLJEONG, "rating:other-trip")  # 화면에 남은 다른 여행의 버튼
    assert (stale.template_id, stale.text) == GONE and record(demo).ratings == {}


def test_approval_question_touch_61_seconds_later_is_still_expired(http, monkeypatch):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    asked = session_question(demo)
    assert (asked.kind, asked.proposal_id) == ("approve_proposal", p1.id)
    later(monkeypatch)
    gone = press(demo, "approve", asked.question_id)
    assert (gone.template_id, gone.text) == GONE
    assert proposal(p1.id).status == "open"  # 승인은 게이트(버튼 POST decision·말 "응")로만
    watch.same()


def test_leave_question_end_button_61_seconds_later_is_still_expired(http, monkeypatch):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    left = demo.http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": new_id("m"), "mode": "daily"})
    assert left.status_code == 200, left.text
    leave = left.json()["question"]
    assert leave["question_id"] == "mode_switch:" + demo.trip_id
    later(monkeypatch)
    kept = press(demo, "end", leave["question_id"])  # 보기 [종료]: 지나갔으니 여행은 그대로 둔다
    assert (kept.template_id, kept.text) == ("ack.trip_kept", "여행은 그대로 둘게요.")
    assert record(demo).trip.status == "active"
    watch.same()


def test_end_reconfirm_button_61_seconds_later_is_still_expired(http, monkeypatch):
    from test_spec_flow import barge

    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    confirm = barge(demo, "여행 끝내줘")  # 끼어든 종료는 다시 확인한다(end_confirm:)
    assert confirm.template_id == "ask.end_again"
    question_id = confirm.pending_question.question_id
    assert question_id.startswith("end_confirm:")
    later(monkeypatch)
    assert "end" in [c.value for c in confirm.pending_question.choices]
    kept = press(demo, "end", question_id)  # 보기 [종료]: 지나갔으니 여행은 그대로 둔다
    assert (kept.template_id, kept.text) == ("ack.trip_kept", "여행은 그대로 둘게요.")
    assert record(demo).trip.status == "active"
    watch.same()


# --- 순서·동시 도착 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(4))
def test_late_button_and_a_spoken_word_in_any_order(http, monkeypatch, seed):
    """61초 뒤 회고 버튼과 다른 말이 어느 순서로 와도: 말이 먼저면 그 턴이 지나간 질문을 지워 버튼은 받지 않고,
    버튼이 먼저면 한 번 저장한다. 어느 쪽이든 두 번 저장하지 않는다."""
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    replies = {}
    steps = [("touch", lambda: press(demo, "again:" + WOLJEONG, question_id)),
             ("voice", lambda: say(demo, "오늘 날씨 어때?"))]
    random.Random(seed).shuffle(steps)
    for name, step in steps:
        replies[name] = step()
    if steps[0][0] == "touch":
        assert replies["touch"].template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "again"}
    else:
        assert (replies["touch"].template_id, replies["touch"].text) == GONE and record(demo).ratings == {}
    assert session_question(demo) is None


def test_two_late_buttons_arriving_together_save_once(http, monkeypatch):
    demo, question_id = rating_asked(http)
    later(monkeypatch)
    first = post_touch(demo, "again:" + WOLJEONG, question_id)
    second = post_touch(demo, "good:" + WOLJEONG, question_id)
    replies = [spoken(demo, first), spoken(demo, second)]
    saved = [r for r in replies if r.template_id == "answer.rating"]
    assert len(saved) == 1
    assert record(demo).ratings in ({WOLJEONG: "again"}, {WOLJEONG: "good"})
    assert session_question(demo) is None


def test_late_direct_button_after_the_trip_ended_is_not_taken(http, monkeypatch):
    """직행 확인의 버튼도 여행 조건(QUESTION_RULES trip)은 그대로 본다: 그사이 여행이 끝났으면 받지 않는다."""
    demo, watch, question = direct_asked(http)
    end_by_button(demo)  # 회고 질문으로 바뀐다
    later(monkeypatch)
    gone = press(demo, "direct", question.question_id)
    assert gone.template_id != "answer.direct"
    assert record(demo).trip.status == "ended"

