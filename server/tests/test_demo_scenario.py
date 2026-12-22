"""시연 시나리오 통합 테스트: 여행 시작부터 종료까지 사용자 문장을 한 줄씩 서버에 흘려 끝까지 통과하는지 본다.
대본과 막힌 단계는 docs/iaynu/demo-scenario.md. STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터),
TRAVEL_SIM_START 2026-12-19 10:00. LLM·STT·TTS는 부르지 않는다(규칙으로 처리되지 않는 말은 clarify로 끝난다).

시연 데이터가 부족해 못 가는 단계는 xfail(strict)로 이유를 적어 두었다. 데이터가 생기면 XPASS로 알려 준다."""

import pytest
from fastapi.testclient import TestClient

from app import main
from test_destination_voice import Voice
from test_mvp_demo import MORNING
from test_mvp_flow import events, inject, itinerary_version, open_proposals, proposals

pytestmark = pytest.mark.pipeline

RAIN = {"start": "10:00", "end": "16:00", "prob": 90}


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def status(demo, proposal_id):
    return demo.proposal_status(proposal_id)


def started(http):
    """1~3단계(계약 1.5.3 새 흐름): 여행 모드로 가자 → 누구와(혼자) → 분위기(여유롭게) → 귀가 시각 → 바로 추천."""
    voice = Voice(http)
    reply = voice.start()
    assert (reply.template_id, reply.pending_question.condition_key) == ("ack.start_travel", "companions")
    reply = voice.say("혼자")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_mood", "mood")
    reply = voice.say("여유롭게")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_return_by", "return_by")
    reply = voice.say("여섯 시까지 돌아와야 해")  # 세 답이 모였다: 바로 추천, 맨 앞 주제 제목만 말한다(확정 시연 대본 04)
    assert (reply.template_id, reply.text) == ("rec.theme", "쉼이 필요한 오늘, 대숲 산책은 어때요?")
    assert reply.pending_question is None
    # 말로는 되읽지 않지만(대본 04) 저장 값은 "오후 6시"다. 지난 시각이면 되읽는다(test_prep_voice의 past 테스트)
    assert {c["key"]: c["value"] for c in voice.ledger()["conditions"]}["return_by"] == "18:00"
    assert voice.say("비 오면 실내로").template_id.startswith("rec.")  # 후보 목록이 있어 조건 변경은 다시 추천한다
    keys = {c["key"] for c in voice.ledger()["conditions"]}
    assert {"companions", "mood", "return_by"} <= keys and not {"destination", "arrive_by"} & keys
    return voice


def started_with_destination(http):
    """목적지 우선 흐름(그대로 남김): 목적지 질문(POST /ask destination) → 양평 → 도착 시각 → 동행 → 분위기 → 추천."""
    voice = Voice(http)
    voice.start_with_destination()
    reply = voice.say("양평")
    assert (reply.template_id, reply.pending_question.condition_key) == ("dest.set.ask_arrive", "arrive_by")
    reply = voice.say("열한 시까지")  # 도착 시각 뒤에 동행 → 분위기 질문이 이어진다(귀가 시각은 묻지 않는다)
    assert (reply.template_id, reply.pending_question.condition_key) == ("cond.applied.time.ask_companions", "companions")
    reply = voice.say("혼자")
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_mood", "mood")
    reply = voice.say("여유롭게")
    assert reply.template_id.startswith("rec.") and reply.pending_question is None
    assert voice.say("여섯 시까지 돌아와야 해").template_id.startswith("rec.")
    assert voice.say("비 오면 실내로").template_id.startswith("rec.")
    keys = {c["key"] for c in voice.ledger()["conditions"]}
    assert {"destination", "arrive_by", "return_by", "companions", "mood"} <= keys
    return voice


def with_draft(voice, names=None):
    """4단계: 추천 → 코스 초안(버튼. 여러 곳 고르기는 규칙이 없다, 막힌 단계 참고). names가 없으면 앞의 두 곳."""
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    ranked = sorted(listed["candidates"], key=lambda c: c["rank"])
    ids = {c["place_id"]: c["id"] for c in ranked}
    picked = [ids[n] for n in names] if names else [c["id"] for c in ranked[:2]]
    return voice.draft(picked, listed["list_version"]), listed


