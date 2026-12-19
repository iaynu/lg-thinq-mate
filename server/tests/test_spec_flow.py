"""명세 서버 2차: 시연 흐름 S7~S14(카페·직행·날씨·회고)를 말과 주입으로 끝까지 간다(docs/iaynu/spec-align.md 2차).

TRAVEL_DEMO_SCENARIO=spec(지역 파일 demo16-spec.json, 시연 시계 10:30 멈춤, TRAVEL_DEMO_FLOW=spec), 실제 엔진(STUB_MODE
m3,m7). 실제 API 호출·키 없음(LLM 꺼짐: 16문장은 규칙으로 읽는다).

감시: 확정본(버전, 방문 순서)은 승인 게이트로만 바뀐다. 버전을 올린 itinerary.updated 수 = 승인 수. 주입·request_rest·
more_details·답은 버전을 바꾸지 않는다. 대기 주입으로 stale이 된 첫 안의 늦은 "응"은 승인이 아니고, 직행 "응"은 아무것도
바꾸지 않는다. "바로 돌아갈까요?"로 끝나는 응답은 other 질문을 싣거나 질문 없는 문장을 쓴다.
"""

import asyncio
import os
import random
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from app.errors import ApiError
from nlu import spec_phrases
from nlu.understand import understand
from test_mvp_demo import Demo, new_id, spoken_replies
from test_mvp_flow import events, inject
from test_spec_profile import CAFE, DAEREUNG, WOLJEONG, YEOMION, clean, hm  # noqa: F401 (clean: autouse)

pytestmark = pytest.mark.pipeline


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as client:
        yield client


@pytest.fixture(autouse=True)
def every_spoken_sentence_is_listed():
    """이 파일의 시험마다 서버가 읽어 준 글(이벤트·REST 응답의 reply·announce: 응답·안내·질문·직행·회고·ThinQ)을
    문장으로 잘라 고정 문장이 아닌 것이 모두 미리 만들 소리 목록 tts/pregen_texts_spec.txt에 있는지 본다.
    빠졌으면 python scripts/make_spec_pregen_texts.py로 목록을 다시 만든다(같은 방법으로 이 파일 전체에서 뽑는다)."""
    from scripts import make_spec_pregen_texts as listed

    with listed.listening() as heard:
        yield heard
    if os.environ.get(listed.COLLECTING_ENV):
        return  # scripts/make_spec_pregen_texts.py가 이 파일로 목록을 새로 만드는 중
    missing = [x for x in listed.dynamic_sentences(heard) if x not in set(listed.read_list())]
    assert not missing, "미리 만들 소리 목록에 없는 문장(scripts/make_spec_pregen_texts.py로 다시 만든다): %s" % missing


def record(demo):
    with main.core.store.transaction():
        return main.core.store.get_trip(demo.trip_id)


def proposal(pid):
    with main.core.store.transaction():
        return main.core.store.get_proposal(pid)


def session_question(demo):
    with main.core.store.transaction():
        asked = main.core.store.get_session(demo.session).question
    return asked.question if asked else None


def confirmed(demo):
    """(확정 버전, 방문 순서). 감시하는 값."""
    trip = record(demo)
    version = trip.trip.itinerary_version
    stops = trip.itineraries[version].stops if version else []
    return version, [x.place_id for x in stops]


def ledger_version(demo):
    return record(demo).ledger.version


class Watch:
    """확정본은 승인 게이트로만 바뀐다: 단계마다 (버전, 순서)를 보고, 게이트를 지난 단계만 바뀌게 한다.
    조건 원장 버전도 본다: 카페·대기 주입·직행·회고·날씨 재확인·승인은 조건을 바꾸지 않는다."""

    def __init__(self, demo):
        self.demo, self.approvals, self.last = demo, 0, confirmed(demo)
        self.ledger = ledger_version(demo)

    def same(self):
        now = confirmed(self.demo)
        assert now == self.last, "게이트 밖에서 확정본이 바뀌었다"
        assert ledger_version(self.demo) == self.ledger, "조건 원장이 바뀌었다"
        return now

    def approved(self):
        now = confirmed(self.demo)
        assert now[0] == self.last[0] + 1
        assert ledger_version(self.demo) == self.ledger, "승인이 조건 원장을 바꿨다"
        self.approvals, self.last = self.approvals + 1, now
        return now

    def check_events(self):
        versions = [e.data.itinerary.version for e in events(self.demo, "itinerary.updated")]
        raised = sum(1 for before, after in zip([0] + versions, versions) if after > before)
        assert raised == self.approvals


def say(demo, text, **observed):
    return demo.say(text, **observed)


def turn(demo, **body):
    """턴 하나를 보내고 speaking까지 기다려 응답을 돌려준다(끼어들기 말, 보기 버튼 터치)."""
    turn_id = new_id("spec-turn")
    demo.post("/v1/turns", id=turn_id, session_id=demo.session, **{"barge_in": False, "observed": {}, **body})
    return spoken(demo, turn_id)


def spoken(demo, turn_id):
    [reply] = spoken_replies(demo.session, turn_id)
    return reply


def barge(demo, text, **observed):
    return turn(demo, input_mode="voice", text=text, barge_in=True, observed=observed)


def press(demo, choice, question_id):
    return turn(demo, input_mode="touch", choice=choice, observed={"question_id": question_id})


def draft_from_voice(http):
    """S6~S7: 귀가 시각을 말하고, 추천 목록에서 세 곳을 말로 담아 첫 초안을 연다."""
    demo = Demo(http)
    heard = say(demo, "저녁 여섯 시까지 돌아와야 해.")
    assert heard.template_id.startswith("cond.applied")
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    heard = say(demo, "월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자.", list_version=listed["list_version"])
    question = heard.pending_question
    assert question is not None and question.kind == "approve_proposal"
    return demo, proposal(question.proposal_id)


def draft_from_the_first_word(http):
    """S1~S6을 처음부터 말로: 여행 시작 → 동행·분위기 → 귀가 시각(서버가 바로 추천) → 세 곳 담기(첫 초안)."""
    demo = Demo.__new__(Demo)
    demo.http, demo.session = http, new_id("spec-voice-session")
    started = say(demo, "오늘은 둘이서 가볍게 다녀올까?")
    assert started.template_id == "ack.start_travel" and started.pending_question.question_id.endswith(":companions")
    demo.trip_id = http.get("/v1/sessions/%s" % demo.session).json()["active_trip_id"]
    walk = say(demo, "둘이서 경주를 좀 걷고 싶어.")
    assert walk.template_id == "cond.applied.ask_return_by"
    told = say(demo, "저녁 여섯 시까지 돌아와야 해.")
    assert (told.template_id, told.text) == ("rec.theme", "당일치기 여행으로 경주는 어때요?")
    heard = say(demo, "월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자.", list_version=record(demo).trip.list_version)
    question = heard.pending_question
    assert question is not None and question.kind == "approve_proposal"
    return demo, proposal(question.proposal_id)


