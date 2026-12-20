"""턴 없이 서버가 읽는 안내의 소리(경로 안내 소리 수정 (a), 2026-12-21).

코스 미리보기·상황 주입 카페 안(proposal.open announce), 모드 안내(mode.changed announce), "다음에" 거절 버튼
(DecisionResult.reply)은 캐시에 없는 문장이어도 만들기를 시작하고 speech_id를 붙인다(core.speech_start).
GET /v1/speech가 최대 3.5초 기다리고, 넘으면 404라 화면은 지금처럼 단말 TTS로 읽는다.
쉬는 중이면 None, 이벤트 루프 밖에서 불리면 캐시만 본다(speech_cached와 같다).
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import core as core_module
from app import main, scenario
from tts import engine
from tts.sentences import split_sentences

from test_mvp_demo import Demo, new_id
from test_mvp_flow import events
from test_spec_flow import (  # noqa: F401 (http: 시험 장치)
    at_four, cafe_offer, confirmed_with_rain_reconfirm, http, later_button, say)
from test_spec_profile import DAEREUNG, WOLJEONG, YEOMION, clean  # noqa: F401 (clean: autouse)

pytestmark = pytest.mark.pipeline


@pytest.fixture(autouse=True)
def tts_env(monkeypatch):
    for name in ("TTS_ENGINE", "TTS_ENGINE_TIMEOUT_S", "TTS_GET_WAIT_S", "TTS_CACHE_MB", "TTS_MAX_CHARS",
                 "TTS_DAILY_CALLS", "TTS_DAILY_CHARS", "TTS_FAKE_RESULT", "TTS_FAKE_DELAY_MS", "TTS_PREGEN_DIR",
                 "TTS_PREGEN_TEXTS", "TTS_TIMEOUT_REST"):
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


def course_preview(http):
    """화면 코스 미리보기(POST /v1/itineraries). 돌려주는 것: (demo, proposal.open 이벤트)."""
    demo = Demo(http)
    say(demo, "저녁 여섯 시까지 돌아와야 해.")
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    made = demo.draft([ids[WOLJEONG], ids[DAEREUNG], ids[YEOMION]], listed["list_version"])
    [opened] = [e for e in events(demo, "proposal.open") if e.data.proposal.id == made["id"]]
    return demo, opened


def get_waits(http, speech_id, text):
    """GET이 만드는 중인 소리를 기다렸다가 낸다. 다 받으면 캐시에 있다."""
    started = time.perf_counter()
    response = http.get("/v1/speech/" + speech_id)
    took = time.perf_counter() - started
    assert response.status_code == 200 and response.headers["content-type"].startswith("audio/")
    assert main.tts_service.cached(text) == speech_id
    return took


# --- 1. 캐시 밖 안내에도 speech_id가 붙고 GET이 기다린다 -----------------------------------------------------


def test_course_preview_announce_starts_the_sound_and_the_get_waits(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch, delay_s=0.8)
    demo, opened = course_preview(http)
    said = opened.data.announce
    assert said is not None and said.speech_id  # 캐시에 없던 시각 문장인데도 소리 ID가 있다
    assert main.tts_service.cached(said.text) is None  # 아직 만드는 중(안내는 기다리지 않았다)
    assert get_waits(http, said.speech_id, said.text) > 0.3  # GET이 기다렸다
    assert set(split_sentences(said.text)) <= set(called)  # 문장마다 만들었다


def test_mode_button_announce_starts_the_sound_and_the_get_waits(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    counting_engine(monkeypatch, delay_s=0.8)
    demo = Demo(http)
    started = time.perf_counter()
    response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": new_id("m"), "mode": "daily"})
    assert response.status_code == 200, response.text
    assert time.perf_counter() - started < 0.8  # 버튼은 소리를 기다리지 않는다
    [event] = events(demo, "mode.changed")[-1:]
    said = event.data.announce
    assert said is not None and said.speech_id
    get_waits(http, said.speech_id, said.text)


def test_later_button_reply_starts_the_sound_and_a_replay_keeps_it(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    counting_engine(monkeypatch, delay_s=0.5)
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    request_id = new_id("later-btn")
    first = later_button(http, p1, request_id=request_id).json()
    reply = first["reply"]
    assert reply["speech_id"]
    again = later_button(http, p1, request_id=request_id).json()  # 재전송: 처음 reply(같은 speech_id)
    assert again["replayed"] and again["reply"]["speech_id"] == reply["speech_id"]
    get_waits(http, reply["speech_id"], reply["text"])


def test_a_sound_slower_than_the_get_wait_is_a_404_and_the_screen_reads_it(http, monkeypatch):
    """3.5초(여기서는 TTS_GET_WAIT_S=0.2) 안에 못 만들면 404: 화면·셸은 지금처럼 단말 TTS로 읽는다."""
    monkeypatch.setenv("TTS_ENGINE", "fake")
    monkeypatch.setenv("TTS_GET_WAIT_S", "0.2")
    counting_engine(monkeypatch, delay_s=1.0)
    demo, opened = course_preview(http)
    said = opened.data.announce
    assert said.speech_id and http.get("/v1/speech/" + said.speech_id).status_code == 404


# --- 2. 쉬는 중·꺼짐이면 None --------------------------------------------------------------------------------


def test_resting_gives_no_speech_id_for_a_new_sentence(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch)
    monkeypatch.setattr(main.tts_service, "resting", lambda: True)
    demo, opened = course_preview(http)
    assert opened.data.announce.speech_id is None  # 새 문장은 만들지 않는다: 단말 TTS
    assert not [x for x in called if x in split_sentences(opened.data.announce.text)]


def test_resting_still_uses_a_cached_announce(http, monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    counting_engine(monkeypatch)
    for text in core_module.ANNOUNCE_TEXT.values():  # 미리 만든 안내 소리
        for sentence, _ in main.tts_service.parts("fake", text):
            main.tts_service.pin("fake", sentence, engine.silent_mp3(len(sentence)))
    monkeypatch.setattr(main.tts_service, "resting", lambda: True)
    demo = Demo(http)
    response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": new_id("m"), "mode": "daily"})
    assert response.status_code == 200
    [event] = events(demo, "mode.changed")[-1:]
    said = event.data.announce
    assert said.speech_id and said.speech_id == main.tts_service.cached(said.text)


def test_tts_off_gives_no_speech_id(http):
    demo, opened = course_preview(http)  # TTS_ENGINE 없음(꺼짐)
    assert opened.data.announce is not None and opened.data.announce.speech_id is None


def test_timeout_rest_off_never_rests(monkeypatch):
    """시연 설정 TTS_TIMEOUT_REST=off: 시간 초과가 이어져도 쉬지 않는다."""
    monkeypatch.setenv("TTS_ENGINE", "fake")
    monkeypatch.setenv("TTS_TIMEOUT_REST", "off")
    service = main.tts_service
    with service._lock:
        service._rest_until = service._monotonic() + 30.0
    assert not service.resting()


# --- 3. 이벤트 루프 밖이면 캐시만 본다 ------------------------------------------------------------------------


def test_outside_an_event_loop_start_is_the_same_as_cached(monkeypatch):
    monkeypatch.setenv("TTS_ENGINE", "fake")
    called = counting_engine(monkeypatch)
    service = main.tts_service
    new_text = "지금 코스로는 오후 1시 24분에 돌아와요."
    assert service.start_for(new_text) is None and service.cached(new_text) is None
    assert called == []  # 만들지 않았다
    for sentence, _ in service.parts("fake", new_text):
        service.pin("fake", sentence, engine.silent_mp3(len(sentence)))
    assert service.start_for(new_text) == service.cached(new_text) is not None


def test_core_called_outside_a_loop_falls_back_to_the_cache(monkeypatch):
    """core를 이벤트 루프 밖(동기 호출)에서 부르면 announce는 캐시에 있을 때만 speech_id가 붙는다(만들지 않는다)."""
    monkeypatch.setenv("TTS_ENGINE", "fake")
    monkeypatch.setenv(scenario.ENV, "spec")
    called = counting_engine(monkeypatch)
    assert core_module.speech_start == main.tts_service.start_for
    with TestClient(main.app) as client:
        demo = Demo(client)
    published = []
    real = core_module.Work.publish

    def spy(self, session_id, kind, data, origin):
        published.append((kind, data))
        return real(self, session_id, kind, data, origin)

    monkeypatch.setattr(core_module.Work, "publish", spy)
    from schemas import ModeChange
    main.core.change_mode(demo.session, ModeChange(request_id=new_id("m"), mode="daily"))
    [said] = [data["announce"] for kind, data in published if kind == "mode.changed"]
    assert said is not None and said.speech_id is None and called == []


# --- 4. 소리 시작이 예외를 내도 버튼은 죽지 않는다(Fable 검토) -----------------------------------------------


def _broken(text):
    raise RuntimeError("소리 시작 실패")


def test_a_failing_sound_start_keeps_the_course_preview_and_the_mode_button(http, monkeypatch):
    monkeypatch.setattr(core_module, "speech_start", _broken)
    demo, opened = course_preview(http)  # 코스 만들기가 500이 아니고 변경안이 열린다
    assert opened.data.proposal.status == "open"
    assert opened.data.announce is not None and opened.data.announce.speech_id is None
    response = http.put("/v1/sessions/%s/mode" % demo.session, json={"request_id": new_id("m"), "mode": "daily"})
    assert response.status_code == 200, response.text
    [event] = events(demo, "mode.changed")[-1:]
    assert event.data.announce is not None and event.data.announce.speech_id is None


def test_a_failing_sound_start_keeps_the_later_button(http, monkeypatch):
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    monkeypatch.setattr(core_module, "speech_start", _broken)
    response = later_button(http, p1)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["proposal"]["status"] == "rejected" and body["reply"]["text"] and body["reply"]["speech_id"] is None
