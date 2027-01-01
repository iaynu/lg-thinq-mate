"""서버 ②-B: 질문에 답하는 연산(answer), 모드 확인 질문(mode_switch)과 흐름, 종료 안전장치, 턴 없이 거는 질문(announce).

- 말(answer 의도)과 보기 버튼(터치 턴 choice)이 같은 답 연산(core._op_answer)을 부른다. 반영 잠금 안에서 이 턴이 본
  그 질문(asked_by)이 아직 걸려 있고 여행·모드 버전 조건이 맞을 때만 받고, 같은 연산에서 질문을 지운다.
  유효 시간은 문맥을 읽을 때(말한 시점) 한 번만 본다.
- 여행 모드를 나가는데 진행 중 여행이 있으면 "진행 중인 여행은 그대로 둘까요?"(보기 keep·end)를 건다. "응"은 keep.
- 종료(말로 하는 end_trip, mode_switch의 end)는 확신도 0.9 이상, 끼어들기 아님, 본 질문 일치일 때만. 끼어들기면 재확인.
"""

import asyncio
import itertools
import json

import pytest

import nlu
import schemas as s
import stubs
from app import clock
from app.core import ANNOUNCE_TEXT, PENDING_QUESTION_TTL_S, QUESTION_RULES, Core, _ask_question
from app.events import EventBus
from app.main import fixed_recommend
from app.metrics import MetricStore
from app.pipeline import TEMPLATE_IDS, Pipeline
from app.store import MemoryStore
from gate_helpers import plan

TTL = PENDING_QUESTION_TTL_S
I = s.IntentType
_ids = itertools.count(1)


@pytest.fixture
def at(monkeypatch):
    base = 1000.0  # 정확히 나타나는 값(경계 60초를 부동소수 오차 없이 잰다)

    def move(seconds):
        monkeypatch.setattr(clock, "monotonic", lambda: base + seconds)
    move(0)
    return move


def world(proposal=True):
    """세션 s: 여행 모드 + 후보 목록 + (열린 코스 초안)."""
    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(s.TripCreate(request_id="t-%d" % next(_ids), session_id="s"))
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % next(_ids), base_version=1),
                               fixed_recommend))
    p = plan(core, trip, "plan-%d" % next(_ids)) if proposal else None
    return core, trip, p


def change(core, mode):
    return core.change_mode("s", s.ModeChange(request_id="m-%d" % next(_ids), mode=mode))


class M2:
    """규칙 M2(nlu). intent를 주면 그 의도를 낸다. render 때 hook을 한 번 부른다(반영 직전)."""

    def __init__(self, intent=None, hook=None):
        self.intent, self.hook, self.called = intent, hook, False

    async def understand(self, text, ctx):
        return self.intent if self.intent is not None else await nlu.understand(text, ctx)

    async def render(self, template_id, values):
        if self.hook and not self.called:
            self.called = True
            self.hook(template_id)
        return nlu.render(template_id, values)


def say(core, text="응", observed=None, barge_in=False, intent=None, hook=None):
    turn_id = "v-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=barge_in, observed=observed or s.Observed()))
    m2 = M2(intent, hook)
    asyncio.run(Pipeline(core, m2=lambda: m2).run(turn_id))
    return core.turn_record(turn_id)


def press(core, value, question_id, hook=None, barge_in=False):
    """보기 버튼: 터치 턴(choice + observed.question_id)."""
    turn_id = "b-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="touch",
                                  barge_in=barge_in, choice=value, observed=s.Observed(question_id=question_id)))
    m2 = M2(hook=hook)
    asyncio.run(Pipeline(core, m2=lambda: m2).run(turn_id))
    return core.turn_record(turn_id)


def trip_status(core, trip):
    return core.store.get_trip(trip.id).trip.status


def session_question(core):
    asked = core.store.get_session("s").question
    return asked.question if asked else None


def left_travel(proposal=True):
    """여행 모드에서 버튼으로 일상 모드로 나갔다: mode_switch 질문이 걸려 있다."""
    core, trip, p = world(proposal)
    result = change(core, "daily")
    return core, trip, p, result.question


def answer_intent(value, confidence=1.0, source="llm"):
    return s.Intent(type=I.ANSWER, slots={"value": value}, confidence=confidence, source=source)


# --- mode_switch 질문 걸기: 버튼(턴 없음)과 음성(턴)이 같은 판정·같은 길 --------------------------------


