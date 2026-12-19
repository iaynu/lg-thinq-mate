"""MVP 시연 흐름(STUB_MODE=m3,m7, TRAVEL_SIM_START 오전): 말 이해와 엔진이 같은 시연 시각으로 판단한다. LLM은 가짜 응답이다."""

import itertools
import json
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import clock, main
from app.times import resolve
from nlu import llm, openai_client
from nlu.times import spoken_times
from travel.context import KST, contexts
from travel.engine import SimClock

_ids = itertools.count(1)
LATE = "여섯 시까지 돌아와야 해"
MORNING = datetime(2026, 12, 19, 10, 0, tzinfo=KST)  # TRAVEL_SIM_START


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())


def real_time_is(monkeypatch, hour):
    now = datetime(2026, 12, 13, hour, 0, tzinfo=KST)
    monkeypatch.setattr(clock, "now", lambda: now)
    return now


def new_id(prefix="mvp"):
    return "%s-%d" % (prefix, next(_ids))


def hear(trip_id, text=LATE):
    """말한 시각을 core가 이 여행의 시각으로 정한 값. 묻거나 받지 않으면 None."""
    return [resolve(t.value, t.meridiem, clock.trip_now(trip_id)).value for t in spoken_times(text)]


# --- 시계 --------------------------------------------------------------------------


@pytest.mark.parametrize("trip_id", [None, "mvp-never-computed"])
def test_without_a_context_the_demo_start_is_used_and_nothing_is_created(monkeypatch, trip_id):
    real_time_is(monkeypatch, 21)
    before = dict(contexts._trips)
    assert hear(trip_id) == ["18:00"]
    assert contexts._trips == before  # 시각을 읽는 일이 여행 문맥(과 시연 시계의 시작)을 만들지 않는다


def test_existing_context_gives_its_own_running_time(monkeypatch):
    real_time_is(monkeypatch, 9)
    trip_id, real = new_id(), [MORNING]
    contexts.start(trip_id, SimClock(MORNING, speed=1.0, real_now=lambda: real[0]))
    assert hear(trip_id) == ["18:00"]
    real[0] += timedelta(hours=9)  # 시연 시각 19:00: 오늘 안에 남은 여섯 시가 없어 묻는다
    assert clock.trip_now(trip_id) == MORNING + timedelta(hours=9)
    assert hear(trip_id) == [None]
    contexts.discard(trip_id)
    assert hear(trip_id) == ["18:00"]  # 버린 여행을 되살리지 않는다
    assert contexts.discard(trip_id) is False


def test_engine_and_nlu_read_the_same_time(monkeypatch):
    real_time_is(monkeypatch, 21)
    trip_id = new_id()
    ctx = contexts.get(trip_id)
    engine_now = ctx.now()[0]  # 먼저 읽은 쪽이 늘 이르다
    assert timedelta(0) <= clock.trip_now(trip_id) - engine_now < timedelta(seconds=5)
    contexts.discard(trip_id)


@pytest.mark.parametrize("stub_mode", ["1", "", "m3,m4,m5,m7"])
def test_stub_m5_ignores_the_demo_time(monkeypatch, stub_mode):
    """stub M5는 TRAVEL_SIM_START를 쓰지 않으므로 말 이해도 지금과 같이 서버 시각을 쓴다."""
    monkeypatch.setenv("STUB_MODE", stub_mode)
    real = real_time_is(monkeypatch, 21)
    assert clock.trip_now("t") == real
    assert hear("t") == [None]
    real_time_is(monkeypatch, 13)
    assert hear("t") == ["18:00"]


def test_without_demo_start_the_server_time_is_used(monkeypatch):
    monkeypatch.delenv("TRAVEL_SIM_START")
    real = real_time_is(monkeypatch, 21)
    assert clock.trip_now("mvp-none") == real
    assert hear("mvp-none") == [None]


