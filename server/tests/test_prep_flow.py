"""새 시작 흐름 시나리오(계약 1.5.3): 목적지 없이 여행을 시작해 동행 → 분위기 → 귀가 시각을 묻고, 세 답이 모이면 바로
추천한다. 순서는 app/prep.py ORDER 하나다. 버튼 경로(POST /v1/trips → POST /ask → 보기 버튼 터치 턴)와 음성 경로
("여행 모드" → 말 답)가 같은 원장·같은 후보 목록·같은 응답 종류에 닿아야 한다. 코스 담기 상한(MAX_STOPS)도 여기서 본다.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, fixture 데이터), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다."""

import pytest

import schemas as s
from app import main
from test_ask_questions import ask, press
from test_demo_scenario import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_destination_voice import Voice, stored, waiting
from test_mvp_demo import Demo, new_id

pytestmark = pytest.mark.pipeline


def candidates(demo):
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        return record.trip.list_version, [c.place_id for c in sorted(record.candidates, key=lambda c: c.rank)]


def by_voice(http):
    voice = Voice(http)
    replies = [voice.start(), voice.say("가족이랑"), voice.say("여유롭게"), voice.say("밤 아홉 시까지 돌아올게")]
    return voice, replies


def by_buttons(http, restart=False):
    """화면: 버튼으로 여행을 만들고(POST /v1/trips) 첫 질문을 걸어(POST /ask) 보기 버튼으로 답한다."""
    screen = Demo(http)
    first = ask(screen, None if restart else "companions").json()["reply"]
    replies = [first]
    for value in ("family", "relaxed", "21:00"):
        replies.append(press(screen, value, waiting(screen).question_id))
    return screen, replies


def kinds(replies):
    """응답 종류(템플릿 ID와 걸린 질문의 조건 키). 첫 응답은 시작 문장이라 질문만 본다."""
    out = []
    for reply in replies:
        if isinstance(reply, dict):
            out.append(("start", reply["pending_question"]["condition_key"]))
        else:
            out.append((reply.template_id, reply.pending_question.condition_key if reply.pending_question else None))
    return out


# --- 시나리오 ---------------------------------------------------------------------------------------


def test_voice_scenario_three_questions_then_recommendation(http):
    voice, replies = by_voice(http)
    assert [r.pending_question.condition_key if r.pending_question else None for r in replies] == [
        "companions", "mood", "return_by", None]
    assert [r.text for r in replies[:3]] == [
        "여행 모드를 시작할게요. 누구와 함께 가세요?", "좋아요, 반영했어요. 어떤 여행이 끌리세요?",
        "좋아요, 반영했어요. 언제까지 집에 돌아오면 될까요?"]
    assert replies[3].template_id.startswith("rec.") and "오후 9시" in replies[3].text
    version, places = candidates(voice)
    assert version == 1 and places  # 세 답 뒤 한 턴에 후보 목록이 생긴다
    assert not {"destination", "arrive_by"} & set(stored(voice)[1])


# --- 버튼 = 음성 ------------------------------------------------------------------------------------


@pytest.mark.parametrize("restart", [False, True], ids=["ask_companions", "ask_start_over"])
def test_buttons_and_voice_reach_the_same_state(http, restart):
    voice, voice_replies = by_voice(http)
    screen, button_replies = by_buttons(http, restart)
    assert stored(voice) == stored(screen)  # 원장 버전·값·범위
    assert candidates(voice) == candidates(screen)  # 같은 후보 목록(버전·순서)
    assert kinds(voice_replies)[1:] == kinds(button_replies)[1:]  # 같은 응답 종류(되읽기·추천 문장 포함)
    assert voice_replies[0].pending_question.condition_key == button_replies[0]["pending_question"]["condition_key"] \
        == "companions"  # 첫 질문
    assert waiting(voice) is None and waiting(screen) is None


def test_mixed_buttons_and_voice_follow_the_same_list(http):
    """한 흐름 안에서 버튼과 말을 섞어도 같은 순서·같은 결과다(흐름을 여행에 따로 저장하지 않는다)."""
    voice, _ = by_voice(http)
    mixed = Voice(http)
    mixed.start()
    press(mixed, "family", waiting(mixed).question_id)
    assert mixed.say("여유롭게").pending_question.condition_key == "return_by"
    reply = press(mixed, "21:00", waiting(mixed).question_id)
    assert reply.template_id.startswith("rec.")
    assert stored(mixed) == stored(voice) and candidates(mixed) == candidates(voice)