def confirmed_with_rain_reconfirm(http, draft_from=draft_from_voice):
    """S7~S8: 초안 → 순서 고치기 → "승인하고 출발을 눌러 볼게요"(날씨 재확인) → "우산 챙겼어. 이대로 가자"(승인)."""
    demo, draft = draft_from(http)
    watch = Watch(demo)
    assert [x.place_id for x in draft.proposed.stops] == [YEOMION, DAEREUNG, WOLJEONG]
    [rain] = draft.advisories
    assert rain.kind == "rain" and rain.simulated is True and rain.place_ids == [DAEREUNG, WOLJEONG]
    assert rain.text == "대릉원, 월정교는 비가 올 때 도착하는 야외 장소예요. 비는 오후 3시쯤 그쳐요."
    assert rain.note == "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요."

    moved = say(demo, "밥 먹고 월정교부터 가면 어때?", proposal_id=draft.id)
    revised = proposal(moved.pending_question.proposal_id)
    assert [x.place_id for x in revised.proposed.stops] == [YEOMION, WOLJEONG, DAEREUNG]
    assert revised.advisories and revised.base_version == 0
    # 귀가 차이는 화면에 나란히 보이는 두 시각(분 아래를 버림)의 차이다: 직접 바꾼 순서 14:53, 빠른 순서 14:52
    assert (hm(revised.diff["return_eta_before"]), hm(revised.diff["return_eta_after"])) == ("14:52", "14:53")
    assert revised.diff["return_delta_min"] == 1
    watch.same()
    # 화면의 [빠른 순서](명세 1:59 "빠른 순서로는 …"): 16:00 장면은 마지막 방문지 월정교에서 시작한다
    response = demo.http.post("/v1/proposals/%s/revise" % revised.id, json={
        "request_id": new_id("spec-fast"), "base_version": 0, "op": "fastest"})
    assert response.status_code == 200, response.text
    revised = proposal(response.json()["proposal"]["id"])
    assert [x.place_id for x in revised.proposed.stops] == [YEOMION, DAEREUNG, WOLJEONG] and revised.advisories
    assert (hm(revised.diff["return_eta_before"]), hm(revised.diff["return_eta_after"])) == ("14:53", "14:52")
    assert revised.diff["return_delta_min"] == -1
    watch.same()

    asked = say(demo, "승인하고 출발을 눌러 볼게요.", proposal_id=revised.id)
    assert (asked.template_id, asked.text) == ("ask.confirm_advisory", "야외에 도착할 때 비 예보가 있어요. 그대로 갈까요?")
    assert asked.pending_question.question_id == "advisory:" + revised.id
    assert asked.pending_question.proposal_id == revised.id and proposal(revised.id).status == "open"
    watch.same()

    done = say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=revised.id)
    assert done.template_id == "ack.approved.course" and proposal(revised.id).status == "approved"
    watch.approved()
    return demo, watch


def at_four(demo, watch):
    """S9~S10: 세 곳을 들르고 시연 시계를 16:00으로(같은 버전, 시각만 다시 매김)."""
    for _ in range(3):
        demo.post("/v1/trips/%s/depart" % demo.trip_id)
    assert inject(demo, kind="clock", params={"at": "16:00"}).status_code == 200
    watch.same()
    assert hm(record(demo).itineraries[watch.last[0]].return_eta) == "17:20"


