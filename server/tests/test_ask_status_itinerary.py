"""상태 묻기(ask_status what=itinerary): "얼마나 남았어"·"몇 시에 도착해"에 저장된 확정 일정 값으로 한 문장으로 답한다.

STUB_MODE=m3,m7, 시연 시계 TRAVEL_SIM_START. 숫자는 저장된 Stop.arrive·Itinerary.return_eta 그대로(app.times.label 모양)."""

import pytest

import schemas as s
from app import main
from app import times
from nlu import rules
from nlu.understand import understand_rules
from test_drive import depart, stored
from test_mvp_demo import Demo
from test_mvp_flow import confirmed_outdoor_course, demo_server, http  # noqa: F401

PHRASES = rules.STATUS_ITINERARY_PHRASES
TRIP = s.UnderstandContext(session_id="s", trip_id="t", mode="travel")


def label(at):
    return times.label(at.strftime("%H:%M"))


@pytest.mark.parametrize("text", PHRASES)
def test_the_closed_phrases_are_a_read_only_itinerary_question(text):
    intent = understand_rules(text, TRIP)
    assert intent is not None and intent.type == s.IntentType.ASK_STATUS
    assert intent.slots == {"what": "itinerary"} and intent.confidence == 1.0


@pytest.mark.parametrize("text", ["얼마나 남았어 그리고 출발해", "몇 시에 도착해서 뭐 해", "남았어", "도착해", "다음은 월정교야",
                                  "몇 시야", "집에 갈래"])
def test_other_words_are_not_taken_as_the_status_question(text):
    intent = understand_rules(text, TRIP)
    assert intent is None or not (intent.type == s.IntentType.ASK_STATUS and intent.slots.get("what") == "itinerary")


@pytest.mark.pipeline
def test_the_answer_uses_the_stored_next_stop_and_return_times(http):
    demo = confirmed_outdoor_course(http)
    _, itinerary = stored(demo)
    first = itinerary.stops[0]
    reply = demo.say("얼마나 남았어")
    assert reply.template_id == "status.itinerary.next_home"
    assert "다음은" in reply.text and "예정이에요" in reply.text
    assert label(first.arrive) in reply.text and label(itinerary.return_eta) in reply.text
    assert (first.place.name if first.place else first.place_id).split()[0] in reply.text
    assert reply.pending_question is None


@pytest.mark.pipeline
@pytest.mark.parametrize("text", ["몇 시에 도착해", "언제 도착해", "귀가 몇 시야", "다음은 어디야"])
def test_the_other_phrases_get_the_same_sentence(http, text):
    demo = confirmed_outdoor_course(http)
    base = demo.say("얼마나 남았어")
    assert demo.say(text).text == base.text


@pytest.mark.pipeline
def test_after_a_departure_the_next_stop_moves_on(http):
    demo = confirmed_outdoor_course(http)
    assert depart(demo, "dp-1", base_version=1).status_code == 200
    _, itinerary = stored(demo)
    second = itinerary.stops[1]
    reply = demo.say("몇 시에 도착해")
    assert label(itinerary.return_eta) in reply.text
    assert (second.place.name if second.place else second.place_id).split()[0] in reply.text


@pytest.mark.pipeline
def test_after_the_last_stop_only_the_home_time_is_told(http):
    demo = confirmed_outdoor_course(http)
    assert depart(demo, "dp-1", base_version=1).status_code == 200
    assert depart(demo, "dp-2").status_code == 200
    _, itinerary = stored(demo)
    reply = demo.say("얼마나 남았어")
    assert reply.template_id == "status.itinerary.home" and label(itinerary.return_eta) in reply.text
    assert "다음은" not in reply.text


def test_a_passed_arrival_time_is_not_told():
    from app import status
    from datetime import datetime, timedelta

    class Place:
        name = "월정교"

    class Stop:
        place_id, place = "p1", Place()

        def __init__(self, arrive):
            self.arrive = arrive

    class Itin:
        def __init__(self, stops, home):
            self.stops, self.return_eta = stops, home

    class Trip:
        progress = None

    class Ctx:
        trip = Trip()

        def __init__(self, itinerary, now):
            self.itinerary, self.trip_now, self.now = itinerary, now, now

    now = datetime(2026, 12, 19, 15, 0)
    past, future = now - timedelta(minutes=5), now + timedelta(hours=3)
    assert status.plan(Ctx(Itin([Stop(past)], future), now)).template_id == "status.itinerary.next_late_home"
    assert status.plan(Ctx(Itin([Stop(past)], past), now)).template_id == "status.itinerary.next_only"
    assert status.plan(Ctx(Itin([Stop(future)], past), now)).template_id == "status.itinerary.next"
    assert status.plan(Ctx(Itin([Stop(future)], future), now)).template_id == "status.itinerary.next_home"
    assert status.plan(Ctx(None, now)).template_id == "status.itinerary.none"
    assert status.plan(Ctx(Itin([], future), now)).template_id == "status.itinerary.none"


@pytest.mark.pipeline
def test_without_a_confirmed_course_it_says_so(http):
    demo = Demo(http)
    reply = demo.say("얼마나 남았어")
    assert reply.template_id in ("status.itinerary.none", "need_trip")
    if reply.template_id == "status.itinerary.none":
        assert "확정한 코스가 없어요" in reply.text


def test_the_new_sentences_fit_the_pregen_time_format():
    from nlu.templates import render
    text = render("status.itinerary.next_home", {"name": "월정교", "arrive": times.label("15:10"), "home": times.label("18:40")})
    assert text == "다음은 월정교예요. 오후 3시 10분에 도착 예정이에요. 귀가는 오후 6시 40분 예정이에요."
    assert render("status.itinerary.next_only", {"name": "월정교"}) == "다음은 월정교예요."
    assert render("status.itinerary.next_only", {"name": "대릉원"}) == "다음은 대릉원이에요."


# --- 동행 답(가족): 계약·규칙 변경 없이 지금 동작을 시험으로 고정 -----------------------------------------------

COMPANIONS_Q = s.PendingQuestion(question_id="prep:t1:companions", kind="condition_value", condition_key="companions")


@pytest.mark.parametrize("text, value", [
    ("남편이랑", "family"), ("아내랑", "family"), ("와이프랑", "family"), ("남편이랑 가요", "family"),
    ("남편이랑 둘이", "friends"), ("와이프랑 둘이", "friends"), ("둘이서", "friends"), ("커플 여행", "friends"),
    ("가족이랑", "family"), ("혼자", "solo"),
])
def test_companion_answers_stay_as_they_are(text, value):
    """"남편이랑·아내랑·와이프랑"은 family 그대로, "둘이"가 붙으면 friends(#258). 바뀌면 이 시험이 알린다."""
    ctx = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=COMPANIONS_Q)
    intent = understand_rules(text, ctx)
    assert intent is not None and intent.type == s.IntentType.ANSWER and intent.slots == {"value": value}, text
