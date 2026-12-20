"""동등성 테스트 틀(설계서 7절): 같은 동작을 버튼(REST 연산)과 음성(정해진 말을 파이프라인에)으로 같은 세계에서
한 번씩 실행해 상태와 나간 이벤트를 비교한다.

같아야 하는 것: 세션 모드·모드 버전, 여행 상태, 조건 원장 버전, 후보 목록 버전, 변경안 상태, 확정 일정 버전,
여행 유지 표시(mode_switch "유지"), 걸린 질문의 종류, 다음에 갈 곳, 나간 상태 이벤트의 종류(turn.state 제외). 달라도 되는 것: ID, 시각, source, input_mode, 음성 답 문장.
거절(여행 모드 밖 등)은 오류 코드도 같아야 한다.

새 동작을 더할 때는 ROWS에 한 줄을 더한다: (이름, 세계 만들기, 버튼 동작, 음성 발화).
"""

import asyncio
import itertools
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import pytest

import nlu
import schemas as s
from app import clock, scenario
from app.core import Core, _op_open_situation, course_pick
from app.errors import ApiError
from app.events import EventBus
from app.main import fixed_destination, fixed_plan, fixed_recommend, fixed_summary
from app.metrics import MetricStore
from app.pipeline import Pipeline
from app.store import MemoryStore

SESSION = "s"
_ids = itertools.count(1)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """시각 조건 줄의 순서 판정은 지금 이후 처음 오는 시각으로 본다: 시계를 고정한다(오전 10시)."""
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 15, 10, 0, tzinfo=timezone(timedelta(hours=9))))


def new_core() -> Core:
    return Core(MemoryStore(), EventBus(), MetricStore())


def rid(prefix="r") -> str:
    return "%s-%d" % (prefix, next(_ids))


# --- 세계 -----------------------------------------------------------------------------------


def world_nothing() -> Core:
    """처음 보는 세션(일상 모드, 여행 없음)."""
    return new_core()


def world_trip() -> Core:
    """여행 모드 + 후보 목록 + 열린 코스 초안."""
    core = new_core()
    trip = core.create_trip(s.TripCreate(request_id=rid("trip"), session_id=SESSION))
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id=rid("rec"), base_version=1), fixed_recommend))
    asyncio.run(core.create_itinerary(s.ItineraryCreate(
        request_id=rid("plan"), trip_id=trip.id, candidate_ids=["candidate-stub-1"], list_version=1), fixed_plan))
    return core


def world_trip_listed() -> Core:
    """여행 모드 + 후보 목록(확정 일정·변경안 없음): 음성 조건 변경은 다시 추천한다."""
    core = new_core()
    trip = core.create_trip(s.TripCreate(request_id=rid("trip"), session_id=SESSION))
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id=rid("rec"), base_version=1), fixed_recommend))
    return core


def world_trip_listed_with_destination() -> Core:
    """여행 모드 + 목적지 + 후보 목록(1.5.3): 목적지가 마지막 방문지로 붙으므로 고를 수 있는 곳은 MAX_STOPS − 1."""
    core = new_core()
    trip = core.create_trip(s.TripCreate(request_id=rid("trip"), session_id=SESSION))
    result = core.set_destination(trip.id, s.DestinationSet(request_id=rid("dest"), base_version=1, query="양평"),
                                  fixed_destination)
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id=rid("rec"), base_version=result.ledger.version),
                               fixed_recommend))
    return core


def world_trip_fresh() -> Core:
    """여행 모드, 후보 목록 없음(조건만 반영되는 세계: 음성도 다시 추천하지 않는다)."""
    core = new_core()
    core.create_trip(s.TripCreate(request_id=rid("trip"), session_id=SESSION))
    return core


def world_left_travel() -> Core:
    """여행 모드에서 버튼으로 일상 모드로 나갔다: mode_switch 질문("진행 중인 여행은 그대로 둘까요?")이 걸려 있다."""
    core = world_trip()
    core.change_mode(SESSION, s.ModeChange(request_id=rid("mode"), mode="daily"))
    return core


