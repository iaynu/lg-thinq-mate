"""서버 ① 세션·모드: 세션 상태, GET·PUT, mode.changed, 모드 검사(버튼·음성 같은 규칙), 질문 유효 조건, 음성 규칙."""

import asyncio
import itertools

import pytest

import nlu
import schemas as s
from app.core import Core
from app.errors import ApiError
from app.events import EventBus
from app.main import fixed_summary
from app.metrics import MetricStore
from app.pipeline import Pipeline
from app.store import MemoryStore
from gate_helpers import condition, plan

_ids = itertools.count(1)


def new_core():
    return Core(MemoryStore(), EventBus(), MetricStore())


def mode_events(core, session="s"):
    return [e for e in core.bus.history(session) if e.type == "mode.changed"]


def change(core, session, mode, request_id=None):
    return core.change_mode(session, s.ModeChange(request_id=request_id or "m-%d" % next(_ids), mode=mode))


def world():
    """세션 s: 여행(travel) + 후보 목록 v1 + 열린 코스 초안."""
    core = new_core()
    trip = core.create_trip(s.TripCreate(request_id="t-%d" % next(_ids), session_id="s"))
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec-%d" % next(_ids), base_version=1),
                               __import__("app.main", fromlist=["fixed_recommend"]).fixed_recommend))
    proposal = plan(core, trip, "plan-%d" % next(_ids))
    return core, trip, proposal


def raises_invalid_state(fn):
    with pytest.raises(ApiError) as failed:
        fn()
    assert failed.value.code == s.ErrorCode.INVALID_STATE
    return failed.value


# --- 세션 상태 --------------------------------------------------------------------------


def test_first_seen_session_is_daily_and_registered():
    core = new_core()
    state = core.get_session("new-session")
    assert (state.mode, state.mode_version, state.active_trip_id) == ("daily", 1, None)
    assert core.get_session("new-session") == state  # 등록됐다: updated_at까지 같다
    assert core.store.get_session("new-session").mode == "daily"


def test_sessions_do_not_mix():
    core = new_core()
    change(core, "a", "care")
    assert core.get_session("a").mode == "care" and core.get_session("b").mode == "daily"
    assert [e.session_id for e in mode_events(core, "a")] == ["a"] and mode_events(core, "b") == []


# --- PUT mode ---------------------------------------------------------------------------


def test_same_mode_changes_nothing():
    core = new_core()
    result = change(core, "s", "daily")
    assert result.session.mode == "daily" and result.session.mode_version == 1 and result.trip is None
    assert mode_events(core) == []


def test_different_mode_changes_at_once_and_publishes():
    core = new_core()
    result = change(core, "s", "care")
    assert (result.session.mode, result.session.mode_version) == ("care", 2)
    [event] = mode_events(core)
    assert event.data.previous_mode == "daily" and event.data.session.mode == "care"
    assert event.data.session.mode_version == 2 and event.data.announce is None


def test_to_travel_starts_a_trip_when_there_is_none():
    core = new_core()
    result = change(core, "s", "travel")
    assert result.session.mode == "travel" and result.trip is not None and result.trip.status == "active"
    assert result.session.active_trip_id == result.trip.id
    [event] = mode_events(core)
    assert event.data.session.active_trip_id == result.trip.id  # 이벤트가 이미 새 여행을 가리킨다


def test_to_travel_keeps_the_trip_that_is_already_running():
    core, trip, _ = world()
    change(core, "s", "care")
    back = change(core, "s", "travel")
    assert back.trip.id == trip.id and back.session.mode_version == 4
    assert [t.trip.id for t in core.store.trips_for_session("s")] == [trip.id]  # 새 여행을 만들지 않았다


def test_leaving_travel_keeps_the_trip_and_open_proposal():
    core, trip, proposal = world()
    result = change(core, "s", "daily")
    # 서버 ②-B: 진행 중 여행이 있으면 여행을 둘지 묻는다(mode_switch). 묻기만 하고 여행·변경안은 그대로다.
    assert result.trip.id == trip.id and result.question.kind == "mode_switch" and result.question.target_id == trip.id
    assert core.store.get_proposal(proposal.id).status == "open"  # 모드를 나가도 변경안을 닫지 않는다
    assert core.get_session("s").active_trip_id == trip.id


def test_put_mode_is_idempotent_by_request_id():
    core = new_core()
    first = change(core, "s", "care", "same")
    again = change(core, "s", "care", "same")
    assert again.replayed is True and again.session == first.session
    assert len(mode_events(core)) == 1  # 재전송은 이벤트를 다시 내지 않는다
    with pytest.raises(ApiError) as reused:
        change(core, "s", "daily", "same")
    assert reused.value.code == s.ErrorCode.REQUEST_ID_REUSED