def test_button_leaving_travel_asks_mode_switch_with_announce():
    core, trip, p = world()
    result = change(core, "daily")
    question = result.question
    assert question.kind == "mode_switch" and question.question_id == "mode_switch:" + trip.id
    assert question.target_id == trip.id and [c.value for c in question.choices] == ["keep", "end"]
    asked = core.store.get_session("s").question
    # 턴 없이 건 질문: asked_by는 요청 ID, spoken_by 없음. 오른 모드 버전으로 찍힌다
    assert asked.question == question and asked.spoken_by is None and asked.asked_by.startswith("m-")
    assert asked.mode_version == result.session.mode_version
    [event] = [e for e in core.bus.history("s") if e.type == "mode.changed"][-1:]
    assert event.data.announce.pending_question == question
    assert event.data.announce.text == "진행 중인 여행은 그대로 둘까요?"
    assert core.get_session("s").pending_question == question  # 이벤트를 놓친 화면이 다시 붙어도 그릴 수 있다


def test_voice_leaving_travel_asks_the_same_question_after_the_mode_bump():
    core, trip, p = world()
    record = say(core, "일상 모드로 바꿔줘")
    assert record.reply.template_id == "ack.mode_daily.ask"
    assert record.reply.text == "일상 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?"
    assert record.reply.pending_question.question_id == "mode_switch:" + trip.id
    asked = core.store.get_session("s").question
    assert asked.question == record.reply.pending_question and record.question_outcome == "new"
    assert asked.mode_version == core.get_session("s").mode_version  # 모드 버전이 오른 뒤의 값


def test_no_question_without_trip_or_between_daily_and_care():
    core = Core(MemoryStore(), EventBus(), MetricStore())
    assert change(core, "care").question is None  # 여행 없음
    core, trip, p = world()
    change(core, "care")
    assert change(core, "daily").question is None  # 케어→일상은 묻지 않는다


def test_returning_to_travel_resumes_without_question():
    core, trip, p, question = left_travel()
    say(core, "유지해")
    record = say(core, "여행 모드")
    assert record.reply.template_id == "ack.resume_travel.pending"
    assert record.reply.text == "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 하나 있어요."
    assert record.reply.pending_question is None and session_question(core) is None


def test_button_returning_to_travel_announces_resume():
    core, trip, _, question = left_travel(proposal=False)
    result = change(core, "travel")
    assert result.question is None
    event = [e for e in core.bus.history("s") if e.type == "mode.changed"][-1]
    assert event.data.announce.text == "하던 여행을 이어서 할게요." and event.data.announce.pending_question is None


# --- 한 여행에 한 번만 묻는다 -----------------------------------------------------------------------


def test_kept_trip_is_not_asked_again():
    core, trip, p, question = left_travel()
    record = say(core, "응")
    assert record.reply.template_id == "ack.trip_kept" and core.store.get_trip(trip.id).kept_on_leave
    assert session_question(core) is None
    change(core, "travel")
    again = change(core, "daily")
    assert again.question is None
    event = [e for e in core.bus.history("s") if e.type == "mode.changed"][-1]
    assert event.data.announce.text == "여행은 그대로 둘게요." and event.data.announce.pending_question is None
    change(core, "travel")
    assert say(core, "케어 모드").reply.template_id == "ack.mode_care.kept"


def test_unanswered_question_counts_as_asked_once():
    """주인 결정: 무응답·다른 말이어도 그 여행에는 한 번 물은 것으로 친다. 다음에 나갈 때는 묻지 않고
    "여행은 그대로 둘게요"만(유지로 답한 경우와 같은 문장)."""
    core, trip, p, question = left_travel()
    other = say(core, "추천 그만")  # 다른 말
    assert other.reply.pending_question is None and session_question(core) is None
    assert trip_status(core, trip) == "active" and not core.store.get_trip(trip.id).kept_on_leave
    assert core.store.get_trip(trip.id).asked_on_leave
    change(core, "travel")
    again = change(core, "daily")
    assert again.question is None and session_question(core) is None
    announce = core.bus.history("s")[-1].data.announce
    assert announce.template_id == "ack.trip_kept" and announce.pending_question is None


@pytest.mark.parametrize("answer", ["silence", "keep"])
def test_second_leave_says_the_same_line_whether_unanswered_or_kept(answer):
    """두 번째로 나갈 때(음성): 무응답이었든 유지로 답했든 같은 문장, 질문 없음."""
    core, trip, p, question = left_travel()
    if answer == "keep":
        say(core, "유지해")
    say(core, "여행 모드")
    record = say(core, "케어 모드")
    assert record.reply.template_id == "ack.mode_care.kept" and record.reply.pending_question is None
    assert session_question(core) is None