def world_trip_in(mode: str) -> Core:
    """여행을 둔 채 다른 모드. 모드를 나가며 건 mode_switch 질문에는 [유지] 버튼으로 답해 둔다(질문 없는 세계)."""
    core = world_trip()
    result = core.change_mode(SESSION, s.ModeChange(request_id=rid("mode"), mode=mode))
    if result.question is not None:
        choose(result.question, "keep")(core)
    return core


CAFE = "place-cafe-lake"


def world_cafe() -> Core:
    """명세 흐름(TRAVEL_DEMO_FLOW=spec, Row.spec_flow): 확정 코스 + 열린 카페 변경안(detour가 있는 rest, 명세 S10).
    stub M5는 카페를 내지 않으므로 확정본을 그대로 제안하는 초안에 detour를 붙여 연다(주입 kind=rest와 같은 연산)."""
    core = world_trip()
    button_approve(core)
    record = active_trip(core)
    current = record.itineraries[record.trip.itinerary_version]
    draft = {"reason": "카페에 들렀다 가기", "proposed": current.model_dump(mode="json"),
             "detour": {"place_id": CAFE, "name": "보문호반길", "extra_drive_min": 10, "stay_min": 20, "wait_min": 5}}
    core._run(rid("cafe"), rid("fp"), lambda w: _op_open_situation(
        w, record.trip.id, current.version, "rest", draft, "cafe-open"))
    return core


def active_trip(core: Core):
    state = core.get_session(SESSION)
    return core.store.get_trip(state.active_trip_id) if state.active_trip_id else None


def open_proposal(core: Core):
    [proposal] = [p for r in core.store.trips_for_session(SESSION) for p in core.proposals(r.trip.id)
                  if p.status == "open"]
    return proposal


# --- 버튼 동작(REST 연산) -----------------------------------------------------------------------


def button_mode(mode: str) -> Callable[[Core], None]:
    return lambda core: core.change_mode(SESSION, s.ModeChange(request_id=rid("btn"), mode=mode))


def button_start_trip(core: Core) -> None:
    core.create_trip(s.TripCreate(request_id=rid("btn"), session_id=SESSION))


def button_end_trip(core: Core) -> None:
    core.end_trip(active_trip(core).trip.id, s.TripEnd(request_id=rid("btn")), fixed_summary)


def button_patch_conditions(core: Core) -> None:
    record = active_trip(core)
    core.patch_conditions(record.trip.id, s.ConditionPatch(
        request_id=rid("btn"), base_version=record.ledger.version,
        set=[s.TripConditionInput(key="parking", value=True, scope="trip", source="utterance")]))


def button_time(*conditions) -> Callable[[Core], None]:
    """화면은 시각을 두 자리 24시간 "HH:MM"으로 보낸다."""
    def run(core: Core) -> None:
        record = active_trip(core)
        core.patch_conditions(record.trip.id, s.ConditionPatch(
            request_id=rid("btn"), base_version=record.ledger.version,
            set=[s.TripConditionInput(key=k, value=v, scope="trip", source="touch") for k, v in conditions]))
    return run


def speak_time(*items) -> Callable[[Core], None]:
    """말한 그대로의 시각 슬롯(value "H:MM" + meridiem). 오전·오후를 말한 시각이라 시계와 상관없다."""
    return speak_intent(s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="rule", slots={
        "conditions": [{"key": k, "value": v, "meridiem": m} for k, v, m in items]}))


def button_recommend(core: Core) -> None:
    record = active_trip(core)
    asyncio.run(core.recommend(record.trip.id, s.RecommendRequest(
        request_id=rid("btn"), base_version=record.ledger.version), fixed_recommend))