# --- 여행 시작·종료가 모드를 따라간다 -----------------------------------------------------


def test_post_trip_sets_travel_and_end_returns_to_daily():
    core = new_core()
    trip = core.create_trip(s.TripCreate(request_id="t1", session_id="s"))
    state = core.get_session("s")
    assert (state.mode, state.active_trip_id, state.mode_version) == ("travel", trip.id, 2)
    core.end_trip(trip.id, s.TripEnd(request_id="e1"), fixed_summary)
    state = core.get_session("s")
    assert (state.mode, state.active_trip_id, state.mode_version) == ("daily", None, 3)
    assert [e.data.session.mode for e in mode_events(core)] == ["travel", "daily"]


def test_end_trip_while_in_care_keeps_care():
    core, trip, _ = world()
    change(core, "s", "care")
    core.end_trip(trip.id, s.TripEnd(request_id="e1"), fixed_summary)
    state = core.get_session("s")
    assert state.mode == "care" and state.active_trip_id is None


# --- 모드 검사: 버튼(REST)과 core 연산 ----------------------------------------------------


@pytest.mark.parametrize("mode", ["care", "daily"])
def test_rest_state_changes_are_refused_outside_travel(mode):
    core, trip, proposal = world()
    change(core, "s", mode)
    ledger = core.get_ledger(trip.id)
    before = (ledger.version, core.store.get_trip(trip.id).trip.list_version)

    raises_invalid_state(lambda: core.patch_conditions(trip.id, s.ConditionPatch(
        request_id="p", base_version=ledger.version, set=[condition("place_type", "전시")])))
    raises_invalid_state(lambda: asyncio.run(core.recommend(
        trip.id, s.RecommendRequest(request_id="r", base_version=ledger.version), lambda _l: [])))
    raises_invalid_state(lambda: asyncio.run(core.create_itinerary(
        s.ItineraryCreate(request_id="i", trip_id=trip.id, candidate_ids=["candidate-stub-1"], list_version=1),
        lambda *_: None)))
    raises_invalid_state(lambda: asyncio.run(core.revert(
        trip.id, s.RevertRequest(request_id="v", base_version=0), lambda *_: None)))
    for decision in ("approve", "reject", "hold"):
        raises_invalid_state(lambda: core.decide(proposal.id, "d-" + decision, 0, decision, "touch", "fp-" + decision))

    assert (core.get_ledger(trip.id).version, core.store.get_trip(trip.id).trip.list_version) == before
    assert core.store.get_proposal(proposal.id).status == "open"  # 상태 불변
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


def test_reads_and_end_trip_do_not_depend_on_mode():
    core, trip, _ = world()
    change(core, "s", "daily")
    assert core.get_ledger(trip.id).version == 1  # 조회
    core.end_trip(trip.id, s.TripEnd(request_id="e1"), fixed_summary)  # 종료
    assert core.store.get_trip(trip.id).trip.status == "ended"


def test_back_in_travel_the_same_requests_work_again():
    core, trip, proposal = world()
    change(core, "s", "daily")
    change(core, "s", "travel")
    assert core.patch_conditions(trip.id, s.ConditionPatch(
        request_id="p", base_version=1, set=[condition("place_type", "전시")])).version == 2


# --- 질문 유효 조건: 모드가 바뀌면 이전 질문은 버린다 -------------------------------------------


def turn(core, text="응", observed=None):
    turn_id = "q-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text=text, barge_in=False, observed=observed or s.Observed()))
    return turn_id


def ask(core, proposal_id):
    question = s.PendingQuestion(question_id="ask.approve_proposal", kind="approve_proposal", proposal_id=proposal_id)
    asker = turn(core)
    core.commit_turn(asker, None, s.TurnReply(template_id="ask.approve_proposal", text="확정할까요?",
                                              pending_question=question), seen=core.turn_context(asker).seen_question)
    return question


def test_question_is_dropped_when_mode_changed():
    core, trip, proposal = world()
    question = ask(core, proposal.id)
    assert core.turn_context(turn(core)).pending_question == question
    change(core, "s", "care")
    ctx = core.turn_context(turn(core))
    # 승인 질문은 버려지고, 여행 모드를 나가며 건 mode_switch 질문으로 바뀌었다(서버 ②-B)
    assert ctx.pending_question.kind == "mode_switch" and ctx.mode == "care"
    change(core, "s", "travel")  # 돌아와도 되살아나지 않는다(승인 질문도, mode_switch 질문도)
    ctx = core.turn_context(turn(core))
    assert ctx.pending_question is None and ctx.dropped_question == "mode_changed"