def test_voice_leave_marks_trip_asked_once():
    core, trip, p = world()
    record = say(core, "일상 모드")
    assert record.reply.pending_question.question_id == "mode_switch:" + trip.id
    assert core.store.get_trip(trip.id).asked_on_leave
    say(core, "여행 모드")
    assert say(core, "일상 모드").reply.pending_question is None


def test_new_trip_is_asked_again():
    core, trip, p, question = left_travel()
    press(core, "end", question.question_id)
    assert trip_status(core, trip) == "ended"
    change(core, "travel")  # 새 여행
    new_trip = core.store.get_trip(core.get_session("s").active_trip_id)
    assert new_trip.trip.id != trip.id and not new_trip.asked_on_leave
    asked = change(core, "daily").question
    assert asked is not None and asked.question_id == "mode_switch:" + new_trip.trip.id


# --- 답: 말과 버튼이 같은 연산 ------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["voice", "button"])
def test_keep_answer(how):
    core, trip, p, question = left_travel()
    record = say(core, "유지해") if how == "voice" else press(core, "keep", question.question_id)
    assert record.reply.template_id == "ack.trip_kept" and record.reply.pending_question is None
    assert trip_status(core, trip) == "active" and core.store.get_trip(trip.id).kept_on_leave
    assert session_question(core) is None
    assert core.store.get_proposal(p.id).status == "open"


@pytest.mark.parametrize("how", ["아니", "끝내줘", "button"])
def test_end_answer(how):
    core, trip, p, question = left_travel()
    record = press(core, "end", question.question_id) if how == "button" else say(core, how)
    assert record.reply.template_id == "ack.end_trip"
    assert trip_status(core, trip) == "ended" and session_question(core) is None
    assert core.get_session("s").mode == "daily"