def button_pick(count: int) -> Callable[[Core], None]:
    """코스 초안 만들기(POST /v1/itineraries): 목록의 앞에서 count곳을 고른다."""
    def run(core: Core) -> None:
        record = active_trip(core)
        ranked = sorted(record.candidates, key=lambda c: c.rank)
        asyncio.run(core.create_itinerary(s.ItineraryCreate(
            request_id=rid("btn"), trip_id=record.trip.id, candidate_ids=[c.id for c in ranked[:count]],
            list_version=record.trip.list_version), fixed_plan))
    return run


def speak_pick(count: int) -> Callable[[Core], None]:
    """말로 번호 여럿 고르기(select_candidate ranks 1..count, 본 목록 버전을 함께 보낸다)."""
    def run(core: Core) -> None:
        intent = s.Intent(type=s.IntentType.SELECT_CANDIDATE, confidence=1.0, source="llm",
                          slots={"ranks": list(range(1, count + 1))})
        speak_intent(intent, lambda c: s.Observed(list_version=active_trip(c).trip.list_version))(core)
    return run


def button_course_pick(core: Core) -> None:
    """화면 [코스 만들기](1.5.3): 추천 응답의 course_pick ID 그대로 POST /v1/itineraries."""
    record = active_trip(core)
    asyncio.run(core.create_itinerary(s.ItineraryCreate(
        request_id=rid("btn"), trip_id=record.trip.id, candidate_ids=course_pick(record.candidates),
        list_version=record.trip.list_version), fixed_plan))


def seeing_list(core: Core) -> s.Observed:
    return s.Observed(list_version=active_trip(core).trip.list_version)


def button_approve(core: Core) -> None:
    proposal = open_proposal(core)
    core.decide(proposal.id, rid("btn"), 0, "approve", "touch", rid("fp"))


def button_reject(core: Core) -> None:
    """[다음에 갈게요]: POST /v1/proposals/{id}/decision reject(본 확정 버전과 함께)."""
    proposal = open_proposal(core)
    core.decide(proposal.id, rid("btn"), proposal.base_version, "reject", "touch", rid("fp"))


# --- 음성 --------------------------------------------------------------------------------------


def speak(text: str, observed: Optional[Callable[[Core], s.Observed]] = None,
          barge_in: bool = False) -> Callable[[Core], None]:
    def run(core: Core) -> None:
        turn_id = rid("turn")
        core.create_turn(s.TurnCreate(
            id=turn_id, session_id=SESSION, request_id="req-" + turn_id, input_mode="voice", text=text,
            barge_in=barge_in, observed=observed(core) if observed else s.Observed()))
        asyncio.run(Pipeline(core, m2=lambda: nlu).run(turn_id))
    return run


class FixedM2:
    """정해진 의도만 돌려주는 M2(규칙에 없는 의도를 음성 쪽에서 내 볼 때 쓴다)."""

    def __init__(self, intent: s.Intent):
        self.intent = intent

    async def understand(self, text, ctx):
        return self.intent

    async def render(self, template_id, values):
        return nlu.render(template_id, values)


def speak_intent(intent: s.Intent, observed: Optional[Callable[[Core], s.Observed]] = None) -> Callable[[Core], None]:
    def run(core: Core) -> None:
        turn_id = rid("turn")
        core.create_turn(s.TurnCreate(id=turn_id, session_id=SESSION, request_id="req-" + turn_id,
                                      input_mode="voice", text="말", barge_in=False,
                                      observed=observed(core) if observed else s.Observed()))
        asyncio.run(Pipeline(core, m2=lambda: FixedM2(intent)).run(turn_id))
    return run


def seeing_open_proposal(core: Core) -> s.Observed:
    return s.Observed(proposal_id=open_proposal(core).id)


def choose(question: s.PendingQuestion, value: str) -> Callable[[Core], None]:
    """보기 버튼: 터치 턴(choice + observed.question_id)."""
    def run(core: Core) -> None:
        turn_id = rid("turn")
        core.create_turn(s.TurnCreate(
            id=turn_id, session_id=SESSION, request_id="req-" + turn_id, input_mode="touch", barge_in=False,
            choice=value, observed=s.Observed(question_id=question.question_id)))
        asyncio.run(Pipeline(core, m2=lambda: nlu).run(turn_id))
    return run