@pytest.mark.pipeline
def test_bad_demo_start_asks_again_instead_of_guessing(monkeypatch):
    with TestClient(main.app) as http:
        demo = Demo(http)
        monkeypatch.setenv("TRAVEL_SIM_START", "열 시")
        real_time_is(monkeypatch, 13)
        assert demo.say(LATE).template_id == "clarify.unknown"
        assert demo.say("비 오면 실내로").template_id == "cond.applied"  # 시각이 없는 말은 그대로 처리한다
        assert [c["key"] for c in demo.ledger()["conditions"]] == ["weather"]


@pytest.mark.pipeline
def test_time_question_uses_the_demo_time_and_expires(monkeypatch):
    """"열 시 이십 분"은 시연 시각 10:00의 20분 뒤라 묻는다. 질문은 60초·버전 규칙(세션 질문)을 따른다."""
    real_time_is(monkeypatch, 21)
    ticks = [1000.0]
    with TestClient(main.app) as http:
        demo = Demo(http)
        monkeypatch.setattr(clock, "monotonic", lambda: ticks[0])
        asked = demo.say("열 시 이십 분까지 돌아와야 해")
        assert (asked.template_id, asked.text) == ("ask.time_choice", "오전 10시 20분이요, 오후 10시 20분이요?")
        ticks[0] += 61
        assert demo.say("오후").pending_question is None and demo.ledger()["conditions"] == []
        assert demo.say("열 시 이십 분까지 돌아와야 해").pending_question is not None
        assert demo.say("오후").text == "돌아오는 시각은 오후 10시 20분까지로 할게요."
        assert [c["value"] for c in demo.ledger()["conditions"]] == ["22:20"]


# --- 끝에서 끝 -----------------------------------------------------------------------