def cafe_offer(demo, watch):
    offer = say(demo, "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
    assert offer.template_id == "rest.offer"
    assert offer.text == "돌아가는 길에 보문호반길 쪽은 어떠세요? 들르면 오후 5시 55분에 도착해요."
    p1 = proposal(offer.pending_question.proposal_id)
    assert (p1.trigger, p1.status, p1.detour.place_id) == ("rest", "open", CAFE)
    assert (p1.detour.extra_drive_min, p1.detour.stay_min, p1.detour.wait_min) == (10, 20, 5)
    assert hm(p1.proposed.return_eta) == "17:55" and hm(p1.diff["return_eta_before"]) == "17:20"
    assert offer.pending_question.kind == "approve_proposal"
    watch.same()
    return p1


# --- 흐름 전체 ------------------------------------------------------------------------------------------


def test_spec_flow_s7_to_s14_changes_the_course_only_through_the_gate(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    s9_to_s14(demo, watch)


def test_spec_flow_s1_to_s14_by_voice_from_the_first_word(http):
    """S1~S14를 처음 말부터 끝까지(발표 순서). 이 시험이 읽어 준 문장이 tts/pregen_texts_spec.txt의 바탕이다
    (scripts/make_spec_pregen_texts.py): 목록에 없는 동적 문장이 생기면 여기서 알린다."""
    from scripts import make_spec_pregen_texts as listed

    demo, watch = confirmed_with_rain_reconfirm(http, draft_from_the_first_word)
    s9_to_s14(demo, watch)
    # 이 흐름의 동적 문장이 목록에 있는지는 every_spoken_sentence_is_listed가 본다. 여기서는 뽑을 것이 있었는지만
    assert listed.dynamic_sentences(listed.spoken_texts(main.core.bus.history(demo.session)))


def s9_to_s14(demo, watch):
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)

    told = say(demo, "들렀을 때랑 바로 갈 때, 얼마나 차이 나?", proposal_id=p1.id)
    assert told.template_id == "rest.compare"
    assert told.text == ("바로 가면 오후 5시 20분에 도착해요. 카페에 들르면 이동에 10분, 머무는 데 20분, 대기 5분이라 "
                         "오후 5시 55분 도착이에요. 들를까요?")
    assert told.pending_question.proposal_id == p1.id and proposal(p1.id).status == "open"
    watch.same()

    again = say(demo, "그럼 카페에 들르자.", proposal_id=p1.id)
    assert (again.template_id, again.text) == ("clarify.visit_rest", "카페에 들를까요?")
    assert again.pending_question.proposal_id == p1.id and proposal(p1.id).status == "open"
    watch.same()

    # S11: 대기 시간이 바뀐다(주입 rest wait_min 25). 첫 안은 stale, 새 안(18:15)이 열린다. 주입은 세션 질문을 걸지
    # 않는다(PR #116 검토 1번 주인 결정: 새 안을 본 "응"은 한 번 더 확인한다).
    assert inject(demo, kind="rest", params={"wait_min": 25}).status_code == 200
    assert proposal(p1.id).status == "stale"
    [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.id != p1.id
                and e.data.proposal.trigger == "rest"]
    p2 = opened.data.proposal
    assert hm(p2.proposed.return_eta) == "18:15" and p2.detour.wait_min == 25
    assert opened.data.announce.template_id == "rest.wait_changed"
    assert opened.data.announce.text == "지금은 카페에서 25분을 기다려야 해요. 그러면 오후 6시 15분 도착이에요."
    asked = session_question(demo)
    assert asked is None or asked.proposal_id != p2.id
    watch.same()

    # 화면이 아직 첫 안을 보여 주는 동안의 늦은 "응"은 어느 안의 승인도 아니다
    late = say(demo, "응", proposal_id=p1.id)
    assert (late.template_id, late.text) == ("error.proposal_not_open", "그 변경안은 이미 처리됐어요.")
    assert proposal(p2.id).status == "open"
    watch.same()

    # S12: 거절 + 다음에 갈 곳 저장 + 직행 확인
    later = say(demo, "호숫가는 다음에 가자.", proposal_id=p2.id)
    assert (later.template_id, later.text) == ("rest.later", "보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?")
    question = later.pending_question
    assert (question.kind, question.question_id) == ("other", "direct:" + demo.trip_id)
    assert [c.value for c in question.choices] == ["direct", "cancel"]
    assert proposal(p2.id).status == "rejected" and record(demo).later_place_ids == [CAFE]
    watch.same()

    direct = say(demo, "응, 바로 돌아가자.")
    assert (direct.template_id, direct.text) == ("answer.direct", "바로 돌아갈게요. 오후 5시 20분에 도착해요.")
    assert direct.pending_question is None and session_question(demo) is None
    watch.same()

    # S13: 종료와 회고. 답은 끝난 여행에 저장만 한다
    ended = say(demo, "여행 끝내줘")
    assert ended.template_id == "ack.end_trip.rating"
    assert ended.text == "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"
    rating = ended.pending_question
    assert (rating.kind, rating.question_id) == ("rating", "rating:" + demo.trip_id)
    assert "again:" + WOLJEONG in [c.value for c in rating.choices] and rating.choices[-1].value == "skip"
    kept = say(demo, "월정교! 다음엔 저녁에 가 보고 싶어.")
    assert (kept.template_id, kept.text) == ("answer.rating", "기억해 둘게요.")
    assert record(demo).ratings == {WOLJEONG: "again"} and record(demo).trip.status == "ended"
    watch.same()

    # S14: ThinQ Mate로(가전 제어는 시연 화면 몫)
    assert say(demo, "좋아. 거실 공기청정기 좀 켜 줄래?").template_id.startswith("ack.mode_thinq")
    watch.check_events()


# --- 대기 주입 뒤의 "응"(PR #116 검토 1번: 한 번 더 확인) -------------------------------------------------------


def wait_changed(demo, watch):
    """S10~S11: 카페 안 P1 → "그럼 카페에 들르자" → 대기 주입. 새 안 P2(18:15)를 돌려준다."""
    p1 = cafe_offer(demo, watch)
    assert say(demo, "그럼 카페에 들르자.", proposal_id=p1.id).template_id == "clarify.visit_rest"
    assert inject(demo, kind="rest", params={"wait_min": 25}).status_code == 200
    [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.id != p1.id
                and e.data.proposal.trigger == "rest"]
    assert proposal(p1.id).status == "stale" and opened.data.announce.template_id == "rest.wait_changed"
    watch.same()
    return opened.data.proposal


def test_yes_right_after_the_wait_injection_confirms_once_more_before_approving(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p2 = wait_changed(demo, watch)
    asked = session_question(demo)
    assert asked is None or asked.proposal_id != p2.id  # 주입은 새 안의 승인 질문을 걸지 않는다

    # 새 안을 본 첫 "응"은 확정이 아니다: 귀가 시각을 넘기는 안이라 그 말로 다시 묻는다
    first = say(demo, "응", proposal_id=p2.id)
    assert (first.template_id, first.text) == ("ask.confirm_course.return",
                                               "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?")
    assert first.pending_question.proposal_id == p2.id and proposal(p2.id).status == "open"
    watch.same()

    # 그다음 "응"이 승인이다
    second = say(demo, "응", proposal_id=p2.id)
    assert second.template_id.startswith("ack.approved") and proposal(p2.id).status == "approved"
    watch.approved()
    watch.check_events()


def test_visit_the_cafe_on_the_late_proposal_confirms_with_the_return_warning(http):
    """"그럼 카페에 들르자" 재확인은 그 안이 귀가 시각을 넘기면 다른 재확인과 같은 위반 문장을 쓴다(PR #116 후속 D).
    첫 안(17:55, 18:00 안)은 "카페에 들를까요?" 그대로다(흐름 전체 시험)."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p2 = wait_changed(demo, watch)
    asked = say(demo, "그럼 카페에 들르자.", proposal_id=p2.id)
    assert (asked.template_id, asked.text) == ("ask.confirm_course.return",
                                               "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?")
    assert (asked.pending_question.kind, asked.pending_question.proposal_id) == ("approve_proposal", p2.id)
    assert proposal(p2.id).status == "open"
    watch.same()
    assert say(demo, "응", proposal_id=p2.id).template_id.startswith("ack.approved")
    assert proposal(p2.id).status == "approved"
    watch.approved()
    watch.check_events()


def test_rest_injection_without_a_wait_announces_without_asking(http):
    """대기 값 없는 주입(kind=rest, params 없음)도 질문을 걸지 않으므로 announce가 묻지 않는다(PR #116 후속 A)."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    assert inject(demo, kind="rest", params={}).status_code == 200
    [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.trigger == "rest"]
    assert opened.data.announce.template_id == "rest.offer.announce"
    assert opened.data.announce.text == "돌아가는 길에 보문호반길에 들르면 오후 5시 55분에 도착해요."
    assert opened.data.announce.pending_question is None
    asked = session_question(demo)
    assert asked is None or asked.proposal_id != opened.data.proposal.id
    watch.same()


@pytest.mark.parametrize("opened_by", ["voice", "wait_injection"])
def test_spoken_end_with_an_open_cafe_proposal_still_asks_the_rating_question(http, opened_by):
    """변경안이 열린 채 말로 끝내도 회고 질문을 싣는다: 종료가 열린 안을 닫으므로 엇갈릴 승인이 없다(PR #116 후속 B)."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    opened = cafe_offer(demo, watch) if opened_by == "voice" else wait_changed(demo, watch)
    ended = say(demo, "여행 끝내줘", proposal_id=opened.id)
    assert (ended.template_id, ended.text) == ("ack.end_trip.rating", END_TEXT)
    assert (ended.pending_question.kind, ended.pending_question.question_id) == ("rating", "rating:" + demo.trip_id)
    assert record(demo).trip.status == "ended" and proposal(opened.id).status == "cancelled"
    asked = session_question(demo)
    assert (asked.kind, asked.question_id) == ("rating", "rating:" + demo.trip_id)
    kept = say(demo, "월정교")
    assert kept.template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "good"}
    watch.same()


def test_later_right_after_the_wait_injection_rejects_saves_and_asks_direct_without_a_question(http):
    """3:32~3:53: 대기 안내(질문 없음) 뒤 "호숫가는 다음에 가자." → 거절 + 저장 + "바로 돌아갈까요?"(direct 질문)."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p2 = wait_changed(demo, watch)
    later = say(demo, "호숫가는 다음에 가자.", proposal_id=p2.id)
    assert (later.template_id, later.text) == ("rest.later", "보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?")
    assert later.pending_question.question_id == "direct:" + demo.trip_id
    assert proposal(p2.id).status == "rejected" and record(demo).later_place_ids == [CAFE]
    direct = say(demo, "응, 바로 돌아가자.")
    assert (direct.template_id, direct.text) == ("answer.direct", "바로 돌아갈게요. 오후 5시 20분에 도착해요.")
    watch.same()
    watch.check_events()


# --- 날씨 재확인 -------------------------------------------------------------------------------------------


def test_this_way_is_an_approval_only_on_the_rain_reconfirm_of_the_first_draft(http):
    demo, draft = draft_from_voice(http)
    heard = say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=draft.id)
    assert heard.template_id == "clarify.decision" and proposal(draft.id).status == "open"
    yes = say(demo, "응", proposal_id=draft.id)  # 첫 "응"도 바로 승인하지 않고 안내를 읽는다
    assert yes.template_id == "ask.confirm_advisory" and proposal(draft.id).status == "open"
    assert say(demo, "응", proposal_id=draft.id).template_id == "ack.approved.course"
    assert record(demo).trip.itinerary_version == 1


@pytest.mark.parametrize("text", ["우산 챙겼어. 이대로 가자?", "우산 챙겼어요 이대로 가요?"])
def test_this_way_with_a_question_mark_on_the_rain_reconfirm_asks_back_and_keeps_that_question(http, text):
    """"…이대로 가요?"는 승인을 묻는 말이다("응?"과 같다): 승인하지 않고 되묻고, 날씨 재확인 질문은 그대로 걸려 있어
    다음 "우산 챙겼어. 이대로 가자."가 승인한다."""
    demo, draft = advisory_asked(http)
    watch = Watch(demo)
    heard = say(demo, text, proposal_id=draft.id)
    assert heard.template_id == "clarify.decision" and proposal(draft.id).status == "open"
    assert session_question(demo).question_id == "advisory:" + draft.id
    watch.same()
    done = say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=draft.id)
    assert done.template_id == "ack.approved.course" and proposal(draft.id).status == "approved"
    watch.approved()


def advisory_asked(http):
    """첫 초안의 첫 말 승인: 날씨 재확인 질문(advisory:<초안>)이 걸린다."""
    demo, draft = draft_from_voice(http)
    asked = say(demo, "승인하고 출발을 눌러 볼게요.", proposal_id=draft.id)
    assert asked.template_id == "ask.confirm_advisory"
    assert asked.pending_question.question_id == "advisory:" + draft.id
    return demo, draft


@pytest.mark.parametrize("text", ["우산 챙겼어. 이대로 가자.", "응"])
def test_barge_in_on_the_rain_reconfirm_keeps_that_question_and_this_way_then_approves(http, text):
    demo, draft = advisory_asked(http)
    watch = Watch(demo)
    cut = barge(demo, text, proposal_id=draft.id)  # 안내를 읽는 중에 끼어들었다: 승인하지 않고 다시 확인한다
    assert cut.template_id == "ask.after_question" and proposal(draft.id).status == "open"
    assert cut.pending_question.question_id == "advisory:" + draft.id
    assert session_question(demo).question_id == "advisory:" + draft.id  # 확정 질문으로 바뀌지 않았다
    watch.same()
    done = say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=draft.id)
    assert done.template_id == "ack.approved.course" and proposal(draft.id).status == "approved"
    watch.approved()