INDOOR_COURSE = ("fx-bakery", "fx-gallery")  # 둘러보기 목록에서 실내 두 곳(1순위는 느긋한 휴식의 산책로라 이름으로 고른다)
OUTDOOR_COURSE = ("fx-gallery", "fx-riverwalk")  # 비 변경안이 생기는 코스(야외 강변 산책로 포함)


def confirmed(http):
    """확정된 코스(목적지 우선 흐름, 전시관·강변 산책로). 비·근처 변경안 테스트들이 같이 쓴다. 새 흐름(3질문)에서
    서버가 고른 코스로 만드는 비 변경안은 course_pick_confirmed·test_rain_proposal_on_the_course_pick_course…가 본다."""
    voice = started_with_destination(http)
    draft, _ = with_draft(voice, OUTDOOR_COURSE)
    voice.say("순서 바꿔줘", proposal_id=draft["id"])  # 엔진 초안은 야외(강변 산책로)가 먼저라 실내(전시관)가 먼저가 되게 바꾼다
    [draft] = [p for p in open_proposals(voice)]
    assert [x.place_id for x in draft.proposed.stops] == ["fx-gallery", "fx-riverwalk"]
    assert voice.say("응", proposal_id=draft.id).template_id == "ack.approved.course"  # 고치기 응답이 이미 확정 질문을 걸었다
    assert itinerary_version(voice) == 1
    return voice, draft


# --- 본 흐름 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("start, names", [(started, INDOOR_COURSE), (started_with_destination, OUTDOOR_COURSE)],
                         ids=["three_questions", "destination_first"])
def test_main_flow_from_start_to_end(http, start, names):
    voice = start(http)
    draft, listed = with_draft(voice, names)
    first_order = [x["place_id"] for x in draft["proposed"]["stops"]]
    assert draft["status"] == "open" and itinerary_version(voice) == 0  # 초안은 승인 전이다

    # 초안 고치기: 순서 바꿔줘 → 새 초안(옛 초안은 닫힌다), 다시 승인이 필요하다
    reply = voice.say("순서 바꿔줘", proposal_id=draft["id"])
    assert (reply.template_id, reply.pending_question.question_id) == ("revise.reordered", "ask.confirm_course")
    [new] = open_proposals(voice)
    assert new.id != draft["id"] and status(voice, draft["id"]) == "stale"
    assert [x.place_id for x in new.proposed.stops] == list(reversed(first_order))
    assert itinerary_version(voice) == 0

    # 늦은 응: 닫힌 옛 안은 승인되지 않는다
    voice.say("응", proposal_id=draft["id"])
    assert status(voice, draft["id"]) == "stale" and itinerary_version(voice) == 0

    # 승인: 질문(위에서 걸렸다) → 응 → 확정. 한 번 더 응해도 다시 확정되지 않는다
    assert voice.say("응", proposal_id=new.id).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
    assert (status(voice, new.id), itinerary_version(voice)) == ("approved", 1)
    assert voice.say("응", proposal_id=new.id).template_id == "clarify.no_question"
    assert itinerary_version(voice) == 1

    # 다음 목적지로 가자(depart): 버전은 그대로, 진행만 한 칸
    assert voice.say("다음 목적지로 가자").template_id == "ack.depart"
    trip = main.core.store.get_trip(voice.trip_id).trip
    assert (trip.progress.stop_index, itinerary_version(voice)) == (1, 1)

    # 비 상황 주입 → 변경안 → 거절(야외 장소가 있는 코스만. 새 흐름의 본 흐름 코스는 실내 두 곳을 골라 변경안이 없다)
    assert inject(voice).status_code == 200
    if names == OUTDOOR_COURSE:
        [rain] = open_proposals(voice)
        assert rain.trigger == "rain" and itinerary_version(voice) == 1
        assert voice.say("아니", proposal_id=rain.id).template_id.startswith("ack.")
        assert (status(voice, rain.id), itinerary_version(voice)) == ("rejected", 1)
    else:
        assert open_proposals(voice) == [] and itinerary_version(voice) == 1

    # 모드 전환: 케어 모드로 → 여행 유지 질문 한 번 → 유지
    reply = voice.say("케어 모드로 바꿔줘")
    assert (reply.template_id, reply.pending_question.kind) == ("ack.mode_care.ask", "mode_switch")
    assert voice.say("유지해").template_id == "ack.trip_kept"
    assert main.core.get_session(voice.session).mode == "care"
    assert main.core.store.get_trip(voice.trip_id).trip.status == "active"
    assert voice.say("여행 모드로 가자").template_id.startswith("ack.resume_travel")

    # 여행 종료
    assert voice.say("여행 끝내줘").template_id == "ack.end_trip"
    assert main.core.store.get_trip(voice.trip_id).trip.status == "ended"
    assert main.core.get_session(voice.session).mode == "daily"