def fake_llm(monkeypatch, answers):
    """발화별 가짜 LLM 응답. 표에 없는 발화가 LLM까지 가면 실패한다."""
    asked = []

    def post(body, key, deadline):
        [user] = [m for m in json.loads(body)["input"] if m["role"] == "user"]
        utterance = json.loads(user["content"])["utterance"]
        asked.append(utterance)
        answer = {"intent": answers[utterance], "certainty": "clear", "unsupported": [],
                  "slots": dict.fromkeys(llm._Slots.model_fields)}
        return json.dumps({"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(answer)}]}]}).encode("utf-8")

    monkeypatch.setenv(openai_client.KEY_ENV, "test-key-not-real")
    monkeypatch.setenv("NLU_PROVIDER", "openai")  # OpenAI 갈래는 명시 스위치로만 켠다
    monkeypatch.setattr(openai_client, "_post", post)
    return asked


def spoken_replies(session, turn_id, limit_s=30.0):
    """턴이 말하기(speaking)까지 가서 그 turn.state 이벤트가 나올 때까지 기다려 그 응답들을 돌려준다.
    서버는 턴 기록을 저장한 다음 이벤트를 발행한다(core commit): 상태가 speaking으로 보여도 이벤트는 아주 잠깐 뒤에
    올 수 있으므로 상태가 아니라 이벤트를 기다린다. 넉넉히 기다린다(부하가 큰 컴퓨터에서도 같은 결과, 보통 0.1초 안)."""
    until = time.monotonic() + limit_s
    while True:
        replies = [e.data.reply for e in main.core.bus.history(session)
                   if e.type == "turn.state" and e.data.turn_id == turn_id and e.data.state == "speaking"]
        state = main.core.turn(turn_id).state
        if replies or state not in ("processing", "speaking") or time.monotonic() >= until:
            break
        time.sleep(0.01)
    assert state == "speaking" and replies, "턴이 말하기까지 가지 않았다: %s" % state
    return replies


class Demo:
    """화면처럼 REST와 대화 턴을 보낸다."""

    def __init__(self, http):
        self.http, self.session = http, new_id("mvp-session")
        self.trip_id = self.post("/v1/trips", session_id=self.session)["id"]

    def post(self, url, **body):
        response = self.http.post(url, json={"request_id": new_id("mvp-req"), **body})
        assert response.status_code in (200, 202), response.text
        return response.json()

    def say(self, text, **observed):
        turn_id = new_id("mvp-turn")
        self.post("/v1/turns", id=turn_id, session_id=self.session, input_mode="voice", text=text, barge_in=False,
                  observed=observed)
        [reply] = spoken_replies(self.session, turn_id)
        return reply

    def ledger(self):
        return self.http.get("/v1/trips/%s/conditions" % self.trip_id).json()

    def proposal_status(self, proposal_id):
        with main.core.store.transaction():
            return main.core.store.get_proposal(proposal_id).status

    def draft(self, candidate_ids, list_version):
        return self.post("/v1/itineraries", trip_id=self.trip_id, candidate_ids=candidate_ids,
                         list_version=list_version)["proposal"]

    def approve(self, proposal):
        return self.post("/v1/proposals/%s/decision" % proposal["id"], base_version=proposal["base_version"],
                         decision="approve", input_mode="touch")["itinerary"]


@pytest.mark.pipeline
@pytest.mark.parametrize("real_hour", [10, 21])
def test_demo_flow_is_the_same_at_any_real_time(monkeypatch, real_hour):
    real_now = real_time_is(monkeypatch, real_hour)
    asked = fake_llm(monkeypatch, {"응, 근데 다른 데 없어?": "approve"})
    with TestClient(main.app) as http:
        demo = Demo(http)

        # 조건: 시연 시각이 오전이라 "여섯 시"는 18:00이다. 기록 시각은 실제 시각이다.
        heard = demo.say(LATE)
        assert (heard.template_id, heard.text) == ("cond.applied.time", "돌아오는 시각은 오후 6시까지로 할게요.")
        [saved] = demo.ledger()["conditions"]
        assert (saved["key"], saved["value"]) == ("return_by", "18:00")
        assert datetime.fromisoformat(saved["updated_at"].replace("Z", "+00:00")) == real_now

        # 추천: 말로도, 버튼(REST)으로도 된다
        assert demo.say("추천해 줘").template_id == "rec.many.noq"
        listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        assert all(c["place"]["name"] and c["travel_min"] > 0 for c in listed["candidates"])

        # 코스 초안은 승인 전이다
        first = demo.draft([ids["fx-bakery"], ids["fx-gallery"]], listed["list_version"])
        [check] = [c for c in first["proposed"]["checks"] if c["key"] == "return_by"]
        assert (check["state"], check["basis_clock"]) == ("met", "sim")
        assert first["status"] == "open" and first["base_version"] == 0

        # 승인 질문을 받은 뒤의 "응, 근데 다른 데 없어?"는 LLM이 승인이라고 해도 승인이 아니다
        assert demo.say("응", proposal_id=first["id"]).pending_question.proposal_id == first["id"]
        assert demo.say("응, 근데 다른 데 없어?", proposal_id=first["id"]).template_id == "clarify.unknown"
        assert demo.proposal_status(first["id"]) == "open"
        assert asked == ["응, 근데 다른 데 없어?"]  # "추천해 줘"는 LLM을 부르지 않는다

        # 승인, 두 번째 코스, 되돌리기
        assert demo.say("응", proposal_id=first["id"]).template_id == "ack.approved.course"  # 첫 코스 초안의 승인: "코스를 확정했어요. 첫 목적지인 …로 안내할게요."
        assert demo.proposal_status(first["id"]) == "approved"
        second = demo.approve(demo.draft([ids["fx-gallery"]], listed["list_version"]))
        assert second["version"] == 2 and [x["place_id"] for x in second["stops"]] == ["fx-gallery"]
        back = demo.post("/v1/trips/%s/revert" % demo.trip_id, base_version=2)["proposal"]
        assert back["trigger"] == "revert" and back["status"] == "open"
        third = demo.approve(back)
        assert third["version"] == 3
        assert [x["place_id"] for x in third["stops"]] == [x["place_id"] for x in first["proposed"]["stops"]]

        demo.post("/v1/trips/%s/end" % demo.trip_id)
        assert contexts.discard(demo.trip_id) is False