def press(value: str, question_id: Optional[str] = None) -> Callable[[Core], None]:
    """보기 버튼. question_id를 주지 않으면 지금 걸린 질문의 것을 쓴다."""
    def run(core: Core) -> None:
        asked = core.store.get_session(SESSION).question
        qid = question_id or asked.question.question_id
        choose(s.PendingQuestion(question_id=qid, kind="mode_switch"), value)(core)
    return run


def nothing(core: Core) -> None:
    """버튼에는 끼어들기가 없다: 재확인 질문만 하고 아무것도 바꾸지 않은 상태와 같아야 한다."""


# --- 비교할 값 --------------------------------------------------------------------------------------


def snapshot(core: Core, same_list: bool = True) -> dict:
    """same_list=False면 후보 목록 버전과 candidates.ready 이벤트를 빼고 본다(Row.same_list)."""
    state = core.get_session(SESSION)
    trips = core.store.trips_for_session(SESSION)
    return {
        "mode": state.mode,
        "mode_version": state.mode_version,
        "has_active_trip": state.active_trip_id is not None,
        "trips": sorted((r.trip.status, r.ledger.version, r.trip.list_version if same_list else None,
                         r.trip.itinerary_version, r.kept_on_leave, r.asked_on_leave) for r in trips),
        "question": (lambda q: q.question.kind if q else None)(core.store.get_session(SESSION).question),
        "proposals": sorted(p.status for r in trips for p in core.proposals(r.trip.id)),
        "later": sorted(tuple(r.later_place_ids) for r in trips),
        "conditions": sorted((c.key, str(c.value)) for r in trips for c in r.ledger.conditions),
        "events": [e.type for e in core.bus.history(SESSION)
                   if e.type != "turn.state" and (same_list or e.type != "candidates.ready")],
    }


def refusal(core: Core) -> Optional[str]:
    """음성 턴의 거절 이유(지표 payload.spoken_error)."""
    done = [e for e in core.metrics.all() if e.type == "turn_completed"]
    return done[-1].payload.get("spoken_error") if done else None


@dataclass(frozen=True)
class Row:
    name: str
    world: Callable[[], Core]
    button: Callable[[Core], None]
    voice: Callable[[Core], None]
    refused: bool = False  # 둘 다 code로 거절되고 상태가 그대로여야 한다
    code: s.ErrorCode = s.ErrorCode.INVALID_STATE
    # 걸린 질문까지 같아야 하는가. 끼어들기 종료는 음성만 재확인 질문을 건다(버튼에는 끼어들기가 없다).
    # 문자열이면 음성만 그 종류의 질문을 건다: 말로 여행을 시작하면 첫 준비 질문 "누구와 함께 가세요?"(condition_value,
    # 1.5.3)를 응답에 싣고, 버튼은 화면이 POST /ask로 같은 질문을 따로 받는다(app/prep.py).
    same_question: Any = True
    # 후보 목록까지 같아야 하는가. 알려진 차이: 후보 목록이 있는 세계에서 음성 조건 변경은 다시 추천하고(목록 버전·
    # candidates.ready) 버튼 PATCH는 조건만 바꾼다. 원장·질문·변경안·확정 일정은 그래도 같아야 한다.
    same_list: bool = True
    # 명세 시연 흐름 스위치(TRAVEL_DEMO_FLOW=spec)를 켠 채로 비교한다(카페 변경안 거절 등)
    spec_flow: bool = False