def test_yes_on_mode_switch_is_not_approval_even_seeing_the_proposal():
    core, trip, p, question = left_travel()
    record = say(core, "응", observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id == "ack.trip_kept"
    assert core.store.get_proposal(p.id).status == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


def test_yes_on_approval_question_still_approves():
    core, trip, p = world()
    turn_id = "a-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  barge_in=False))
    question = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id=p.id)
    core.commit_turn(turn_id, None, s.TurnReply(template_id="ask.approve_proposal", text="이대로 확정할까요?",
                                                pending_question=question),
                     seen=core.turn_context(turn_id).seen_question)
    record = say(core, "응", observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id == "ack.approved" and core.store.get_proposal(p.id).status == "approved"


def test_ambiguous_no_words_do_not_end_the_trip():
    """끝내는 답은 분명한 말만: "됐어"·"싫어"는 되묻는다(되돌릴 수 없다)."""
    for text in ("됐어", "싫어", "나중에"):
        core, trip, p, question = left_travel()
        record = say(core, text)
        assert trip_status(core, trip) == "active", text
        assert record.reply.template_id in ("clarify.unsupported_answer", "clarify.unknown"), text


# --- 종료 안전장치 ---------------------------------------------------------------------------------


def test_barge_in_end_answer_is_reconfirmed(at):
    core, trip, p, question = left_travel()
    at(10)
    record = say(core, "아니", barge_in=True)
    confirm = record.reply.pending_question
    assert record.reply.template_id == "ask.end_again" and confirm.kind == "mode_switch"
    assert confirm.question_id == "end_confirm:" + trip.id != question.question_id  # 나갈 때의 질문과 다른 ID
    assert trip_status(core, trip) == "active"
    assert record.question_outcome == "new"
    at(20)
    assert say(core, "아니").reply.template_id == "ack.end_trip"  # 끼어들기 아닌 분명한 답이면 끝낸다
    assert trip_status(core, trip) == "ended"


def test_barge_in_voice_end_trip_is_reconfirmed_with_mode_switch_question():
    core, trip, p = world()
    record = say(core, "여행 끝내줘", barge_in=True)
    assert record.reply.template_id == "ask.end_again"
    assert record.reply.pending_question.kind == "mode_switch" and trip_status(core, trip) == "active"
    assert say(core, "응").reply.template_id == "ack.trip_kept"  # 재확인에서 "응"은 유지(안전한 쪽)
    assert trip_status(core, trip) == "active"


def test_keep_on_end_confirm_does_not_set_kept_flag():
    """종료 재확인에 "유지"로 답해도 유지 표시를 켜지 않는다. 그 뒤 모드를 나가면 나갈 때의 질문을 한다."""
    core, trip, p = world()
    confirm = say(core, "여행 끝내줘", barge_in=True).reply.pending_question
    assert confirm.question_id == "end_confirm:" + trip.id
    assert press(core, "keep", confirm.question_id).reply.template_id == "ack.trip_kept"
    record = core.store.get_trip(trip.id)
    assert not record.kept_on_leave and not record.asked_on_leave
    assert change(core, "daily").question.question_id == "mode_switch:" + trip.id


def test_barge_in_button_end_ends_the_trip():
    """보기 버튼 터치 턴에는 끼어들기 재확인을 적용하지 않는다(barge_in=true로 와도 [종료]는 끝낸다)."""
    core, trip, p, question = left_travel()
    record = press(core, "end", question.question_id, barge_in=True)
    assert record.reply.template_id == "ack.end_trip" and trip_status(core, trip) == "ended"


def test_barge_in_button_end_on_end_confirm_ends_the_trip():
    core, trip, p = world()
    confirm = say(core, "여행 끝내줘", barge_in=True).reply.pending_question
    record = press(core, "end", confirm.question_id, barge_in=True)
    assert record.reply.template_id == "ack.end_trip" and trip_status(core, trip) == "ended"


def test_answer_op_last_defense_still_refuses_spoken_barge_in_end():
    """route를 지나쳐도(답 연산을 바로 부르는 경우) 말 턴의 끼어들기 종료는 답 연산이 받지 않는다."""
    core, trip, p, question = left_travel()
    turn_id = "v-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text="아니", barge_in=True))
    seen = core.turn_context(turn_id).seen_question
    with pytest.raises(Exception):
        core.commit_turn(turn_id, None, s.TurnReply(template_id="ack.end_trip", text="."), session_level=True,
                         apply=lambda ops: ops.answer(seen, "end", lambda t: None), seen=seen)
    assert trip_status(core, trip) == "active"


@pytest.mark.parametrize("confidence,ended", [(0.89, False), (0.9, True)])
def test_end_answer_needs_confidence(confidence, ended):
    core, trip, p, question = left_travel()
    # 종료 경계(0.9)를 본다. LLM 경로는 서버가 0.8 이하로 묶으므로(LLM PR 2) 규칙 의도로 넣는다.
    record = say(core, "말", intent=answer_intent("end", confidence, source="rule"))
    assert trip_status(core, trip) == ("ended" if ended else "active")
    if not ended:  # 여행 유지, 끼어들기와 똑같이 종료 재확인 질문을 건다
        assert record.reply.template_id == "ask.end_again"
        assert record.reply.pending_question.question_id == "end_confirm:" + trip.id
        assert session_question(core) == record.reply.pending_question
        assert say(core, "아니").reply.template_id == "ack.end_trip"  # 분명한 답이면 끝낸다
        assert trip_status(core, trip) == "ended"


@pytest.mark.parametrize("confidence,ended", [(0.89, False), (0.9, True)])
def test_voice_end_trip_needs_confidence(confidence, ended):
    core, trip, p = world()
    intent = s.Intent(type=I.END_TRIP, confidence=confidence, source="rule")  # 경계를 본다(LLM은 0.8 이하로 묶임)
    record = say(core, "말", intent=intent)
    assert trip_status(core, trip) == ("ended" if ended else "active")
    if not ended:
        assert record.reply.template_id == "ask.end_again"
        assert record.reply.pending_question.question_id == "end_confirm:" + trip.id


def test_no_spoken_end_phrase_in_system_sentences():
    """안내 문장에 종료 문구를 소리 내어 말하지 않는다("끝내려면 '여행 끝내줘'라고 말해 주세요" 금지)."""
    for template_id in TEMPLATE_IDS:
        text = nlu.render(template_id, {"first": "A", "second": "B", "rank": 1, "name": "C",
                                          "readback": "도착은 오후 3시까지", "theme": "D", "home": "오후 3시",
                                          "place": "G", "eta": "오후 5시", "direct": "오후 5시", "drive": "10",
                                          "stay": "20", "wait": "5", "limit": "오후 4시", "arrive": "오후 3시"})
        assert "끝내줘" not in text and "끝내려면" not in text, template_id
    assert all("끝내줘" not in text for text in ANNOUNCE_TEXT.values())


# --- 구조: 처리 중 상태가 바뀐 뒤 도착한 "끝내" ---------------------------------------------------------


def test_end_after_mode_round_trip_during_processing_does_not_end():
    """Fable: 처리 중 모드가 일상→여행→일상으로 돌아온 뒤 반영된 "아니"가 여행을 끝내면 안 된다.
    문맥을 읽을 때의 질문으로만 판정하지 않고, 반영 잠금 안에서 본 그 질문이 아직 걸려 있는지 본다."""
    core, trip, p, question = left_travel()

    def round_trip(_template_id):
        change(core, "travel")
        change(core, "daily")  # 여행당 한 번이라 다시 묻지 않는다
    record = say(core, "아니", hook=round_trip)
    assert trip_status(core, trip) == "active"
    assert record.reply.template_id == "ack.trip_kept" and record.reply.pending_question is None
    assert session_question(core) is None


def test_end_after_same_question_reasked_by_other_path_does_not_end():
    """처리 중 같은 모양의 mode_switch 질문이 다른 경로로 새로 걸렸으면(다른 인스턴스) 그 턴의 "아니"는 받지 않는다."""
    core, trip, p, question = left_travel()

    def reasked(_template_id):
        change(core, "travel")
        change(core, "daily")
        with core.store.transaction():
            w = core._work()
            _ask_question(w, "s", question, asked_by="other-path", spoken_by=None)
            w.commit(core.bus, core.metrics)
    record = say(core, "아니", hook=reasked)
    assert trip_status(core, trip) == "active"
    assert record.reply.template_id == "ack.trip_kept" and record.reply.pending_question is None
    assert session_question(core) == question  # 그 턴이 본 적 없는 새 질문은 남는다


def test_end_after_mode_returned_to_travel_does_not_end():
    core, trip, p, question = left_travel()
    record = say(core, "아니", hook=lambda _t: change(core, "travel"))
    assert trip_status(core, trip) == "active" and record.reply.template_id == "ack.trip_kept"
    assert core.get_session("s").mode == "travel"


def test_button_end_after_question_replaced_does_not_end():
    core, trip, p, question = left_travel()

    def replaced(_template_id):
        change(core, "travel")
        change(core, "care")
    record = press(core, "end", question.question_id, hook=replaced)
    assert trip_status(core, trip) == "active" and record.reply.template_id == "ack.trip_kept"


# --- 유효 시간 경계(말한 시점 기준) ----------------------------------------------------------------------


@pytest.mark.parametrize("second,ended", [(TTL - 1, True), (TTL, True), (TTL + 1, False)])
def test_end_answer_ttl_boundary(at, second, ended):
    core, trip, p, question = left_travel()
    at(second)
    record = say(core, "아니")
    assert trip_status(core, trip) == ("ended" if ended else "active")
    if not ended:  # 지나간 질문의 답: 여행 유지, 종료 문구 없이
        assert record.reply.template_id == "ack.trip_kept"


def test_time_is_judged_when_spoken_not_when_committed(at):
    """59초에 말한 "아니"는 반영이 70초여도 받는다(시간 조건은 문맥을 읽을 때 한 번)."""
    core, trip, p, question = left_travel()
    at(TTL - 1)
    say(core, "아니", hook=lambda _t: at(70))
    assert trip_status(core, trip) == "ended"


# --- 보기 버튼 -------------------------------------------------------------------------------------


def test_old_keep_button_after_trip_ended_says_question_gone():
    """여행이 이미 끝난 뒤 옛 [유지]: "여행은 그대로 둘게요"가 아니라 "그 질문은 이미 지나갔어요"."""
    core, trip, p, question = left_travel()
    press(core, "end", question.question_id)
    record = press(core, "keep", question.question_id)
    assert record.reply.template_id == "clarify.question_gone" and trip_status(core, trip) == "ended"


def test_yes_after_mode_change_dropped_question_is_not_read_as_mode_switch_answer():
    """일상에서 여행으로 돌아와(질문은 모드 변경으로 버려짐) "변경안이 하나 있어요" 뒤의 "응"은 지나간
    mode_switch의 답("여행은 그대로 둘게요")으로 읽지 않는다. 만료로 버려졌을 때만 그 지름길을 쓴다."""
    core, trip, p, question = left_travel()
    back = say(core, "여행 모드")
    assert back.reply.template_id == "ack.resume_travel.pending"
    record = say(core, "응", observed=s.Observed(proposal_id=p.id))
    assert record.reply.template_id == "ask.confirm_course"  # 변경안 확정 흐름(승인 확인 질문)으로 간다


def test_yes_after_expired_mode_switch_is_read_as_its_answer(at):
    core, trip, p, question = left_travel()
    at(TTL + 1)
    assert say(core, "응").reply.template_id == "ack.trip_kept"
    assert trip_status(core, trip) == "active"


def _three_places(core, put=None):
    """GET 세션·PUT 응답·마지막 mode.changed의 pending_question."""
    events = [e for e in core.bus.history("s") if e.type == "mode.changed"]
    got = core.get_session("s").pending_question
    return got, (put.session.pending_question if put else got), events[-1].data.session.pending_question


def test_pending_question_is_the_same_everywhere_button():
    core, trip, p = world()
    put = change(core, "daily")
    get, put_q, event_q = _three_places(core, put)
    assert get == put_q == event_q == put.question and get.question_id == "mode_switch:" + trip.id


def test_pending_question_is_the_same_everywhere_voice():
    core, trip, p = world()
    record = say(core, "일상 모드")
    get, _put, event_q = _three_places(core)
    assert get == event_q == record.reply.pending_question and get is not None


def test_pending_question_is_null_everywhere_without_question():
    core, trip, p, question = left_travel()
    say(core, "유지해")
    put = change(core, "care")  # 일상↔케어는 묻지 않는다
    assert _three_places(core, put) == (None, None, None)
    put = change(core, "travel")
    assert _three_places(core, put) == (None, None, None)


def test_stale_question_id_button_is_refused():
    core, trip, p, question = left_travel()
    record = press(core, "end", "mode_switch:trip-old")
    assert trip_status(core, trip) == "active" and record.reply.template_id == "ack.trip_kept"
    assert session_question(core) == question  # 지금 걸린 질문은 그대로


def test_button_with_value_not_in_choices_is_not_accepted():
    core, trip, p, question = left_travel()
    record = press(core, "maybe", question.question_id)
    assert record.reply.template_id == "clarify.unsupported_answer"
    assert trip_status(core, trip) == "active" and session_question(core) == question


def test_button_without_question_is_refused():
    core, trip, p, question = left_travel()
    say(core, "유지해")
    record = press(core, "end", question.question_id)
    assert record.reply.template_id == "ack.trip_kept" and trip_status(core, trip) == "active"


def test_choice_skips_m2():
    core, trip, p, question = left_travel()

    class Broken:
        async def understand(self, text, ctx):
            raise AssertionError("보기 버튼은 M2 understand를 부르지 않는다")

        async def render(self, template_id, values):
            return nlu.render(template_id, values)
    turn_id = "b-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="touch",
                                  barge_in=False, choice="keep", observed=s.Observed(question_id=question.question_id)))
    asyncio.run(Pipeline(core, m2=lambda: Broken()).run(turn_id))
    assert core.turn_record(turn_id).reply.template_id == "ack.trip_kept"