def test_unseen_proposal_on_the_rain_reconfirm_keeps_that_question(http):
    demo, draft = advisory_asked(http)
    heard = say(demo, "우산 챙겼어. 이대로 가자.")  # 화면이 본 변경안을 보내지 않았다(observed 빔)
    assert heard.template_id == "ask.press_confirm" and proposal(draft.id).status == "open"
    assert heard.pending_question.question_id == "advisory:" + draft.id
    assert say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=draft.id).template_id == "ack.approved.course"


def test_this_way_after_the_touch_confirm_says_already_done(http):
    demo, draft = advisory_asked(http)
    done = demo.post("/v1/proposals/%s/decision" % draft.id, base_version=0, decision="approve", input_mode="touch")
    assert done["itinerary"]["version"] == 1
    late = say(demo, "우산 챙겼어. 이대로 가자.", proposal_id=draft.id)
    assert (late.template_id, late.text) == ("error.proposal_not_open", "그 변경안은 이미 처리됐어요.")
    assert late.pending_question is None and record(demo).trip.itinerary_version == 1


def test_the_touch_confirm_is_the_normal_gate_and_advisories_are_not_a_gate_condition(http):
    demo, draft = draft_from_voice(http)
    done = demo.post("/v1/proposals/%s/decision" % draft.id, base_version=0, decision="approve", input_mode="touch")
    assert done["itinerary"]["version"] == 1


def test_course_preview_reads_the_advisory_and_the_note_from_the_server(http):
    demo = Demo(http)
    say(demo, "저녁 여섯 시까지 돌아와야 해.")
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    made = demo.draft([ids[WOLJEONG], ids[DAEREUNG], ids[YEOMION]], listed["list_version"])
    assert made["advisories"][0]["note"] == "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요."
    [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.id == made["id"]]
    assert opened.data.announce.text.endswith("대릉원, 월정교는 비가 올 때 도착하는 야외 장소예요. 비는 오후 3시쯤 그쳐요.")