ROWS = [
    Row("모드 전환 travel→daily", world_trip, button_mode("daily"), speak("일상 모드로 바꿔줘")),
    Row("모드 전환 travel→care", world_trip, button_mode("care"), speak("케어 모드로 바꿔줘")),
    Row("모드 전환 travel→daily('여행 모드 꺼줘')", world_trip, button_mode("daily"), speak("여행 모드 꺼줘")),
    Row("모드 전환 care→daily", lambda: world_trip_in("care"), button_mode("daily"), speak("일상 모드로 바꿔줘")),
    Row("모드 전환 daily→care", world_nothing, button_mode("care"), speak("케어 모드")),
    Row("모드 전환 daily→travel", world_nothing, button_mode("travel"), speak("여행 모드"), same_question="condition_value"),
    Row("모드 전환 care→travel(여행 이어서)", lambda: world_trip_in("care"), button_mode("travel"),
        speak("여행 모드 켜줘")),
    Row("같은 모드(변화 없음)", world_nothing, button_mode("daily"), speak("일상 모드로 바꿔줘")),
    Row("여행 시작", world_nothing, button_start_trip, speak("여행 모드"), same_question="condition_value"),
    Row("여행 종료", world_trip, button_end_trip, speak("여행 끝내줘")),
    Row("여행 모드 밖의 승인 거절", lambda: world_trip_in("daily"), button_approve,
        speak("응", seeing_open_proposal), refused=True),
    Row("여행 모드 밖의 조건 변경 거절", lambda: world_trip_in("daily"), button_patch_conditions,
        speak_intent(s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="llm",
                              slots={"conditions": [{"key": "parking", "value": "주차"}]})), refused=True),
    Row("여행 모드 밖의 추천 거절", lambda: world_trip_in("care"), button_recommend,
        speak_intent(s.Intent(type=s.IntentType.RECOMMEND, confidence=1.0, source="llm")), refused=True),
    # 서버 ②-B: 모드 확인 질문(mode_switch)의 답. 보기 버튼(choice)과 말이 같은 답 연산을 부른다.
    Row("mode_switch 유지([유지]·'응')", world_left_travel, press("keep"), speak("응")),
    Row("mode_switch 유지([유지]·'유지해')", world_left_travel, press("keep"), speak("유지해")),
    Row("mode_switch 종료([종료]·'아니')", world_left_travel, press("end"), speak("아니")),
    Row("mode_switch 종료([종료]·'끝내줘')", world_left_travel, press("end"), speak("끝내줘")),
    Row("낡은 question_id 거절(여행 유지)", world_left_travel, press("end", "mode_switch:trip-old"),
        speak_intent(s.Intent(type=s.IntentType.ANSWER, confidence=1.0, source="llm", slots={"value": "maybe"}))),
    Row("끼어들기 종료는 재확인(여행 유지)", world_trip, nothing, speak("여행 끝내줘", barge_in=True),
        same_question=False),
    # LLM PR 3b: 시각 조건. 말한 시각(H:MM + meridiem)과 화면의 24시간 값이 같은 원장이 된다.
    Row("시각 조건 arrive_by(15:00·'오후 3시')", world_trip_fresh, button_time(("arrive_by", "15:00")),
        speak_time(("arrive_by", "3:00", "pm"))),
    Row("시각 조건 return_by 자정(00:00·'오전 12시')", world_trip_fresh, button_time(("return_by", "00:00")),
        speak_time(("return_by", "12:00", "am"))),
    Row("시각 조건 도착·귀가 함께(15:00·19:00)", world_trip_fresh, button_time(("arrive_by", "15:00"), ("return_by", "19:00")),
        speak_time(("arrive_by", "3:00", "pm"), ("return_by", "7:00", "pm"))),
    # 후보 목록이 있는 세계(PR #41 검토 8): 목록 버전·candidates.ready만 알려진 차이로 빼고 본다.
    Row("시각 조건 arrive_by, 후보 목록 있음", world_trip_listed, button_time(("arrive_by", "15:00")),
        speak_time(("arrive_by", "3:00", "pm")), same_list=False),
    Row("시각 조건 도착·귀가 함께, 후보 목록 있음", world_trip_listed,
        button_time(("arrive_by", "15:00"), ("return_by", "19:00")),
        speak_time(("arrive_by", "3:00", "pm"), ("return_by", "7:00", "pm")), same_list=False),
    Row("시각 조건 자정을 넘긴 귀가, 후보 목록 있음", world_trip_listed,
        button_time(("arrive_by", "22:00"), ("return_by", "01:00")),
        speak_time(("arrive_by", "10:00", "pm"), ("return_by", "1:00", "am")), same_list=False),
    Row("시각 조건 arrive_by, 후보 목록·열린 코스 초안 있음", world_trip, button_time(("arrive_by", "15:00")),
        speak_time(("arrive_by", "3:00", "pm")), same_list=False),
    # 1.5.3: 코스에 담을 수 있는 곳보다 많이 고르면 버튼(POST /v1/itineraries)과 음성 번호 선택이 같은 규칙
    # (core.pick_limit)으로 VALIDATION_ERROR이고 상태는 그대로다. 목적지가 있으면 MAX_STOPS − 1곳까지.
    Row("코스 초안 5곳 거절", world_trip_listed, button_pick(s.MAX_STOPS + 1), speak_pick(s.MAX_STOPS + 1),
        refused=True, code=s.ErrorCode.VALIDATION_ERROR),
    Row("목적지가 있으면 코스 초안 4곳 거절", world_trip_listed_with_destination, button_pick(s.MAX_STOPS),
        speak_pick(s.MAX_STOPS), refused=True, code=s.ErrorCode.VALIDATION_ERROR),
    # 1.5.3: 서버가 골라 둔 코스(RecommendResponse.course_pick)는 [코스 만들기] 버튼과 "코스 만들어 줘"가 같은 연산이다.
    # 음성은 승인 질문("이 코스로 확정할까요?")을 응답에 싣고, 버튼은 화면이 승인 카드를 그린다.
    Row("서버가 고른 코스([코스 만들기]·'코스 만들어 줘')", world_trip_listed, button_course_pick,
        speak("코스 만들어 줘", seeing_list), same_question="approve_proposal"),
    Row("목적지가 있을 때 서버가 고른 코스", world_trip_listed_with_destination, button_course_pick,
        speak("코스 만들어 줘", seeing_list), same_question="approve_proposal"),
    # 명세 S12: 카페 변경안 거절은 버튼 [다음에 갈게요](REST reject)와 말이 같은 결정 계획(core.later_plan)이다.
    # 거절 + 다음에 갈 곳 저장 + 직행 확인 질문(other, "direct:<여행>")까지 같다.
    Row("카페 거절([다음에 갈게요]·'호숫가는 다음에 가자')", world_cafe, button_reject,
        speak("호숫가는 다음에 가자.", seeing_open_proposal), spec_flow=True),
]


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row.name)
def test_button_and_voice_end_in_the_same_state(row, monkeypatch):
    if row.spec_flow:
        monkeypatch.setenv(scenario.FLOW_ENV, scenario.FLOW_SPEC)
    button_core, voice_core = row.world(), row.world()
    before = snapshot(button_core)
    assert snapshot(voice_core) == before  # 같은 세계에서 시작한다
    assert row.same_list or not row.refused

    if row.refused:
        with pytest.raises(ApiError) as failed:
            row.button(button_core)
        assert failed.value.code == row.code
        row.voice(voice_core)
        assert refusal(voice_core) == row.code.value
        assert snapshot(button_core) == before and snapshot(voice_core) == before  # 상태 불변
        return

    row.button(button_core)
    row.voice(voice_core)
    after_button, after_voice = snapshot(button_core, row.same_list), snapshot(voice_core, row.same_list)
    if not row.same_list:  # 빼고 보는 차이가 실제로 그 차이뿐인지(목록이 같아지면 same_list를 지운다)
        assert snapshot(voice_core) != snapshot(button_core)
    if row.same_question is not True:
        voice_kind = "mode_switch" if row.same_question is False else row.same_question
        assert after_voice.pop("question") == voice_kind and after_button.pop("question") is None
    assert after_voice == after_button


