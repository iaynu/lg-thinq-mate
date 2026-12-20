"""계약 1.6.4: 새로고침 복구용 GET /v1/sessions/{id}/snapshot(읽기만).

세션·진행 중 여행·조건 원장·확정 일정·열린 변경안·후보·시계·seq를 한 번에 돌려준다. 화면은 통째로 교체하고, 지난 이벤트는
다시 보내지 않는다. 읽기는 아무것도 바꾸지 않는다: 질문을 다시 찍지 않고(asked_at·spoken_by 그대로) 60초 유효 시간을
늘리지 않는다. 질문은 GET 세션과 같은 _session_state 규칙(60초, TOUCH_UNTIMED는 버튼에만)이다. 확정 일정은 승인 게이트로만
바뀐다. 흐름은 test_spec_flow와 같다(TRAVEL_DEMO_SCENARIO=spec, 실제 API 호출 없음).
"""

import threading

import pytest

import schemas as s
from app import clock, main
from app.core import PENDING_QUESTION_TTL_S
from test_mvp_demo import new_id
from test_spec_flow import (at_four, cafe_offer, confirmed_with_rain_reconfirm, http, press, record,  # noqa: F401
                            say)
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline


def snapshot(http, session_id):
    response = http.get("/v1/sessions/%s/snapshot" % session_id)
    assert response.status_code == 200, response.text
    return s.SessionSnapshot.model_validate(response.json())


def asked(session_id):
    """세션에 걸린 질문의 내부 값(SessionQuestion) 그대로."""
    with main.core.store.transaction():
        return main.core.store.get_session(session_id).question


def shift_clock(monkeypatch, seconds):
    """단조 시계를 seconds만큼 민다. 돌려준 사전의 값을 바꾸면 그만큼으로 다시 민다(처음 기준에서)."""
    real, offset = clock.monotonic, {"s": seconds}
    monkeypatch.setattr(clock, "monotonic", lambda: real() + offset["s"])
    return offset


