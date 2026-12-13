"""M2 시각 규칙: 말한 시각 → "HH:MM", 어느 조건 키인지, 모호하면 되묻기."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import schemas as s
from app import clock
from nlu import TEMPLATE_IDS, openai_client, understand
from nlu.times import spoken_times

KST = timezone(timedelta(hours=9))


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv(openai_client.KEY_ENV, raising=False)


def at(monkeypatch, hour, minute=0):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 13, hour, minute, tzinfo=KST))


def question(key, kind="condition_value"):
    return s.PendingQuestion(question_id="q", kind=kind, condition_key=key)


def run(text, pending=None):
    return asyncio.run(understand(text, s.UnderstandContext(session_id="s", pending_question=pending)))


def conditions(intent):
    return [(c["key"], c["value"]) for c in intent.slots.get("conditions", [])]


def asks_again(intent):
    return (intent.type == s.IntentType.UNKNOWN and intent.needs_clarification and intent.slots == {}
            and intent.clarify_question_id in TEMPLATE_IDS)


# --- 시각 표현 표 -------------------------------------------------------------------


@pytest.mark.parametrize("text,value", [
    ("저녁 6시 반", "18:30"), ("저녁 여섯 시 반", "18:30"), ("18시 30분", "18:30"), ("18시30분", "18:30"),
    ("18:30", "18:30"), ("오후 세 시", "15:00"), ("오후 3시 5분", "15:05"), ("오전 열한 시", "11:00"),
    ("오전 9시 십오 분", "09:15"), ("오후 열두 시 이십 오 분", "12:25"), ("새벽 두 시", "02:00"),
    ("아침 여덟 시", "08:00"), ("낮 열두 시", "12:00"), ("낮 2시", "14:00"), ("점심 한 시", "13:00"),
    ("밤 열 시", "22:00"), ("밤 12시", "00:00"), ("밤 한 시", "01:00"), ("정오", "12:00"), ("자정", "00:00"),
    ("오후 18시", "18:00"), ("0시", "00:00"), ("06:30", "06:30"), ("저녁여섯시", "18:00"), ("오늘밤 9시", "21:00"),
    ("저녁에 일곱 시", "19:00"), ("오후 세 시 정각", "15:00"),
])
def test_explicit_times_do_not_read_the_clock(monkeypatch, text, value):
    def no_clock():
        raise AssertionError("분명한 시각에는 시계를 읽지 않는다")

    monkeypatch.setattr(clock, "now", no_clock)
    assert [t.value for t in spoken_times(text)] == [value]


@pytest.mark.parametrize("text", [
    "오전 12시", "저녁 열두 시", "아침 세 시", "오전 18시", "저녁 08:00", "25시", "오후 세 시 70분",
    "오후 여섯 시 십 분 전", "내일 오후 세 시", "토요일 오후 세 시", "오후 여섯 시 이후", "오후 세 시부터",
])
def test_unclear_times_have_no_value(text):
    assert [t.value for t in spoken_times(text)] == [None]


@pytest.mark.parametrize("text", [
    "두 시간 정도", "1시간 반", "네 시작해", "30분 거리", "세 번째", "다시 추천해 줘", "그 도시로", "추천해 줘", "오후에 가자",
])
def test_not_a_time(text):
    assert spoken_times(text) == []


@pytest.mark.parametrize("now,text,value", [
    ((13, 0), "여섯 시", "18:00"), ((5, 0), "여섯 시", "06:00"), ((9, 0), "열 시", "10:00"),
    ((17, 59), "여섯 시", "18:00"), ((18, 0), "여섯 시 반", "18:30"), ((11, 0), "열두 시", "12:00"),
    # 오늘 안에 남은 시각이 없으면 내일 새벽으로 정하지 않고 되묻는다
    ((18, 0), "여섯 시", None), ((19, 0), "여섯 시", None), ((13, 0), "열두 시", None),
    # 떨어져 있는 "밤·저녁"과 어긋날 수 있으면 되묻는다
    ((8, 0), "밤에는 아홉 시까지", None), ((8, 0), "저녁 먹고 아홉 시까지", None),
])
def test_bare_hour_is_the_nearest_one_left_today(monkeypatch, now, text, value):
    at(monkeypatch, *now)
    assert [t.value for t in spoken_times(text)] == [value]


def test_clock_is_read_in_kst(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 13, 4, 0, tzinfo=timezone.utc))  # KST 13시
    assert spoken_times("여섯 시")[0].value == "18:00"


def test_without_a_clock_a_bare_hour_is_asked_again(monkeypatch):
    def broken():
        raise ImportError("planner")

    monkeypatch.setattr(clock, "now", broken)
    assert asks_again(run("여섯 시까지 돌아와야 해"))
    assert conditions(run("저녁 여섯 시까지 돌아와야 해")) == [("return_by", "18:00")]


# --- 어느 조건 키인가 -----------------------------------------------------------------


@pytest.mark.parametrize("text,key", [
    ("여섯 시까지 돌아와야 해", "return_by"), ("저녁 여섯 시까지는 집에 들어가야 돼", "return_by"),
    ("여섯 시까지 귀가해야 해요", "return_by"), ("늦어도 여섯 시까지 집에 도착해야 해", "return_by"),
    ("여섯 시까지 도착해야 해", "arrive_by"), ("오늘 여섯 시 전에 도착하고 싶어", "arrive_by"),
])
def test_words_decide_the_key_before_the_question(monkeypatch, text, key):
    at(monkeypatch, 13)
    other = {"return_by": "arrive_by", "arrive_by": "return_by"}[key]
    for pending in (None, question(other)):
        intent = run(text, pending)
        assert intent.type == s.IntentType.SET_CONDITION and conditions(intent) == [(key, "18:00")]
        assert (intent.source, intent.confidence) == ("rule", 1.0)
        s.validate_slots(intent)


@pytest.mark.parametrize("key", ["return_by", "arrive_by"])
@pytest.mark.parametrize("text", ["세 시까지", "세 시", "오후 세 시까지 가야 해"])
def test_question_decides_the_key(monkeypatch, text, key):
    at(monkeypatch, 13)
    assert conditions(run(text, question(key))) == [(key, "15:00")]


@pytest.mark.parametrize("pending", [None, question("parking"), question(None), question("arrive_by", "other")])
def test_unknown_key_is_asked_again(monkeypatch, pending):
    at(monkeypatch, 13)
    intent = run("세 시까지", pending)
    assert asks_again(intent) and intent.source == "rule"


@pytest.mark.parametrize("text", [
    "여섯 시까지 돌아올 필요 없어", "여섯 시까지 돌아올 수 있어", "여섯 시까지 돌아와야 해?", "여섯 시 말고 일곱 시까지 돌아와야 해",
    "여섯 시까지 돌아오면 안 돼", "여섯 시에 출발해서 돌아오자", "양평 세 시까지 도착", "세 시까지 도착하고 여섯 시까지 돌아와야 해",
])
def test_anything_more_than_a_time_is_not_a_rule(monkeypatch, text):
    """남는 말이 있으면 규칙이 조건을 바꾸지 않는다(여기서는 키가 없어 LLM도 쓰지 않는다)."""
    at(monkeypatch, 13)
    intent = run(text)
    assert asks_again(intent) and intent.source == "fallback"