@pytest.mark.parametrize("answer, version", [("accept", 2), ("reject", 1)])
def test_rain_proposal_after_depart_by_voice(http, answer, version):
    voice, _ = confirmed(http)
    voice.say("다음 목적지로 가자")
    inject(voice)
    [rain] = open_proposals(voice)
    if answer == "accept":
        asked = voice.say("응", proposal_id=rain.id)
        assert asked.pending_question is not None and status(voice, rain.id) == "open"  # 질문 없는 승인은 없다
        assert voice.say("응", proposal_id=rain.id).template_id == "ack.approved"
    else:
        voice.say("아니", proposal_id=rain.id)
    assert itinerary_version(voice) == version
    assert status(voice, rain.id) == ("approved" if answer == "accept" else "rejected")


def course_pick_confirmed(http):
    """새 흐름(3질문)의 본 코스: 서버가 골라 둔 course_pick(화면 [코스 만들기])을 확정한다."""
    voice = started(http)
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    draft = voice.draft(listed["course_pick"], listed["list_version"])
    assert voice.say("응", proposal_id=draft["id"]).pending_question is not None
    assert voice.say("응", proposal_id=draft["id"]).template_id == "ack.approved.course"
    assert itinerary_version(voice) == 1
    return voice, draft


@pytest.mark.parametrize("answer, version", [("accept", 2), ("reject", 1)])
def test_rain_proposal_on_the_course_pick_course_of_the_three_question_flow(http, answer, version):
    """대본 12단계: 새 흐름에서도 서버가 고른 코스(course_pick)로 비 변경안이 생기고 수락·거절이 된다."""
    voice, draft = course_pick_confirmed(http)
    assert [x["place_id"] for x in draft["proposed"]["stops"]] == ["fx-riverwalk", "fx-gallery", "fx-bakery"]
    assert inject(voice).status_code == 200   # 출발 전: 첫 곳(야외 강변 산책로)이 아직 앞에 있다
    [rain] = open_proposals(voice)
    assert rain.trigger == "rain" and [x.place_id for x in rain.proposed.stops] == ["fx-bakery", "fx-gallery", "fx-cafe"]
    if answer == "accept":
        assert voice.say("응", proposal_id=rain.id).pending_question is not None and status(voice, rain.id) == "open"
        assert voice.say("응", proposal_id=rain.id).template_id == "ack.approved"
    else:
        voice.say("아니", proposal_id=rain.id)
    assert itinerary_version(voice) == version
    assert status(voice, rain.id) == ("approved" if answer == "accept" else "rejected")


# --- 승인 안전 불변식 -----------------------------------------------------------------------------------


def test_yes_without_a_question_approves_nothing(http):
    voice = started(http)
    draft, _ = with_draft(voice)
    reply = voice.say("응")  # 화면에서 본 안이 없고 걸린 질문도 없다
    assert reply.template_id == "clarify.no_question"
    assert status(voice, draft["id"]) == "open" and itinerary_version(voice) == 0


def test_first_yes_only_asks_and_second_approves(http):
    voice = started(http)
    draft, _ = with_draft(voice)
    first = voice.say("응", proposal_id=draft["id"])
    assert first.pending_question.question_id == "ask.confirm_course"
    assert status(voice, draft["id"]) == "open" and itinerary_version(voice) == 0
    assert voice.say("응", proposal_id=draft["id"]).template_id == "ack.approved.course"


def test_late_yes_does_not_approve_the_replaced_draft(http):
    voice = started(http)
    old, _ = with_draft(voice)
    voice.say("순서 바꿔줘", proposal_id=old["id"])  # 고치기가 옛 안을 닫고 새 안(과 확정 질문)을 연다
    [new] = open_proposals(voice)
    assert status(voice, old["id"]) == "stale"
    late = voice.say("응", proposal_id=old["id"])  # 옛 안을 보며 늦게 한 응
    assert late.template_id != "ack.approved"
    assert (status(voice, old["id"]), status(voice, new.id), itinerary_version(voice)) == ("stale", "open", 0)