def test_every_question_kind_has_the_mode_rule():
    from app.core import QUESTION_RULES

    assert all("mode" in rules for rules in QUESTION_RULES.values())


# --- 승인 게이트의 셋째 겹: 질문이 되살아나도 일상 모드에서는 승인할 수 없다 ------------------------


def say(core, text, observed=None, hook=None):
    turn_id = turn(core, text, observed)

    class M2:
        async def understand(self, text_, ctx):
            return await nlu.understand(text_, ctx)

        async def render(self, template_id, values):
            if hook:
                hook(template_id)
            return nlu.render(template_id, values)

    asyncio.run(Pipeline(core, m2=lambda: M2()).run(turn_id))
    return core.turn_record(turn_id).reply


def test_revived_approval_question_cannot_approve_in_daily_mode():
    """승인 질문이 걸린 채 버튼으로 일상 모드가 되고, 처리 중이던 턴이 질문을 유지한 채 반영된다.
    서버 ②-A부터 늦게 반영된 "유지"는 질문을 되살리지 않는다(세션 질문 없음). 그래도 "응"이 승인이 되지
    않는 것은 그대로다(게이트가 세션 모드를 직접 본다)."""
    core, trip, proposal = world()
    question = ask(core, proposal.id)

    # 처리 중인 턴(알아듣지 못한 말: 질문 유지)이 문장을 만드는 사이에 버튼으로 일상 모드로 바뀐다.
    flipped = []

    def button_switches_to_daily(template_id):
        if not flipped:
            flipped.append(change(core, "s", "daily"))

    reply = say(core, "음 그러니까 그게", hook=button_switches_to_daily)
    # 들리는 문장은 유지 문장이지만 버려진 질문은 응답에서 뺀다(응답의 질문 = 서버가 기다리는 질문)
    assert flipped and reply.pending_question is None and question is not None
    kept = max((r for r in core.store.turns_for_session("s") if r.applied_seq), key=lambda r: r.applied_seq)
    assert kept.question_outcome == "keep_dropped"  # 모드가 바뀌어 되살리지 않았다
    # 버튼이 건 mode_switch 질문은 그 턴이 본 적 없는 질문이라 남는다(승인 질문은 되살아나지 않았다)
    assert core.store.get_session("s").question.question.kind == "mode_switch"

    # 말로 "응": mode_switch가 걸려 있으니 승인이 아니라 여행 유지 답이다(승인 충돌 방지 첫째 겹).
    answer = say(core, "응", observed=s.Observed(proposal_id=proposal.id))
    assert answer.template_id == "ack.trip_kept" and answer.pending_question is None
    assert core.store.get_proposal(proposal.id).status == "open"
    # 질문이 없어진 뒤의 "응": 여행 모드 밖이라 승인하지 않고 모드 안내로 답한다.
    answer = say(core, "응", observed=s.Observed(proposal_id=proposal.id))
    assert answer.template_id == "error.travel_only" and answer.pending_question is None
    assert core.store.get_proposal(proposal.id).status == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0

    # 게이트 자체도 거절한다(route를 거치지 않는 경로: 버튼, 늦게 도착한 턴).
    raises_invalid_state(lambda: core.decide(proposal.id, "late", 0, "approve", "voice", "fp-late"))
    assert core.store.get_proposal(proposal.id).status == "open"


def test_turn_race_gate_blocks_approval_that_route_allowed():
    """route가 여행 모드라고 보고 승인을 계획한 뒤, 반영 직전에 일상 모드가 되면 게이트가 막는다(말로 안내)."""
    core, trip, proposal = world()
    ask(core, proposal.id)
    flipped = []

    def switch_before_commit(template_id):
        if template_id == "ack.approved" and not flipped:
            flipped.append(change(core, "s", "daily"))

    reply = say(core, "응", observed=s.Observed(proposal_id=proposal.id), hook=switch_before_commit)
    assert flipped and reply.template_id == "error.invalid_state"  # 반영 중 INVALID_STATE → 말로 바꿈
    assert core.store.get_proposal(proposal.id).status == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


# --- 음성: 모드 의도 ----------------------------------------------------------------------


@pytest.mark.parametrize("text,mode", [
    ("일상 모드로 바꿔줘", "daily"), ("케어 모드", "care"), ("케어 모드로 바꿔줘", "care"),
    ("여행 모드 꺼줘", "daily"),
])
def test_voice_leaves_travel_but_keeps_the_trip(text, mode):
    core, trip, proposal = world()
    reply = say(core, text)
    # 서버 ②-B: 진행 중 여행이 있으니 모드를 바꾸며 여행을 둘지 묻는다
    assert reply.template_id == {"daily": "ack.mode_daily.ask", "care": "ack.mode_care.ask"}[mode]
    assert reply.pending_question.kind == "mode_switch"
    state = core.get_session("s")
    assert state.mode == mode and state.active_trip_id == trip.id  # "여행 모드 꺼줘"는 여행 종료가 아니다
    assert core.store.get_trip(trip.id).trip.status == "active"
    assert core.store.get_proposal(proposal.id).status == "open"