# --- 늦은·낡은 답, 재전송 --------------------------------------------------------------------------------


def test_late_button_for_an_answered_question_is_not_taken(http):
    """동행에 답해 분위기 질문으로 넘어간 뒤 늦게 온 동행 버튼은 받지 않고 순서도 바뀌지 않는다."""
    voice = Voice(http)
    voice.start()
    old = waiting(voice).question_id
    voice.say("혼자")
    before = stored(voice)
    reply = press(voice, "family", old)
    assert reply.template_id == "clarify.question_gone"
    assert stored(voice) == before and waiting(voice).condition_key == "mood"


def test_start_over_while_a_question_is_pending_drops_the_old_buttons(http):
    voice = Voice(http)
    voice.start()
    voice.say("혼자")
    old_mood = waiting(voice).question_id
    ask(voice)  # 처음부터 다시: 동행 질문(again)으로 바뀐다
    before = stored(voice)
    assert press(voice, "food", old_mood).template_id == "clarify.question_gone"
    assert stored(voice) == before and waiting(voice).question_id.endswith(":companions:again")


def test_the_same_answer_turn_sent_again_does_not_advance_twice(http):
    voice = Voice(http)
    voice.start()
    first, body = voice.turn("혼자")
    after = stored(voice), waiting(voice).question_id
    again = voice.http.post("/v1/turns", json=body)
    assert again.status_code in (200, 202)
    assert (stored(voice), waiting(voice).question_id) == after  # 분위기 질문 그대로, 원장 버전 그대로
    assert first.template_id == "prep.set.ask_mood"


def test_the_last_answer_sent_again_recommends_once(http):
    voice = Voice(http)
    voice.start()
    voice.say("혼자")
    voice.say("여유롭게")
    _, body = voice.turn("밤 아홉 시까지 돌아올게")
    listed = candidates(voice)
    voice.http.post("/v1/turns", json=body).raise_for_status()
    assert candidates(voice) == listed and listed[0] == 1  # 추천은 한 번(목록 버전 1)


# --- 코스 담기 상한(MAX_STOPS, 1.5.3) --------------------------------------------------------------------


def draft(demo, count):
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        ids = [c.id for c in sorted(record.candidates, key=lambda c: c.rank)][:count]
        version = record.trip.list_version
    return demo.http.post("/v1/itineraries", json={"request_id": new_id("pf-plan"), "trip_id": demo.trip_id,
                                                    "candidate_ids": ids, "list_version": version})


def listed_demo(http, destination=False):
    demo = Demo(http)
    if destination:
        demo.post("/v1/trips/%s/destination" % demo.trip_id, base_version=demo.ledger()["version"], query="양평")
    demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    return demo


def test_more_than_max_stops_is_rejected_in_plain_words(http, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "1")  # 목적지 없는 시연 데이터는 후보가 두 곳뿐: 후보 5개인 stub 엔진으로 본다
    demo = listed_demo(http)
    assert len(candidates(demo)[1]) > s.MAX_STOPS
    too_many = draft(demo, s.MAX_STOPS + 1)
    assert too_many.status_code == 422 and too_many.json()["code"] == "VALIDATION_ERROR"
    assert "4곳까지" in too_many.json()["message"]
    assert draft(demo, s.MAX_STOPS).status_code == 200


def test_with_a_destination_one_place_fewer(http):
    demo = listed_demo(http, destination=True)
    too_many = draft(demo, s.MAX_STOPS)
    assert too_many.status_code == 422 and "목적지를 빼고 3곳까지" in too_many.json()["message"]
    assert draft(demo, s.MAX_STOPS - 1).status_code == 200


def test_candidate_count_constants():
    assert (s.MAX_CANDIDATES, s.MAX_CANDIDATES_PER_THEME, s.MAX_THEMED_CANDIDATES, s.MAX_STOPS) == (5, 4, 16, 4)