def test_asking_for_coffee_again_keeps_the_open_cafe_question(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    again = say(demo, "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?", proposal_id=p1.id)
    assert again.template_id == "error.invalid_state"
    asked = session_question(demo)
    assert (asked.kind, asked.proposal_id) == ("approve_proposal", p1.id)  # 걸려 있던 승인 질문은 그대로
    assert [p.id for p in [proposal(p1.id)] if p.status == "open"] == [p1.id]
    watch.same()
    assert say(demo, "응", proposal_id=p1.id).template_id == "ack.approved"
    watch.approved()


# --- 직행·회고 답의 경계 -----------------------------------------------------------------------------------


def test_direct_and_rating_by_touch_are_the_same_answers(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    question = say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id).pending_question
    direct = press(demo, "direct", question.question_id)  # 보기 [직행 경로 확정]
    assert (direct.template_id, direct.text) == ("answer.direct", "바로 돌아갈게요. 오후 5시 20분에 도착해요.")
    assert direct.pending_question is None and session_question(demo) is None
    watch.same()
    rating = say(demo, "여행 끝내줘").pending_question
    saved = press(demo, "again:" + WOLJEONG, rating.question_id)  # 보기 [월정교 또 가고 싶어요]
    assert (saved.template_id, saved.text) == ("answer.rating", "기억해 둘게요.")
    assert record(demo).ratings == {WOLJEONG: "again"}
    again = press(demo, "good:" + WOLJEONG, rating.question_id)  # 지나간 질문의 버튼: 저장하지 않는다
    assert again.template_id != "answer.rating" and record(demo).ratings == {WOLJEONG: "again"}
    watch.same()


def test_end_after_the_end_reconfirm_asks_the_rating_question(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    confirm = barge(demo, "여행 끝내줘")  # 끼어든 종료는 다시 확인한다
    assert confirm.template_id == "ask.end_again" and record(demo).trip.status == "active"
    ended = say(demo, "아니")  # 끝내기
    assert (ended.template_id, ended.text) == ("ack.end_trip.rating", END_TEXT)
    assert ended.pending_question.question_id == "rating:" + demo.trip_id and record(demo).trip.status == "ended"
    assert say(demo, "월정교").template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "good"}


def test_end_on_the_leave_question_asks_the_rating_question(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    left = demo.http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": new_id("m"), "mode": "daily"})
    assert left.status_code == 200, left.text
    leave = left.json()["question"]
    assert leave["question_id"] == "mode_switch:" + demo.trip_id
    ended = press(demo, "end", leave["question_id"])  # 보기 [종료]
    assert (ended.template_id, ended.text) == ("ack.end_trip.rating", END_TEXT)
    assert ended.pending_question.question_id == "rating:" + demo.trip_id and record(demo).trip.status == "ended"
    assert say(demo, "월정교").template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "good"}


def test_direct_and_cancel_change_nothing_and_rating_waits_for_the_end(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    later = say(demo, "다음에 갈게", proposal_id=p1.id)  # drive.LATER도 카페 안의 거절이다
    assert later.template_id == "rest.later" and record(demo).later_place_ids == [CAFE]
    no = say(demo, "아니")
    assert no.template_id == "answer.direct.cancel" and no.pending_question is None
    watch.same()
    # 진행 중 여행의 회고 답은 받지 않는다(core 답 처리기 표: 끝난 여행만)
    from app import core as core_module
    question = core_module.rating_question(demo.trip_id, record(demo).itineraries[watch.last[0]])
    with pytest.raises(core_module.QuestionGone):
        with main.core.store.transaction():
            core_module._answer_rating(main.core._work(), question, "again:" + WOLJEONG, new_id("r"), False, None)
    assert record(demo).ratings == {}


def _button_sentence(key):
    """화면(web/demo/flow.js REST 문구)의 카페 버튼이 글 턴으로 보내는 문장."""
    text = (Path(__file__).resolve().parents[2] / "web" / "demo" / "flow.js").read_text(encoding="utf-8")
    [said] = re.findall(r'\b%s: "([^"]+)"' % key, text)
    return said


def test_screen_and_server_keep_the_same_untimed_questions():
    """화면(flow.js UNTIMED_QUESTIONS)이 60초가 지나도 남기는 질문과 서버(core.TOUCH_UNTIMED)가 60초가 지나도 받는
    버튼의 질문은 같은 목록이다. 화면만 넓으면 서버가 버리는 죽은 버튼이 남고, 서버만 넓으면 받을 버튼을 화면이 지운다."""
    from app.core import TOUCH_UNTIMED

    text = (Path(__file__).resolve().parents[2] / "web" / "demo" / "flow.js").read_text(encoding="utf-8")
    [listed] = re.findall(r"var UNTIMED_QUESTIONS = \[(.*?)\];", text)
    screen = re.findall(r'\[\s*"([^"]*)"\s*,\s*"([^"]*)"\s*\]', listed)
    assert screen and sorted(screen) == sorted(TOUCH_UNTIMED)


def test_cafe_buttons_compare_by_text_turn_and_later_by_reject(http):
    """[얼마나 걸리나?]는 말과 같은 문장을 글 턴(input_mode text)으로 보낸다. 규칙 문구가 바뀌어 버튼 문장을 못 읽게 되면
    버튼이 조용히 깨지므로, 화면 파일의 문장 그대로 카페 안에서 비교 읽기가 되는지 고정한다. [다음에 갈게요]는 글 턴을
    보내지 않고 거절(POST decision reject)이며, 응답 reply가 말과 같은 문장·질문이다. 말 "다음에 갈게요"(화면 문장이
    아니라 사용자가 하는 말)는 지금처럼 규칙이 거절로 읽는다."""
    compare, later = _button_sentence("sayCompare"), "다음에 갈게요"
    assert compare == "들렀을 때랑 바로 갈 때, 얼마나 차이 나?"
    ctx = s.UnderstandContext(session_id="s", trip_id="t", pending_question=APPROVE_Q, open_proposals=REST)
    for text, expected in ((compare, (s.IntentType.MORE_DETAILS, {"what": "detail"})),
                           (later, (s.IntentType.REJECT, {"proposal_id": "p1"}))):
        intent = asyncio.run(understand(text, ctx))
        assert (intent.source, intent.type, intent.slots) == ("rule", *expected), text

    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    told = turn(demo, input_mode="text", text=compare, observed={"proposal_id": p1.id})
    assert told.template_id == "rest.compare"
    assert told.text == ("바로 가면 오후 5시 20분에 도착해요. 카페에 들르면 이동에 10분, 머무는 데 20분, 대기 5분이라 "
                         "오후 5시 55분 도착이에요. 들를까요?")
    assert told.pending_question.proposal_id == p1.id and proposal(p1.id).status == "open"
    watch.same()

    response = later_button(http, p1)
    assert response.status_code == 200, response.text
    left = s.DecisionResult.model_validate(response.json()).reply
    assert (left.template_id, left.text) == ("rest.later", LATER_TEXT)
    question = left.pending_question
    assert (question.kind, question.question_id) == ("other", "direct:" + demo.trip_id)
    assert [c.value for c in question.choices] == ["direct", "cancel"]
    assert proposal(p1.id).status == "rejected" and record(demo).later_place_ids == [CAFE]
    watch.same()


def test_end_by_button_asks_the_rating_question_and_replay_does_not_ask_again(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    request_id = new_id("end")
    for _ in range(2):
        response = http.post("/v1/trips/%s/end" % demo.trip_id, json={"request_id": request_id})
        assert response.status_code == 200, response.text
    asked = session_question(demo)
    assert (asked.kind, asked.question_id) == ("rating", "rating:" + demo.trip_id)
    kept = say(demo, "나중에 할게요")
    assert (kept.template_id, kept.pending_question) == ("answer.rating.skip", None)
    assert record(demo).ratings == {} and session_question(demo) is None


# --- 스위치가 꺼져 있으면 예전 그대로 -------------------------------------------------------------------------


def test_without_the_flow_switch_rest_and_end_are_unchanged(monkeypatch):
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        os.environ["TRAVEL_DEMO_FLOW"] = ""
        demo, watch = confirmed_with_rain_reconfirm(http)
        at_four(demo, watch)
        heard = say(demo, "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")
        assert heard.template_id == "not_ready"
        assert say(demo, "여행 끝내줘").template_id == "ack.end_trip"
        watch.same()


def test_without_the_flow_switch_visit_the_cafe_is_a_plain_clarify(monkeypatch):
    """말 규칙은 스위치와 상관없이 켜져 있다. 꺼져 있으면 "그럼 카페에 들르자"는 질문을 싣지 않는 되묻기다
    (엔진 휴식 안이 열려 있어도 "카페에 들를까요?"만 말하고 질문이 없는 응답을 내지 않는다)."""
    monkeypatch.setenv(scenario.ENV, "spec")
    with TestClient(main.app) as http:
        os.environ["TRAVEL_DEMO_FLOW"] = ""
        demo, watch = confirmed_with_rain_reconfirm(http)
        at_four(demo, watch)
        assert inject(demo, kind="rest", params={}).status_code == 200  # 예전 엔진 휴식 계산
        [opened] = [e.data.proposal for e in events(demo, "proposal.open") if e.data.proposal.trigger == "rest"]
        assert opened.detour is None
        heard = say(demo, "그럼 카페에 들르자.", proposal_id=opened.id)
        assert heard.template_id == "clarify.unknown" and "들를까요" not in heard.text
        assert proposal(opened.id).status == "open"
        watch.same()


# --- 동시 도착 ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(4))
def test_wait_injection_and_approval_racing_settle_on_one_order(http, seed):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    body = s.DemoInject(request_id=new_id("wait-race"), kind="rest", params={"wait_min": 25})

    async def both():
        decide = asyncio.to_thread(main.core.decide, p1.id, new_id("wait-ok"), p1.base_version, "approve", "touch",
                                   "fp-" + new_id("x"))
        inject_ = main.core.inject_situation(body, main.fixed_replan, main.fixed_clock)
        pair = [decide, inject_]
        random.Random(seed).shuffle(pair)
        return await asyncio.gather(*pair, return_exceptions=True)

    asyncio.run(both())
    version, _ = confirmed(demo)
    if proposal(p1.id).status == "approved":
        assert version == watch.last[0] + 1
        assert not [e for e in events(demo, "proposal.open") if e.data.proposal.detour
                    and e.data.proposal.detour.wait_min == 25 and proposal(e.data.proposal.id).status == "open"]
    else:
        assert version == watch.last[0] and proposal(p1.id).status == "stale"


@pytest.mark.parametrize("seed", range(4))
def test_clock_injection_and_cafe_approval_racing_settle_on_one_order(http, seed):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    body = s.DemoInject(request_id=new_id("clk-race"), kind="clock", params={"at": "16:30"})

    async def both():
        decide = asyncio.to_thread(main.core.decide, p1.id, new_id("clk-ok"), p1.base_version, "approve", "touch",
                                   "fp-" + new_id("x"))
        pair = [decide, main.core.inject_situation(body, main.fixed_replan, main.fixed_clock)]
        random.Random(seed).shuffle(pair)
        return await asyncio.gather(*pair, return_exceptions=True)

    results = asyncio.run(both())
    version, _ = confirmed(demo)
    if proposal(p1.id).status == "approved":
        assert version == watch.last[0] + 1
    else:
        assert version == watch.last[0] and proposal(p1.id).status == "stale"
        assert any(isinstance(r, ApiError) for r in results)


@pytest.mark.parametrize("seed", range(4))
def test_spoken_yes_and_wait_injection_racing_settle_on_one_order(http, seed):
    """카페 안 P1의 승인 질문에 대한 말 "응" 턴과 대기 주입이 동시에 온다: P1 승인(확정 +1)이거나, P1이 stale이고
    "응"은 어느 안의 승인도 아니다(확정본 그대로). 조건 원장은 어느 쪽이든 그대로다."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    body = s.DemoInject(request_id=new_id("yes-race"), kind="rest", params={"wait_min": 25})
    turn_id = new_id("yes-race")

    def yes():
        demo.post("/v1/turns", id=turn_id, session_id=demo.session, input_mode="voice", text="응", barge_in=False,
                  observed={"proposal_id": p1.id})

    async def both():
        pair = [asyncio.to_thread(yes), main.core.inject_situation(body, main.fixed_replan, main.fixed_clock)]
        random.Random(seed).shuffle(pair)
        return await asyncio.gather(*pair, return_exceptions=True)

    asyncio.run(both())
    reply = spoken(demo, turn_id)
    version, _ = confirmed(demo)
    assert ledger_version(demo) == watch.ledger
    others = [e.data.proposal.id for e in events(demo, "proposal.open")
              if e.data.proposal.trigger == "rest" and e.data.proposal.id != p1.id]
    if proposal(p1.id).status == "approved":
        assert version == watch.last[0] + 1 and reply.template_id == "ack.approved"
    else:
        assert proposal(p1.id).status == "stale" and version == watch.last[0]
        assert reply.template_id != "ack.approved"
        assert all(proposal(pid).status == "open" for pid in others)  # 새 안은 "응" 하나로 승인되지 않는다


# --- 멱등: 거절 + 저장은 재전송에도 한 번 -------------------------------------------------------------------


def test_reject_and_save_later_is_one_change_on_resend(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    turn_id, request_id = new_id("t"), new_id("r")
    body = {"request_id": request_id, "id": turn_id, "session_id": demo.session, "input_mode": "voice",
            "text": "호숫가는 다음에 가자.", "barge_in": False, "observed": {"proposal_id": p1.id}}
    for _ in range(2):
        assert http.post("/v1/turns", json=body).status_code in (200, 202)
    demo.say("들렀을 때랑 바로 갈 때, 얼마나 차이 나?")  # 앞 턴이 끝난 뒤
    assert record(demo).later_place_ids == [CAFE] and proposal(p1.id).status == "rejected"
    watch.same()



# --- 버튼 [다음에 갈게요]: 말과 같은 결정 계획(core.later_plan) --------------------------------------------------

LATER_TEXT = "보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?"


def later_button(http, p1, request_id=None, base_version=None):
    """[다음에 갈게요]: POST /v1/proposals/{id}/decision reject. 글 턴을 보내지 않는다."""
    return http.post("/v1/proposals/%s/decision" % p1.id, json={
        "request_id": request_id or new_id("later-btn"), "decision": "reject", "input_mode": "touch",
        "base_version": p1.base_version if base_version is None else base_version})


def asked_by(demo):
    with main.core.store.transaction():
        asked = main.core.store.get_session(demo.session).question
    return asked.asked_by if asked else None


def test_later_button_rejects_saves_and_asks_direct_like_the_spoken_later(http):
    """버튼 거절도 말 "호숫가는 다음에 가자"와 같은 일: 거절 + 다음에 갈 곳 저장 + 직행 질문, 같은 문장을 reply로.
    같은 request_id 재전송은 처음 reply 그대로(replayed)이고 저장·질문을 다시 하지 않는다. 확정본은 그대로다."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    request_id = new_id("later-btn")
    first = later_button(http, p1, request_id)
    assert first.status_code == 200, first.text
    body = s.DecisionResult.model_validate(first.json())
    assert (body.proposal.status, body.itinerary, body.replayed) == ("rejected", None, False)
    assert (body.reply.template_id, body.reply.text) == ("rest.later", LATER_TEXT)
    question = body.reply.pending_question
    assert (question.kind, question.question_id) == ("other", "direct:" + demo.trip_id)
    assert [c.value for c in question.choices] == ["direct", "cancel"]
    assert session_question(demo) == question and asked_by(demo) == request_id
    assert record(demo).later_place_ids == [CAFE]
    watch.same()

    again = s.DecisionResult.model_validate(later_button(http, p1, request_id).json())
    assert again.replayed and again.reply == body.reply
    assert record(demo).later_place_ids == [CAFE] and asked_by(demo) == request_id
    assert [e.data.status for e in events(demo, "proposal.resolved") if e.data.proposal_id == p1.id] == ["rejected"]

    direct = say(demo, "응, 바로 돌아가자.")
    assert (direct.template_id, direct.text) == ("answer.direct", "바로 돌아갈게요. 오후 5시 20분에 도착해요.")
    assert session_question(demo) is None
    watch.same()
    watch.check_events()


@pytest.mark.parametrize("seed", range(4))
def test_later_button_and_the_spoken_later_in_any_order_reject_and_save_once(http, seed):
    """버튼과 말이 차례로(순서 무작위) 온다: 거절·저장·직행 질문은 한 번. 늦게 온 버튼은 처리된 결과(replayed, reply
    null)이고, 늦게 온 말은 다시 거절·저장하지 않는다."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    said = []

    def button():
        response = later_button(http, p1)
        assert response.status_code == 200, response.text
        said.append(("button", s.DecisionResult.model_validate(response.json())))

    def voice():
        said.append(("voice", say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id)))

    steps = [button, voice]
    random.Random(seed).shuffle(steps)
    for step in steps:
        step()
    first, late = said
    first_reply = first[1].reply if first[0] == "button" else first[1]
    assert (first_reply.template_id, first_reply.text) == ("rest.later", LATER_TEXT)
    if late[0] == "button":
        assert late[1].replayed and late[1].reply is None
    else:
        assert late[1].template_id != "rest.later"
    assert proposal(p1.id).status == "rejected" and record(demo).later_place_ids == [CAFE]
    watch.same()


def test_later_button_between_the_spoken_later_reading_and_applying_rejects_and_saves_once(http, monkeypatch):
    """말 거절 턴이 문맥을 읽고(카페 안이 열려 있음) 계획을 세운 뒤, 반영하기 전에 버튼 거절이 끼어든다(고정 순서:
    app.rest.later 안에서 버튼을 부른다). 거절 한 번, 저장 한 번, 확정본 그대로. 늦게 반영하는 말 턴은 게이트에서
    처리된 결과(replayed)를 받아 다시 저장하지 않는다. 같은 문장을 한 번 더 말하며 직행 질문을 다시 거는 것은 허용한다."""
    from app import rest

    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    original, pressed = rest.later, []

    def later_with_the_button_in_between(plan):
        assert proposal(p1.id).status == "open"  # 말 턴은 열린 안을 읽었다
        pressed.append(main.core.decide(p1.id, new_id("later-mid"), p1.base_version, "reject", "touch", new_id("fp")))
        return original(plan)

    monkeypatch.setattr(rest, "later", later_with_the_button_in_between)
    heard = say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id)
    [button] = pressed
    assert (button.proposal.status, button.replayed) == ("rejected", False)
    assert (button.reply.template_id, button.reply.text) == ("rest.later", LATER_TEXT)
    # 허용: 늦게 반영한 말 턴도 같은 문장을 말하고 같은 직행 질문을 다시 건다(상태는 바뀌지 않는다)
    assert (heard.template_id, heard.text) == ("rest.later", LATER_TEXT)
    assert heard.pending_question == button.reply.pending_question
    assert [e.data.status for e in events(demo, "proposal.resolved") if e.data.proposal_id == p1.id] == ["rejected"]
    assert record(demo).later_place_ids == [CAFE]
    watch.same()


@pytest.mark.parametrize("by", ["button", "voice"])
def test_later_with_another_proposal_still_open_does_not_ask_direct(http, by):
    """카페 안을 거절해도 다른 변경안이 아직 열려 있으면 직행 질문을 걸지 않는다: 문장은 질문 없는 쪽(rest.later.noq)이고
    기존 질문은 그대로 둔다("응"이 직행 답인지 그 안의 승인인지 엇갈리지 않게). 거절·저장은 한다. 말과 버튼이 같다."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    other = p1.model_copy(update={"id": new_id("other-open"), "trigger": "user", "detour": None})
    with main.core.store.transaction():
        main.core.store.put_proposal(other)
    before, asker = session_question(demo), asked_by(demo)
    assert before.kind == "approve_proposal"
    if by == "button":
        body = s.DecisionResult.model_validate(later_button(http, p1).json())
        assert (body.proposal.status, body.replayed) == ("rejected", False)
        reply = body.reply
        assert (session_question(demo), asked_by(demo)) == (before, asker)  # 버튼은 질문을 건드리지 않는다
    else:
        reply = say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id)
        assert session_question(demo) is None or session_question(demo).kind != "other"
    assert (reply.template_id, reply.text) == ("rest.later.noq", "보문호반길은 다음에 갈 곳으로 남겨 둘게요.")
    assert reply.pending_question is None
    assert proposal(p1.id).status == "rejected" and proposal(other.id).status == "open"
    assert record(demo).later_place_ids == [CAFE]
    watch.same()


def test_later_button_on_a_stale_version_saves_nothing_and_keeps_the_question(http):
    """승인 게이트가 거절하면(본 확정 버전이 낡음) 저장도 질문도 없다: 반영 전체가 되돌아간다."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    before = session_question(demo)
    response = later_button(http, p1, base_version=p1.base_version - 1)
    assert response.status_code == 409 and response.json()["code"] == "STALE_VERSION"
    assert proposal(p1.id).status == "open" and record(demo).later_place_ids == []
    assert session_question(demo) == before and before.kind == "approve_proposal"
    watch.same()


def test_without_the_flow_switch_the_reject_button_is_a_plain_reject(http):
    """스위치가 꺼져 있으면 버튼 거절은 예전 그대로: 거절만, reply null, 저장·질문 없음."""
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    os.environ["TRAVEL_DEMO_FLOW"] = ""  # clean 고정 장치(test_spec_profile)가 끝날 때 되돌린다
    body = s.DecisionResult.model_validate(later_button(http, p1).json())
    assert (body.proposal.status, body.reply) == ("rejected", None)
    assert record(demo).later_place_ids == []
    watch.same()


# --- 규칙: 16문장 ------------------------------------------------------------------------------------------


SPEC_16 = [
    "오늘은 둘이서 가볍게 다녀올까?", "아, 저기! 좋아. 여행 후보에 넣어 줘.", "둘이서 경주를 좀 걷고 싶어.",
    "저녁 여섯 시까지 돌아와야 해.", "월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자.", "밥 먹고 월정교부터 가면 어때?",
    "승인하고 출발을 눌러 볼게요.", "우산 챙겼어. 이대로 가자.", "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?",
    "들렀을 때랑 바로 갈 때, 얼마나 차이 나?", "그럼 카페에 들르자.", "호숫가는 다음에 가자.", "응, 바로 돌아가자.",
    "월정교! 다음엔 저녁에 가 보고 싶어.", "좋아. 거실 공기청정기 좀 켜 줄래?", "응, 부탁해.",
]
APPROVE_Q = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
ADVISORY_Q = APPROVE_Q.model_copy(update={"question_id": "advisory:p1"})
DIRECT_Q = s.PendingQuestion(question_id="direct:t", kind="other", target_id="t", options=["direct", "cancel"],
                             choices=[s.QuestionChoice(value="direct", label="직행 경로 확정"),
                                      s.QuestionChoice(value="cancel", label="취소")])
RATING_Q = s.PendingQuestion(question_id="rating:t", kind="rating", target_id="t", choices=[
    s.QuestionChoice(value="again:w", label="월정교 또 가고 싶어요"),
    s.QuestionChoice(value="good:w", label="월정교 좋았어요"), s.QuestionChoice(value="skip", label="나중에 할게요")])
USER = [s.ProposalSummary(id="p1", trigger="user", reason="r")]
REST = [s.ProposalSummary(id="p1", trigger="rest", reason="카페에 들렀다 가기")]


def spec_ctx(text):
    """각 문장이 시연에서 들리는 문맥."""
    base = dict(session_id="s", trip_id="t")
    by_text = {
        "월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자.": dict(candidate_ids=["c1", "c2", "c3"]),
        "밥 먹고 월정교부터 가면 어때?": dict(pending_question=APPROVE_Q, open_proposals=USER),
        "승인하고 출발을 눌러 볼게요.": dict(pending_question=APPROVE_Q, open_proposals=USER),
        "우산 챙겼어. 이대로 가자.": dict(pending_question=ADVISORY_Q, open_proposals=USER),
        "들렀을 때랑 바로 갈 때, 얼마나 차이 나?": dict(pending_question=APPROVE_Q, open_proposals=REST),
        "그럼 카페에 들르자.": dict(pending_question=APPROVE_Q, open_proposals=REST),
        "호숫가는 다음에 가자.": dict(pending_question=APPROVE_Q, open_proposals=REST),
        "응, 바로 돌아가자.": dict(pending_question=DIRECT_Q),
        "월정교! 다음엔 저녁에 가 보고 싶어.": dict(pending_question=RATING_Q, mode="daily"),
        "응, 부탁해.": dict(pending_question=APPROVE_Q, open_proposals=USER),
    }
    return s.UnderstandContext(**base, **by_text.get(text, {}))


EXPECTED = {
    0: (s.IntentType.START_TRAVEL, {}), 1: (s.IntentType.START_TRAVEL, {}),
    2: (s.IntentType.SET_CONDITION, {"conditions": [{"key": "companions", "value": "friends"},
                                                    {"key": "mood", "value": "culture"}]}),
    3: (s.IntentType.SET_CONDITION, {"conditions": [{"key": "return_by", "value": "6:00", "meridiem": "pm"}]}),
    4: (s.IntentType.SELECT_CANDIDATE, {"names": ["월정교", "대릉원", "황리단길"]}),
    5: (s.IntentType.EDIT_PLAN, {"op": "move", "place": "월정교", "to_rank": 2}),
    6: (s.IntentType.APPROVE, {"proposal_id": "p1"}), 7: (s.IntentType.APPROVE, {"proposal_id": "p1"}),
    8: (s.IntentType.REQUEST_REST, {"place": "카페"}), 9: (s.IntentType.MORE_DETAILS, {"what": "detail"}),
    10: (s.IntentType.UNKNOWN, {}), 11: (s.IntentType.REJECT, {"proposal_id": "p1"}),
    12: (s.IntentType.ANSWER, {"value": "direct"}), 13: (s.IntentType.ANSWER, {"value": "again:w"}),
    14: (s.IntentType.SET_MODE, {"mode": "thinq"}), 15: (s.IntentType.APPROVE, {"proposal_id": "p1"}),
}


@pytest.mark.parametrize("index", range(16))
def test_each_spec_sentence_is_read_by_a_rule(index):
    text = SPEC_16[index]
    intent = asyncio.run(understand(text, spec_ctx(text)))
    assert intent.source == "rule" and intent.confidence == 1.0
    assert (intent.type, intent.slots) == EXPECTED[index]
    if index == 10:
        assert intent.clarify_question_id == spec_phrases.VISIT_REST


@pytest.mark.parametrize("text", ["우산 챙겼어. 이대로 가자.", "호숫가는 다음에 가자.", "응, 바로 돌아가자.",
                                  "들렀을 때랑 바로 갈 때, 얼마나 차이 나?", "그럼 카페에 들르자."])
def test_context_bound_sentences_do_not_approve_or_answer_outside_their_context(text):
    intent = asyncio.run(understand(text, s.UnderstandContext(session_id="s", trip_id="t", pending_question=APPROVE_Q,
                                                              open_proposals=USER)))
    assert intent.type not in (s.IntentType.APPROVE, s.IntentType.ANSWER)


@pytest.mark.parametrize("text", ["우산 챙겼어. 이대로 가자.", "우산 챙겼어 이대로 가자", "우산, 챙겼어! 이대로 가자!",
                                  "우산 챙겼어. 이대로 가자요", "이대로 가자", "우산 챙겼어",
                                  "우산 챙겼어. 이대로 가자?", "우산 챙겼어 이대로 가자？"])
def test_this_way_check_and_its_rule_read_the_same_forms(text):
    """파이프라인의 says_this_way와 규칙(spec_phrases.match)은 같은 비교 형태(normalize.variants)와 같은 물음표 검사를 쓴다."""
    from nlu.normalize import variants
    from nlu.replies import is_question

    ruled = spec_phrases.match(variants(text), spec_ctx("우산 챙겼어. 이대로 가자."), is_question(text))
    assert spec_phrases.says_this_way(text) == (ruled is not None and ruled.type == s.IntentType.APPROVE)


def test_answer_handlers_are_a_closed_prefix_table():
    from app.core import ANSWER_HANDLERS, _answer_handler

    assert [(prefix, kind) for prefix, kind, _ in ANSWER_HANDLERS] == [
        ("mode_switch:", "mode_switch"), ("end_confirm:", "mode_switch"), ("direct:", "other"), ("rating:", "rating")]
    for question_id, kind in (("direct:t", "rating"), ("rating:t", "other"), ("other:t", "other"), ("x", "rating")):
        assert _answer_handler(s.PendingQuestion(question_id=question_id, kind=kind, target_id="t")) is None


def test_the_same_wait_injection_twice_opens_one_new_proposal(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    cafe_offer(demo, watch)
    request_id = new_id("wait-once")
    for _ in range(2):
        assert inject(demo, kind="rest", params={"wait_min": 25}, request_id=request_id).status_code == 200
    longer = [e for e in events(demo, "proposal.open") if e.data.proposal.detour is not None
              and e.data.proposal.detour.wait_min == 25]
    assert len(longer) == 1 and proposal(longer[0].data.proposal.id).status == "open"
    watch.same()


# --- 회고(S13) 서버 쪽: 문장·ID·방문 기록·늦은 답 ---------------------------------------------------------


END_TEXT = "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"


def visited_trip(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    return demo


def end_by_button(demo, request_id=None):
    response = demo.http.post("/v1/trips/%s/end" % demo.trip_id, json={"request_id": request_id or new_id("end")})
    assert response.status_code == 200, response.text
    return response.json()


def test_button_end_carries_the_same_sentence_the_question_and_the_real_visits(http):
    demo = visited_trip(http)
    request_id = new_id("end")
    summary = end_by_button(demo, request_id)
    reply = summary["reply"]
    assert (reply["template_id"], reply["text"]) == ("ack.end_trip.rating", END_TEXT)
    question = reply["pending_question"]
    assert (question["kind"], question["question_id"]) == ("rating", "rating:" + demo.trip_id)
    assert [c["value"] for c in question["choices"]][-1] == "skip"
    assert [c["label"] for c in question["choices"]][:2] == ["여미온 또 가고 싶어요", "여미온 좋았어요"]
    assert [v["place_id"] for v in summary["visits"]] == [YEOMION, DAEREUNG, WOLJEONG]
    assert all(v["memory_id"].startswith("visit-" + demo.trip_id) for v in summary["visits"])
    assert session_question(demo).question_id == "rating:" + demo.trip_id
    replay = end_by_button(demo, request_id)  # 같은 요청 다시: 같은 응답(replayed만 다르다, 질문을 또 걸지 않는다)
    assert {**replay, "replayed": False} == summary and replay["replayed"] is True
    again = end_by_button(demo)  # 다른 요청의 두 번째 종료: replayed, 문장·질문 없음
    assert again["replayed"] is True and again["reply"] is None
    assert [v["place_id"] for v in again["visits"]] == [YEOMION, DAEREUNG, WOLJEONG]


def test_the_list_check_hears_rest_replies_and_turn_replies(http, every_spoken_sentence_is_listed):
    """목록 검사는 이벤트 밖의 글도 듣는다: 버튼 종료의 TripSummary.reply(REST 응답, 화면이 바로 읽는다)와 말 턴의 응답."""
    from scripts import make_spec_pregen_texts as listed

    heard = every_spoken_sentence_is_listed
    demo = visited_trip(http)
    before = len(heard)
    assert end_by_button(demo)["reply"]["text"] == END_TEXT and END_TEXT in heard[before:]
    assert say(demo, "월정교! 다음엔 저녁에 가 보고 싶어.").text in heard
    assert listed.spoken_in_json({"a": [{"reply": {"text": "읽어요"}}, {"announce": {"text": "안 읽어요", "speak": False}}],
                                  "reply": None}) == ["읽어요"]


def test_the_spoken_list_has_no_fixed_sentence_and_no_repeat():
    from scripts import make_spec_pregen_texts as listed

    lines = listed.read_list()
    assert lines and len(lines) == len(set(lines)) and not set(lines) & set(listed.fixed())


def test_every_rating_question_ends_with_skip_and_no_visits_means_no_question(http):
    from app.core import rating_question

    demo = visited_trip(http)
    question = rating_question(demo.trip_id, record(demo).itineraries[record(demo).trip.itinerary_version])
    assert question.choices[-1].value == "skip" and question.options[-1] == "skip"
    unvisited = record(demo).itineraries[1].model_copy(update={"stops": [
        x.model_copy(update={"visited": False}) for x in record(demo).itineraries[1].stops]})
    assert rating_question(demo.trip_id, unvisited) is None


@pytest.mark.parametrize("text, value", [
    ("월정교! 다음엔 저녁에 가 보고 싶어.", "again"), ("월정교", "good"), ("월정교가 제일 좋았어", "good"),
    ("여미온 좋았어요", "good")])
def test_saved_answer_says_remember_and_stores_once(http, text, value):
    demo = visited_trip(http)
    end_by_button(demo)
    heard = say(demo, text)
    assert (heard.template_id, heard.text) == ("answer.rating", "기억해 둘게요.")
    place = YEOMION if text.startswith("여미온") else WOLJEONG
    assert record(demo).ratings == {place: value}
    twice = say(demo, text)  # 같은 답이 또 오면 질문은 이미 지나갔다: 저장했다고 말하지 않는다
    assert twice.template_id != "answer.rating" and "기억" not in twice.text
    assert record(demo).ratings == {place: value}


def test_skip_has_its_own_sentence_and_saves_nothing(http):
    demo = visited_trip(http)
    end_by_button(demo)
    heard = say(demo, "건너뛰어")
    assert (heard.template_id, heard.text) == ("answer.rating.skip", "알겠어요. 다음에 들려주세요.")
    assert record(demo).ratings == {}


def test_late_answer_after_the_question_expired_is_not_saved(http, monkeypatch):
    from app import clock
    from app.core import PENDING_QUESTION_TTL_S

    demo = visited_trip(http)
    end_by_button(demo)
    real = clock.monotonic
    monkeypatch.setattr(clock, "monotonic", lambda: real() + PENDING_QUESTION_TTL_S + 1)
    heard = say(demo, "월정교")
    assert heard.template_id != "answer.rating" and "기억" not in heard.text
    assert record(demo).ratings == {}


@pytest.mark.parametrize("text", ["응", "아니", "3점", "불국사", "대왕암공원 좋았어"])
def test_an_answer_to_something_else_is_not_saved(http, text):
    demo = visited_trip(http)
    end_by_button(demo)
    heard = say(demo, text)
    assert heard.template_id != "answer.rating" and "기억" not in heard.text
    assert record(demo).ratings == {}


def test_a_stale_touch_from_another_question_is_not_saved(http):
    demo = visited_trip(http)
    end_by_button(demo)
    turn = {"request_id": new_id("r"), "id": new_id("t"), "session_id": demo.session, "input_mode": "touch",
            "choice": "again:" + WOLJEONG, "barge_in": False, "observed": {"question_id": "rating:other-trip"}}
    assert http.post("/v1/turns", json=turn).status_code in (200, 202)
    say(demo, "들렀을 때랑 바로 갈 때, 얼마나 차이 나?")  # 앞 턴이 끝난 뒤
    assert record(demo).ratings == {}


@pytest.mark.parametrize("seed", range(4))
def test_button_end_and_spoken_end_in_any_order_end_once_and_ask_once(http, seed):
    demo = visited_trip(http)
    steps = [lambda: end_by_button(demo), lambda: say(demo, "여행 끝내줘")]
    random.Random(seed).shuffle(steps)
    for step in steps:
        step()
    assert record(demo).trip.status == "ended"
    asked = [e for e in main.core.bus.history(demo.session) if e.type == "turn.state"
             and getattr(e.data, "reply", None) is not None and e.data.reply.pending_question is not None
             and e.data.reply.pending_question.kind == "rating"]
    assert len(asked) <= 1
    question = session_question(demo)
    assert question is not None and question.question_id == "rating:" + demo.trip_id
    assert say(demo, "월정교").template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "good"}