def test_rows_cover_every_session_mode_change():
    """모드 전환 줄이 (travel, care, daily)의 서로 다른 짝을 빠짐없이 다룬다(같은 모드 포함)."""
    names = " ".join(row.name for row in ROWS)
    for pair in ("travel→daily", "travel→care", "care→daily", "daily→care", "daily→travel", "care→travel", "같은 모드"):
        assert pair in names


def test_cafe_reject_button_reply_is_the_spoken_reply(monkeypatch):
    """버튼 [다음에 갈게요]의 DecisionResult.reply는 말 "호숫가는 다음에 가자"의 응답과 같은 문장·값·질문이다
    (질문 ID의 여행 ID만 다르다). 스위치가 꺼져 있으면 버튼은 보통 거절이고 reply는 null, 저장도 없다."""
    monkeypatch.setenv(scenario.FLOW_ENV, scenario.FLOW_SPEC)
    button_core, voice_core = world_cafe(), world_cafe()
    proposal = open_proposal(button_core)
    result = button_core.decide(proposal.id, rid("btn"), proposal.base_version, "reject", "touch", rid("fp"))
    speak("호숫가는 다음에 가자.", seeing_open_proposal)(voice_core)
    said = [e.data.reply for e in voice_core.bus.history(SESSION) if e.type == "turn.state"
            and getattr(e.data, "reply", None) is not None]
    assert said, "말 응답이 없다"

    def shape(reply, trip_id):
        question = reply.pending_question
        assert question.question_id == "direct:" + trip_id and question.target_id == trip_id
        return (reply.template_id, reply.text, reply.values,
                question.model_copy(update={"question_id": "direct:", "target_id": None}))

    assert result.reply.text == "보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?"
    assert shape(result.reply, active_trip(button_core).trip.id) == shape(said[-1], active_trip(voice_core).trip.id)

    monkeypatch.setenv(scenario.FLOW_ENV, "")
    plain = world_cafe()
    proposal = open_proposal(plain)
    result = plain.decide(proposal.id, rid("btn"), proposal.base_version, "reject", "touch", rid("fp"))
    assert (result.proposal.status, result.reply) == ("rejected", None)
    assert active_trip(plain).later_place_ids == [] and plain.store.get_session(SESSION).question is None


