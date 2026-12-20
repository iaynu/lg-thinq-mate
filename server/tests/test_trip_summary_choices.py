"""계약 1.6.3: TripSummary.later_places·ratings(선택 칸, 기본 빈 값)와 종료 응답 reply의 소리 만들기 시작.

- 다음에 갈 곳·회고 답이 있는 여행/없는 여행의 요약 값. 회고는 종료 뒤에 오므로 처음 종료 응답은 비어 있고, 새 request_id로
  다시 끝내면(replayed) 그때의 값이 온다. 같은 request_id 재전송은 처음 응답 그대로다.
- 옛 값 호환: 칸이 없는 요약도 읽힌다(기본 빈 값). 추천·일정·승인 게이트는 이 값을 쓰지 않는다.
- 소리 시작: 종료 응답의 reply.speech_id는 캐시에 없어도 만들기를 시작만 하고 응답은 소리를 기다리지 않는다(가짜 엔진).
  실제 TTS 호출·키 없음.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import main, scenario
from app.fixtures import load
from tts import engine
from tts.sentences import split_sentences
from tts.service import TtsService

from test_mvp_demo import new_id
from test_spec_flow import (  # noqa: F401 (http·clean: 시험 장치)
    CAFE, END_TEXT, WOLJEONG, at_four, cafe_offer, confirmed_with_rain_reconfirm, end_by_button, http, later_button,
    record, say, session_question, visited_trip)
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline

CAFE_NAME = "보문호반길"  # 카페 변경안의 detour.name = 거절 문장(rest.later)에서 읽어 준 이름


@pytest.fixture(autouse=True)
def tts_env(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_GET_WAIT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS",
                 "TTS_DAILY_CALLS", "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_PREGEN_DIR",
                 "TTS_PREGEN_TEXTS"):
        monkeypatch.delenv(name, raising=False)
    main.tts_service.reset()
    yield
    main.tts_service.reset()


def counting_engine(monkeypatch, delay_s=0.0):
    """부른 문장을 적는 가짜 엔진(delay_s만큼 걸린다)."""
    called = []

    async def synthesize(self, text):
        called.append(text)
        await asyncio.sleep(delay_s)
        return engine.silent_mp3(len(text))

    monkeypatch.setattr(engine.FakeEngine, "synthesize", synthesize)
    return called


# --- 1. 요약 값: 다음에 갈 곳·회고 답 -------------------------------------------------------------------------


def test_summary_carries_the_later_place_by_name_and_the_rating_once_answered(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    assert later_button(http, p1).status_code == 200
    assert record(demo).later_place_ids == [CAFE]

    request_id = new_id("end")
    first = end_by_button(demo, request_id)
    assert first["later_places"] == [CAFE_NAME] and first["ratings"] == {}
    assert s.TripSummary.model_validate(first).later_places == [CAFE_NAME]

    kept = say(demo, "월정교! 다음엔 저녁에 가 보고 싶어.")  # 회고 답은 종료 뒤에 온다
    assert kept.template_id == "answer.rating" and record(demo).ratings == {WOLJEONG: "again"}

    same = end_by_button(demo, request_id)  # 같은 요청 재전송: 처음 응답 그대로(replayed만 다르다)
    assert same["replayed"] is True and same["ratings"] == {} and same["later_places"] == [CAFE_NAME]
    fresh = end_by_button(demo)  # 새 요청으로 다시 끝내면 그때의 값
    assert fresh["replayed"] is True and fresh["reply"] is None
    assert fresh["later_places"] == [CAFE_NAME] and fresh["ratings"] == {WOLJEONG: "again"}
    assert [v["place_id"] for v in fresh["visits"]] == [v["place_id"] for v in first["visits"]]  # 방문 요약은 그대로
    assert record(demo).later_place_ids == [CAFE]  # 요약을 읽어도 저장은 그대로


def test_spoken_later_gives_the_same_name_and_skip_leaves_no_rating(http):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    assert say(demo, "호숫가는 다음에 가자.", proposal_id=p1.id).template_id == "rest.later"
    assert end_by_button(demo)["later_places"] == [CAFE_NAME]
    assert say(demo, "나중에 할게요").template_id == "answer.rating.skip"
    again = end_by_button(demo)
    assert (again["later_places"], again["ratings"]) == ([CAFE_NAME], {})


def test_trip_without_later_place_or_rating_has_empty_values(http):
    demo = visited_trip(http)
    summary = end_by_button(demo)
    assert summary["later_places"] == [] and summary["ratings"] == {}  # 칸은 있고 비어 있다(null 아님)
    assert end_by_button(demo)["ratings"] == {}


def test_later_place_is_saved_once_and_the_first_name_is_kept(http):
    """같은 곳을 두 번 남겨도(재전송) 한 번만 담는다. 이름을 몰라도 ID로 대신해 목록이 비지 않는다."""
    demo = visited_trip(http)
    with main.core.store.transaction():
        w = main.core._work()
        from app import core as core_module
        core_module._op_save_later(w, demo.trip_id, CAFE, "r1", CAFE_NAME)
        core_module._op_save_later(w, demo.trip_id, CAFE, "r2", "다른 이름")
        core_module._op_save_later(w, demo.trip_id, "place-no-name", "r3")  # 옛 저장: 이름 없음
        main.core._commit(w)
    assert end_by_button(demo)["later_places"] == [CAFE_NAME, "place-no-name"]


# --- 2. 옛 값 호환 -------------------------------------------------------------------------------------------


def test_old_summary_without_the_new_fields_still_reads_and_the_fields_are_optional_in_the_contract():
    fixed = load("trip_summary", s.TripSummary)  # 고정 요약(칸 없음)
    assert (fixed.later_places, fixed.ratings) == ([], {})
    old = fixed.model_dump(mode="json", exclude={"later_places", "ratings"})
    assert "later_places" not in old and "ratings" not in old
    again = s.TripSummary.model_validate(old)
    assert (again.later_places, again.ratings, again.reply) == ([], {}, None)
    shape = s.TripSummary.model_json_schema()
    assert not {"later_places", "ratings"} & set(shape["required"])  # 필수 칸이 아니다(옛 서버·옛 화면 호환)
    assert shape["properties"]["later_places"]["items"] == {"type": "string"}
    assert s.CONTRACT_VERSION == "1.6.7-draft"


def test_ratings_values_are_only_again_or_good_in_the_contract_and_in_what_gets_stored(http):
    from pydantic import ValidationError
    from app import core as core_module

    shape = s.TripSummary.model_json_schema()["properties"]["ratings"]
    assert shape["additionalProperties"] == {"enum": ["again", "good"], "type": "string"}  # 계약(openapi·types)도 두 값만
    assert set(core_module.RATING_MARKS) == {"again", "good"}  # 저장 앞의 검사와 계약 값이 같다
    assert s.TripSummary.model_validate({**load("trip_summary", s.TripSummary).model_dump(mode="json"),
                                         "ratings": {WOLJEONG: "good"}}).ratings == {WOLJEONG: "good"}
    for bad in ("skip", "5", "", "great", "again:" + WOLJEONG):
        with pytest.raises(ValidationError):
            s.TripSummary.model_validate({**load("trip_summary", s.TripSummary).model_dump(mode="json"),
                                          "ratings": {WOLJEONG: bad}})

    demo = visited_trip(http)
    end_by_button(demo)
    question = session_question(demo)
    for value in ("5:" + WOLJEONG, "great:" + WOLJEONG, "again:", ":" + WOLJEONG, "again"):  # 보기에 없는 값이 처리기에 닿아도
        with pytest.raises(core_module.QuestionGone):
            with main.core.store.transaction():
                core_module._answer_rating(main.core._work(), question, value, new_id("r"), False, None)
    assert record(demo).ratings == {}  # 저장되지 않는다
    assert say(demo, "월정교").template_id == "answer.rating"
    assert set(record(demo).ratings.values()) <= {"again", "good"}
    assert set(end_by_button(demo)["ratings"].values()) <= {"again", "good"}


def test_default_flow_end_has_empty_choices_and_the_old_fields_are_unchanged(monkeypatch):
    monkeypatch.delenv(scenario.ENV, raising=False)  # 명세 흐름이 아닌 기본 시연
    with TestClient(main.app) as client:
        from test_mvp_demo import Demo
        demo = Demo(client)
        body = client.post("/v1/trips/%s/end" % demo.trip_id, json={"request_id": new_id("end")}).json()
    assert body["later_places"] == [] and body["ratings"] == {}
    assert {"trip", "visits", "expired_condition_keys", "replayed", "reply"} <= set(body)
    assert body["trip"]["status"] == "ended" and body["replayed"] is False


# --- 3. 소리 만들기 시작: 응답은 기다리지 않는다 ----------------------------------------------------------------


def test_end_reply_starts_the_sound_without_waiting_and_get_waits(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch, delay_s=1.2)
    demo = visited_trip(http)
    assert main.tts_service.cached(END_TEXT) is None  # 캐시에 없다
    started = time.perf_counter()
    summary = end_by_button(demo)
    took = time.perf_counter() - started
    speech_id = summary["reply"]["speech_id"]
    assert speech_id and took < 1.0  # 1.2초 걸리는 소리를 기다리지 않았다
    assert main.tts_service.cached(END_TEXT) is None  # 아직 만드는 중
    started = time.perf_counter()
    response = http.get("/v1/speech/" + speech_id)
    assert response.status_code == 200 and response.headers["content-type"].startswith("audio/")
    assert time.perf_counter() - started > 0.3  # GET이 기다렸다
    assert main.tts_service.cached(END_TEXT) == speech_id  # 다 만들어졌다
    made = [x for x in called if x in split_sentences(END_TEXT)]
    assert sorted(made) == sorted(split_sentences(END_TEXT)) and len(split_sentences(END_TEXT)) >= 2  # 문장마다 한 번

    again = end_by_button(demo)  # 다른 요청으로 다시 끝내면 reply가 없다: 소리도 더 만들지 않는다
    assert again["reply"] is None
    assert [x for x in called if x in split_sentences(END_TEXT)] == made


def test_end_reply_uses_the_cached_sound_and_does_not_call_the_engine_again(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch)
    for sentence, _ in main.tts_service.parts("fake", END_TEXT):  # 미리 만들어 둔 소리(고정 소리)
        assert main.tts_service.pin("fake", sentence, engine.silent_mp3(len(sentence)))
    demo = visited_trip(http)
    speech_id = end_by_button(demo)["reply"]["speech_id"]
    assert speech_id == main.tts_service.cached(END_TEXT)
    assert not [x for x in called if x in split_sentences(END_TEXT)]  # 있는 소리는 다시 만들지 않는다


def test_end_reply_has_no_sound_when_tts_is_off_or_resting(http, monkeypatch):
    demo = visited_trip(http)  # TTS_ENGINE 없음(기본: 꺼짐)
    assert end_by_button(demo)["reply"]["speech_id"] is None


def test_start_for_is_cached_only_outside_a_running_loop_and_starts_inside_one(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch)
    service = TtsService()
    assert service.start_for(END_TEXT) is None and called == []  # 루프 밖(스레드 풀 등): 만들 수 없다

    async def inside():
        first = service.start_for(END_TEXT)
        second = service.start_for(END_TEXT)  # 만드는 중이면 합친다
        await asyncio.sleep(0.05)
        return first, second

    first, second = asyncio.run(inside())
    assert first and first == second
    assert len(called) == len(set(called)) and called  # 문장마다 한 번
    assert service.start_for("") is None  # 빈 글