def test_voice_start_travel_starts_a_trip_from_daily():
    core = new_core()
    reply = say(core, "여행 모드")
    assert reply.template_id == "ack.start_travel"
    state = core.get_session("s")
    assert state.mode == "travel" and state.active_trip_id is not None


def test_voice_set_mode_to_same_mode_says_already():
    core = new_core()
    assert say(core, "일상 모드로 바꿔줘").template_id == "ack.already_set"
    assert core.get_session("s").mode_version == 1 and mode_events(core) == []


def test_voice_start_travel_resumes_the_kept_trip():
    core, trip, _ = world()
    say(core, "케어 모드")
    say(core, "여행 모드 켜줘")
    state = core.get_session("s")
    assert state.mode == "travel" and state.active_trip_id == trip.id


def test_voice_end_trip_ends_it_and_returns_to_daily():
    core, trip, _ = world()
    reply = say(core, "여행 끝내줘")
    assert reply.template_id == "ack.end_trip"
    assert core.store.get_trip(trip.id).trip.status == "ended"
    assert core.get_session("s").mode == "daily"


@pytest.mark.parametrize("text", ["응", "추천해줘", "1번", "아까 코스로"])
def test_voice_travel_only_requests_are_refused_outside_travel(text):
    core, trip, proposal = world()
    change(core, "s", "daily")
    assert say(core, "유지해").template_id == "ack.trip_kept"  # 모드를 나가며 건 mode_switch 질문에 먼저 답한다
    reply = say(core, text)
    if reply.template_id == "error.travel_only":
        assert reply.text == "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요."
    else:  # 규칙에 없는 말은 되묻는다(추천해줘는 LLM 자리)
        assert reply.template_id in ("clarify.unknown", "clarify.no_question")
    assert core.store.get_proposal(proposal.id).status == "open"
    assert core.store.get_trip(trip.id).trip.itinerary_version == 0


# --- HTTP ---------------------------------------------------------------------------------


def test_http_session_and_mode_routes():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    session_id = "http-mode-session"
    first = client.get("/v1/sessions/" + session_id).json()
    assert (first["mode"], first["mode_version"], first["active_trip_id"]) == ("daily", 1, None)

    body = {"request_id": "http-mode-1", "mode": "travel"}
    result = client.put("/v1/sessions/%s/mode" % session_id, json=body).json()
    assert result["session"]["mode"] == "travel" and result["session"]["mode_version"] == 2
    assert result["trip"]["status"] == "active" and result["replayed"] is False
    again = client.put("/v1/sessions/%s/mode" % session_id, json=body).json()
    assert again["replayed"] is True and again["session"] == result["session"]
    assert client.get("/v1/sessions/" + session_id).json()["active_trip_id"] == result["trip"]["id"]

    # 여행 모드 밖의 버튼은 INVALID_STATE(409)
    client.put("/v1/sessions/%s/mode" % session_id, json={"request_id": "http-mode-2", "mode": "care"})
    trip_id = result["trip"]["id"]
    refused = client.patch("/v1/trips/%s/conditions" % trip_id, json={
        "request_id": "http-patch", "base_version": 1,
        "set": [{"key": "place_type", "value": "전시", "scope": "trip", "source": "touch"}]})
    assert refused.status_code == 409 and refused.json()["code"] == "INVALID_STATE"
    client.post("/v1/trips/%s/end" % trip_id, json={"request_id": "http-end"})


@pytest.mark.parametrize("text", ["이제 집에 갈게", "오늘은 여기까지 하자", "이제 집에 갈게요", "오늘은 여기까지 하자요"])
def test_leaving_phrases_clarify_and_leave_trip_and_proposal_untouched(text):
    core, trip, proposal = world()
    reply = say(core, text)
    assert reply.template_id in ("clarify.unknown", "clarify.no_question")
    assert core.store.get_trip(trip.id).trip.status != "ended"
    assert core.get_session("s").mode == "travel"
    assert core.store.get_proposal(proposal.id).status == "open"


def test_voice_end_trip_in_daily_without_trip_asks_to_start_travel_first():
    core = new_core()
    reply = say(core, "여행 끝내줘")
    assert reply.template_id == "need_trip" and reply.text == "먼저 여행 모드를 시작해 주세요."
    assert core.get_session("s").mode == "daily" and mode_events(core) == []