def test_cafe_reject_button_reply_starts_the_sound(monkeypatch):
    """버튼 [다음에 갈게요]의 reply.speech_id는 소리 만들기를 시작한 ID다(core.speech_start, GET이 기다린다). 꺼짐·쉬는 중
    이면 None(화면은 단말 TTS로 text를 읽는다). 같은 request_id로 다시 보내면 처음 reply(같은 speech_id)를 돌려준다."""
    from app import core as core_module
    monkeypatch.setenv(scenario.FLOW_ENV, scenario.FLOW_SPEC)
    asked = []
    monkeypatch.setattr(core_module, "speech_start", lambda text: asked.append(text) or "sp-later")
    core = world_cafe()
    proposal = open_proposal(core)
    request_id, fp = rid("btn"), rid("fp")
    result = core.decide(proposal.id, request_id, proposal.base_version, "reject", "touch", fp)
    assert result.reply.speech_id == "sp-later" and asked[-1] == result.reply.text
    seen = len(asked)
    again = core.decide(proposal.id, request_id, proposal.base_version, "reject", "touch", fp)
    assert again.replayed and again.reply.speech_id == "sp-later" and len(asked) == seen  # 다시 찾지 않는다

    monkeypatch.setattr(core_module, "speech_start", lambda text: None)
    core = world_cafe()
    proposal = open_proposal(core)
    result = core.decide(proposal.id, rid("btn2"), proposal.base_version, "reject", "touch", rid("fp2"))
    assert result.reply.text and result.reply.speech_id is None
