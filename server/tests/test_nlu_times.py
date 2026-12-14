"""문장 속 시각 찾기: 말한 그대로의 시각(H:MM + meridiem)과 조건 키. 오전·오후는 core가 정한다(test_time_core.py)."""

import asyncio

import pytest

import schemas as s
from app import clock
from nlu import TEMPLATE_IDS, openai_client, understand
from nlu.times import spoken_times


@pytest.fixture(autouse=True)
def no_key_no_clock(monkeypatch):
    def no_clock(*_args):
        raise AssertionError("M2는 시계를 읽지 않는다")

    monkeypatch.delenv(openai_client.KEY_ENV, raising=False)
    monkeypatch.setattr(clock, "now", no_clock)
    monkeypatch.setattr(clock, "trip_now", no_clock)


def question(key, kind="condition_value"):
    return s.PendingQuestion(question_id="q", kind=kind, condition_key=key)


def run(text, pending=None):
    return asyncio.run(understand(text, s.UnderstandContext(session_id="s", pending_question=pending)))


def conditions(intent):
    return [(c["key"], c["value"], c["meridiem"]) for c in intent.slots.get("conditions", [])]


def asks_again(intent):
    return (intent.type == s.IntentType.UNKNOWN and intent.needs_clarification and intent.slots == {}
            and intent.clarify_question_id in TEMPLATE_IDS)


# --- 시각 표현 표 -------------------------------------------------------------------


@pytest.mark.parametrize("text,value,meridiem", [
    ("저녁 6시 반", "6:30", "pm"), ("18시30분", "18:30", "pm"), ("18:30", "18:30", "pm"), ("오후 3시 5분", "3:05", "pm"),
    ("오전 9시 십오 분", "9:15", "am"), ("오후 열두 시 이십 오 분", "12:25", "pm"), ("낮 2시", "2:00", "pm"),
    ("밤 한 시", "1:00", "am"), ("정오", "12:00", "pm"), ("자정", "0:00", "am"), ("0시", "0:00", "am"),
    ("저녁여섯시", "6:00", "pm"), ("오늘밤 9시", "9:00", "pm"), ("저녁에 일곱 시", "7:00", "pm"), ("오전 12시", "12:00", "am"),
    ("여섯 시", "6:00", "none"), ("열 두 시 반", "12:30", "none"), ("6:30", "6:30", "none"), ("오후 세 시 정각", "3:00", "pm"),
])
def test_times_are_read_as_spoken(text, value, meridiem):
    [found] = spoken_times("그럼 " + text)
    assert (found.value, found.meridiem) == (value, meridiem)


@pytest.mark.parametrize("text", [
    "저녁 열두 시", "아침 세 시", "오전 18시", "25시", "오후 세 시 70분",
    "오후 여섯 시 십 분 전", "내일 오후 세 시", "토요일 오후 세 시", "오후 여섯 시 이후", "오후 세 시부터",
    "밤에는 아홉 시까지", "저녁 먹고 아홉 시까지",  # 떨어져 있는 "밤·저녁"이 이 시각에 걸리는지 알 수 없다
])
def test_unclear_times_have_no_value(text):
    assert [t.value for t in spoken_times(text)] == [None]


@pytest.mark.parametrize("text,same,other", [
    ("여섯 시", ["06:00", "18:00"], ["18:30", "19:00"]), ("저녁 여섯 시", ["18:00"], ["06:00"]),
    ("오전 12시", ["00:00"], ["12:00"]), ("18시", ["18:00"], ["06:00"]),
])
def test_matches_a_stored_time(text, same, other):
    [found] = spoken_times(text)
    assert all(found.matches(v) for v in same) and not any(found.matches(v) for v in other)


@pytest.mark.parametrize("text", [
    "두 시간 정도", "1시간 반", "네 시작해", "30분 거리", "세 번째", "다시 추천해 줘", "그 도시로", "추천해 줘", "오후에 가자",
])
def test_not_a_time(text):
    assert spoken_times(text) == []


# --- 어느 조건 키인가 -----------------------------------------------------------------


@pytest.mark.parametrize("text,key", [
    ("여섯 시까지 돌아와야 해", "return_by"), ("저녁 여섯 시까지는 집에 들어가야 돼", "return_by"),
    ("여섯 시까지 귀가해야 해요", "return_by"), ("늦어도 여섯 시까지 집에 도착해야 해", "return_by"),
    ("여섯 시까지 도착해야 해", "arrive_by"), ("오늘 여섯 시 전에 도착하고 싶어", "arrive_by"),
])
def test_words_decide_the_key_before_the_question(text, key):
    other = {"return_by": "arrive_by", "arrive_by": "return_by"}[key]
    for pending in (None, question(other)):
        intent = run(text, pending)
        assert intent.type == s.IntentType.SET_CONDITION and conditions(intent) == [(key, "6:00", "pm" if "저녁" in text else "none")]
        assert (intent.source, intent.confidence) == ("rule", 1.0)
        s.validate_slots(intent)


@pytest.mark.parametrize("key", ["return_by", "arrive_by"])
@pytest.mark.parametrize("text", ["세 시까지", "세 시", "오후 세 시까지 가야 해"])
def test_question_decides_the_key(text, key):
    assert conditions(run(text, question(key))) == [(key, "3:00", "pm" if "오후" in text else "none")]


@pytest.mark.parametrize("pending", [None, question("parking"), question(None), question("arrive_by", "other")])
def test_unknown_key_is_asked_again(pending):
    intent = run("세 시까지", pending)
    assert asks_again(intent) and intent.source == "rule"


@pytest.mark.parametrize("text", [
    "여섯 시까지 돌아올 필요 없어", "여섯 시까지 돌아올 수 있어", "여섯 시까지 돌아와야 해?", "여섯 시 말고 일곱 시까지 돌아와야 해",
    "여섯 시까지 돌아오면 안 돼", "여섯 시에 출발해서 돌아오자", "양평 세 시까지 도착", "세 시까지 도착하고 여섯 시까지 돌아와야 해",
])
def test_anything_more_than_a_time_is_not_a_rule(text):
    """남는 말이 있으면 규칙이 조건을 바꾸지 않는다(여기서는 키가 없어 LLM도 쓰지 않는다)."""
    intent = run(text)
    assert asks_again(intent) and intent.source == "fallback"