def cafe_open(http):
    """S11: 확정 코스로 세 곳을 들르고 16:00에 카페 변경안이 열려 승인 질문이 걸린 상태."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    return demo, watch, cafe_offer(demo, watch)


def test_new_session_snapshot_is_daily_with_nothing_else(http):
    session_id = new_id("snap-new")
    snap = snapshot(http, session_id)
    assert (snap.session.mode, snap.session.mode_version, snap.session.pending_question) == ("daily", 1, None)
    assert (snap.trip, snap.ledger, snap.itinerary, snap.open_proposals, snap.candidates) == (None, None, None, [], [])
    assert snap.seq == 0
    assert http.get("/v1/sessions/%s" % session_id).json() == snap.session.model_dump(mode="json")  # 같은 등록


def test_snapshot_mid_flow_is_the_current_state_in_one_read(http):
    demo, watch, p1 = cafe_open(http)
    snap = snapshot(http, demo.session)
    trip = record(demo)
    assert snap.trip == trip.trip and snap.ledger == trip.ledger
    assert snap.trip.progress == s.TripProgress(stop_index=3, at_stop=False)  # 세 곳을 떠난 귀가 구간
    assert snap.itinerary == trip.itineraries[trip.trip.itinerary_version]
    assert all(x.visited for x in snap.itinerary.stops)
    assert [p.id for p in snap.open_proposals] == [p1.id] and snap.open_proposals[0].status == "open"
    assert snap.candidates == trip.candidates and snap.candidates
    assert snap.session.model_dump(mode="json") == http.get("/v1/sessions/%s" % demo.session).json()
    question = snap.session.pending_question
    assert (question.kind, question.proposal_id) == ("approve_proposal", p1.id)
    assert snap.seq == main.core.bus.history(demo.session)[-1].seq == main.core.bus.last_seq(demo.session)
    clock_now = http.get("/v1/demo/clock", params={"session_id": demo.session}).json()
    assert snap.clock.model_dump(mode="json") == clock_now and snap.clock.frozen is True
    watch.same()


def test_snapshot_publishes_nothing_and_does_not_restamp_the_question(http):
    demo, watch, _ = cafe_open(http)
    before = asked(demo.session)
    history = len(main.core.bus.history(demo.session))
    metrics = len(main.core.metrics.all())
    for _ in range(3):
        snapshot(http, demo.session)
    assert asked(demo.session) == before  # asked_by·asked_at·spoken_by·버전 그대로(다시 찍지 않는다)
    assert len(main.core.bus.history(demo.session)) == history  # 이벤트 없음(질문을 다시 읽어 주지도 않는다)
    added = main.core.metrics.all()[metrics:]  # 요청 기록(미들웨어의 api_call) 말고는 지표를 남기지 않는다
    assert [(m.type, m.payload["path"]) for m in added] == [("api_call", "/v1/sessions/{session_id}/snapshot")] * 3
    watch.same()


def test_reading_the_snapshot_does_not_extend_the_60_second_question(http, monkeypatch):
    demo, watch, p1 = cafe_open(http)
    offset = shift_clock(monkeypatch, PENDING_QUESTION_TTL_S - 20)
    for _ in range(3):
        assert snapshot(http, demo.session).session.pending_question.proposal_id == p1.id  # 40초: 아직 유효
    offset["s"] = PENDING_QUESTION_TTL_S + 1
    snap = snapshot(http, demo.session)
    assert snap.session.pending_question is None  # 처음 물은 때부터 61초: 읽기가 시간을 늘리지 않았다
    assert [p.id for p in snap.open_proposals] == [p1.id]  # 질문만 만료됐고 변경안은 열려 있다(승인은 버튼으로)
    watch.same()


def test_snapshot_follows_the_session_rule_for_untimed_questions(http, monkeypatch):
    """직행 확인(direct:)은 버튼만 60초를 보지 않는다. 스냅샷의 질문은 GET 세션처럼 60초 그대로다."""
    demo, watch, p1 = cafe_open(http)
    question = say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id).pending_question
    assert question.question_id == "direct:" + demo.trip_id
    assert snapshot(http, demo.session).session.pending_question.question_id == question.question_id
    shift_clock(monkeypatch, PENDING_QUESTION_TTL_S + 1)
    assert snapshot(http, demo.session).session.pending_question is None
    direct = press(demo, "direct", question.question_id)  # 버튼은 여전히 받는다(스냅샷이 질문을 지우지 않았다)
    assert direct.template_id == "answer.direct"
    watch.same()


def test_snapshot_never_changes_the_confirmed_itinerary_and_follows_the_gate(http):
    demo, watch, p1 = cafe_open(http)
    old = snapshot(http, demo.session)
    approved = demo.post("/v1/proposals/%s/decision" % p1.id, base_version=p1.base_version, decision="approve",
                         input_mode="touch")
    watch.approved()
    new = snapshot(http, demo.session)
    assert new.trip.itinerary_version == old.trip.itinerary_version + 1
    assert new.itinerary.model_dump(mode="json") == approved["itinerary"]
    assert new.open_proposals == [] and new.seq > old.seq
    updated = [e for e in main.core.bus.history(demo.session) if e.type == "itinerary.updated"][-1]
    assert updated.seq <= new.seq  # 이 상태를 만든 반영의 이벤트는 모두 seq 이하다
    watch.check_events()


def test_snapshots_racing_an_approval_are_each_all_before_or_all_after(http):
    """승인과 스냅샷을 동시에 보낸다. 어느 스냅샷도 반쯤 반영된 상태(변경안은 닫혔는데 확정 버전은 그대로 등)가 아니다."""
    demo, watch, p1 = cafe_open(http)
    version = record(demo).trip.itinerary_version
    seen, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            seen.append(main.core.session_snapshot(demo.session))

    readers = [threading.Thread(target=read) for _ in range(2)]
    for t in readers:
        t.start()
    try:
        demo.post("/v1/proposals/%s/decision" % p1.id, base_version=p1.base_version, decision="approve",
                  input_mode="touch")
    finally:
        stop.set()
        for t in readers:
            t.join()
    seen.append(main.core.session_snapshot(demo.session))
    watch.approved()
    history = main.core.bus.history(demo.session)
    approved_seq = [e for e in history if e.type == "itinerary.updated"][-1].seq
    for snap in seen:
        before = (snap.trip.itinerary_version == version and [p.id for p in snap.open_proposals] == [p1.id]
                  and snap.seq < approved_seq)
        after = (snap.trip.itinerary_version == version + 1 and snap.open_proposals == []
                 and snap.seq >= approved_seq and snap.itinerary.version == version + 1)
        assert before or after, snap
    assert any(not x.open_proposals for x in seen)