# --- 표·문장·유출 ----------------------------------------------------------------------------------


def test_rules_table_names_new_kinds():
    for kind in ("mode_switch", "place_confirm"):
        assert QUESTION_RULES[kind] == ("trip", "mode")
    assert QUESTION_RULES["rating"] == ("mode",)  # 1.6: 회고는 여행 종료 뒤(target_id = 끝난 여행 ID)


def test_announce_sentences_match_m2_templates():
    stub = stubs.load("m2")
    for template_id, text in ANNOUNCE_TEXT.items():
        assert nlu.render(template_id, {}) == text and stub.render(template_id, {}) == text


INTERNAL = {"asked_by", "asked_at", "spoken_by", "question_outcome", "seen_question", "kept_on_leave",
            "list_version_at_ask"}


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def test_no_clock_or_internal_fields_leak(at):
    at(12345.678)
    core, trip, p, question = left_travel()
    state = core.get_session("s").model_dump(mode="json")
    assert set(state["pending_question"]) == set(s.PendingQuestion.model_fields)
    dumps = [state, change(core, "care").model_dump(mode="json")]
    dumps += [e.model_dump(mode="json") for e in core.bus.history("s")]
    dumps += [m.model_dump(mode="json") for m in core.metrics.all()]
    monotonic = str(clock.monotonic())[:6]
    for dump in dumps:
        assert not INTERNAL & set(_keys(dump))
        assert monotonic not in json.dumps(dump)