def test_no_phrase_for_visit_approves_a_user_draft(http):
    voice = started(http)
    draft, _ = with_draft(voice)
    voice.say("들렀다 가자", proposal_id=draft["id"])
    assert status(voice, draft["id"]) == "open" and itinerary_version(voice) == 0


def test_mode_change_does_not_end_the_trip_without_the_question(http):
    voice, _ = confirmed(http)
    reply = voice.say("콘텐츠 모드로 바꿔줘")
    assert reply.pending_question.kind == "mode_switch"
    assert main.core.store.get_trip(voice.trip_id).trip.status == "active"
    assert voice.say("응").template_id == "ack.trip_kept"  # 응은 유지(안전한 쪽)
    assert main.core.store.get_trip(voice.trip_id).trip.status == "active"
    assert len([e for e in events(voice, "mode.changed") if e.data.previous_mode == "travel"]) == 1  # 질문은 한 번


def test_ending_through_the_mode_question_ends_the_trip(http):
    voice, _ = confirmed(http)
    voice.say("케어 모드로 바꿔줘")
    voice.say("종료해")
    assert main.core.store.get_trip(voice.trip_id).trip.status == "ended"


# --- 데이터·규칙이 모자라 막힌 단계(개발 C 데이터 요청·규칙 요청에 쓴다) ----------------------------------------


@pytest.mark.xfail(strict=True, reason="막힘: fixture 목적지가 '양평' 하나뿐이라 시연 목적지 '경주'를 못 찾는다(dest.not_found)")
def test_blocked_gyeongju_destination(http):
    voice = Voice(http)
    voice.start_with_destination()
    assert voice.say("경주").template_id == "dest.set.ask_arrive"


# 둘러보기 주제 목록이 생겨(discover 후보) 새 흐름 목록에도 야외 장소가 있다(예전 막힘 5 해소)
def test_rain_course_place_is_in_the_three_question_list(http):
    voice = started(http)
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    assert "fx-riverwalk" in [c["place_id"] for c in listed["candidates"]]


@pytest.mark.xfail(strict=True, reason="막힘: 여러 곳을 한 번에 고르는 말('1번 2번')의 규칙이 없다(번호 하나만 규칙). LLM 몫이라 이 테스트에선 못 간다")
def test_blocked_picking_two_places_by_voice(http):
    voice = started(http)
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    voice.say("1번이랑 2번으로 할게", list_version=listed["list_version"], condition_version=voice.ledger()["version"])
    assert len(proposals(voice)) == 1 and len(proposals(voice)[0].proposed.stops) == 2


def test_nearby_proposal_after_depart_uses_the_only_spare_saved_place(http):
    """경유(근처) 후보: 시연 데이터의 코스 밖 저장 장소는 가상 소금빵 빵집 하나뿐이다(더 필요하면 개발 C 데이터 요청)."""
    voice, _ = confirmed(http)
    voice.say("다음 목적지로 가자")
    assert inject(voice, "nearby", {}).status_code == 200
    [nearby] = open_proposals(voice)
    assert nearby.trigger == "nearby" and "fx-bakery" in [x.place_id for x in nearby.proposed.stops]
    assert voice.say("들렀다 가자", proposal_id=nearby.id).pending_question is not None  # 확인 질문 한 번
    assert itinerary_version(voice) == 1
    assert voice.say("응", proposal_id=nearby.id).template_id == "ack.approved"
    assert itinerary_version(voice) == 2
    inject(voice, "nearby", {})
    assert open_proposals(voice) == []  # 남은 저장 장소가 없다


@pytest.mark.parametrize("phrase", ["휴게소 들러줘", "휴게소 들러 줘", "가는 길에 휴게소 들르자"])
def test_service_area_request_answers_without_changing_trip(http, phrase):
    voice, _ = course_pick_confirmed(http)
    reply = voice.say(phrase)
    assert reply.template_id == "rest.service_area_unavailable"
    assert "휴게소" in reply.text
    assert itinerary_version(voice) == 1
