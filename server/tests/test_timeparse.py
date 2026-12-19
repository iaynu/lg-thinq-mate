"""시각 해석 순수 함수: 말한 그대로의 (시, 분, 오전·오후 표시)."""

import pytest

from nlu.timeparse import TimeOfDay, parse_time


@pytest.mark.parametrize("text,expected", [
    ("세 시", (3, 0, "none")), ("3시", (3, 0, "none")), ("세 시 반", (3, 30, "none")),
    ("세 시 삼십 분", (3, 30, "none")), ("3시 30분", (3, 30, "none")), ("3시 5분", (3, 5, "none")),
    ("열다섯 시", (15, 0, "pm")), ("15시", (15, 0, "pm")), ("13시", (13, 0, "pm")), ("23시 59분", (23, 59, "pm")),
    ("오후 세 시", (3, 0, "pm")), ("오전 아홉 시", (9, 0, "am")), ("밤 열 시", (10, 0, "pm")),
    ("저녁 일곱 시", (7, 0, "pm")), ("새벽 두 시", (2, 0, "am")), ("아침 여덟 시 반", (8, 30, "am")),
    ("정오", (12, 0, "pm")), ("자정", (0, 0, "am")),
    # 경계
    ("12시", (12, 0, "none")), ("열두 시", (12, 0, "none")), ("0시", (0, 0, "am")), ("24시", (0, 0, "am")),
    ("오전 12시", (12, 0, "am")), ("오후 12시", (12, 0, "pm")), ("밤 열두 시", (12, 0, "am")),
    ("1시", (1, 0, "none")), ("한 시", (1, 0, "none")), ("하나 시", (1, 0, "none")),
    # 한글 수사
    ("두 시", (2, 0, "none")), ("둘 시", (2, 0, "none")), ("네 시", (4, 0, "none")), ("다섯 시", (5, 0, "none")),
    ("여섯 시", (6, 0, "none")), ("일곱 시", (7, 0, "none")), ("여덟 시", (8, 0, "none")),
    ("아홉 시", (9, 0, "none")), ("열 시", (10, 0, "none")), ("열한 시", (11, 0, "none")),
    ("스물네 시", (0, 0, "am")), ("스물세 시", (23, 0, "pm")),
    # 끝말·요·공백·문장부호
    ("세 시까지", (3, 0, "none")), ("세 시에", (3, 0, "none")), ("세 시쯤", (3, 0, "none")),
    ("세 시 정도", (3, 0, "none")), ("세 시 이전", (3, 0, "none")), ("세 시 전에", (3, 0, "none")),
    ("세 시까지요", (3, 0, "none")), ("세 시쯤에요", (3, 0, "none")), ("  세 시 반!! ", (3, 30, "none")),
    ("오후 3시 30분까지", (3, 30, "pm")), ("6시 정각", (6, 0, "none")), ("세 시 이십오 분", (3, 25, "none")),
])
def test_parse(text, expected):
    assert parse_time(text) == TimeOfDay(*expected)


@pytest.mark.parametrize("text", [
    "25시", "99시", "3시 70분", "3시 60분", "오후 15시", "오전 0시", "오후 0시", "오전 24시", "", "시", "분", "세 시에 만나",
    "양평에 세 시까지", "카페", "세 시 세 시", "열세 분", "삼 시", "3시 반 반",
])
def test_not_a_time(text):
    assert parse_time(text) is None


def test_value_format_keeps_the_spoken_hour():
    assert parse_time("오후 세 시 반").value == "3:30"
    assert parse_time("열다섯 시").value == "15:00"
    assert parse_time("자정").value == "0:00"
    assert parse_time("3시 5분").value == "3:05"


def test_condition_slot_meridiem_field():
    """계약: ConditionSlot.meridiem은 선택 칸이다(am/pm/none). 없어도 기존 모양 그대로 통한다."""
    import schemas as s

    old = s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="rule",
                   slots={"conditions": [{"key": "parking", "value": True}]})
    assert s.validate_slots(old).conditions[0].meridiem is None
    for value in ("am", "pm", "none"):
        new = s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="rule", slots={
            "conditions": [{"key": "arrive_by", "value": "3:00", "meridiem": value}]})
        assert s.validate_slots(new).conditions[0].meridiem == value
    bad = s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="rule", slots={
        "conditions": [{"key": "arrive_by", "value": "3:00", "meridiem": "noon"}]})
    with pytest.raises(Exception):
        s.validate_slots(bad)


@pytest.mark.parametrize("text,expected", [
    ("낮 열한 시", (11, 0, "am")), ("낮 11시", (11, 0, "am")), ("점심 11시 반", (11, 30, "am")),
    ("낮 열두 시", (12, 0, "pm")), ("낮 한 시", (1, 0, "pm")), ("점심 열두 시", (12, 0, "pm")), ("낮 다섯 시", (5, 0, "pm")),
    ("밤 한 시", (1, 0, "am")), ("밤 2시 반", (2, 30, "am")), ("밤 네 시", (4, 0, "am")), ("밤 여섯 시", (6, 0, "pm")),
    ("밤 열한 시", (11, 0, "pm")), ("밤 열두 시", (12, 0, "am")),
    ("새벽 열두 시", (12, 0, "am")), ("새벽 한 시", (1, 0, "am")), ("새벽 여섯 시", (6, 0, "am")),
    ("아침 네 시", (4, 0, "am")), ("아침 열한 시", (11, 0, "am")),
    ("저녁 다섯 시", (5, 0, "pm")), ("저녁 열한 시", (11, 0, "pm")),
])
def test_daypart_hour_table_accepts(text, expected):
    assert parse_time(text) == TimeOfDay(*expected)


@pytest.mark.parametrize("text", [
    "저녁 12시", "저녁 열두 시", "아침 12시", "아침 열두 시", "아침 세 시", "저녁 네 시", "저녁 한 시", "새벽 일곱 시",
    "새벽 열한 시", "밤 다섯 시", "밤 열두 시 반 반", "낮 여섯 시", "낮 열 시", "점심 열 시", "낮 0시", "밤 13시", "새벽 0시",
    "24시 30분", "24시 1분", "오전 24시",
])
def test_daypart_hour_table_rejects(text):
    assert parse_time(text) is None


def test_24_oclock_stays_midnight():
    assert parse_time("24시") == TimeOfDay(0, 0, "am") and parse_time("스물네 시") == TimeOfDay(0, 0, "am")


def test_long_input_is_not_a_time_and_is_fast():
    import time

    texts = ("세 시" * 250_000, "1" * 1_000_000, "세 " * 500_000 + "시", "오후" * 500_000)
    for text in texts:
        assert parse_time(text) is None
    best = float("inf")
    for _ in range(5):  # 부하에 흔들리지 않게 한도를 넘으면 다시 재서 가장 빠른 값을 본다(정말 느리면 매번 느리다)
        start = time.perf_counter()
        for text in texts:
            parse_time(text)
        best = min(best, time.perf_counter() - start)
        if best < 0.1:
            break
    assert best < 0.1
    assert parse_time("오후 세 시 " + "반" * 5) is None
    assert parse_time("세 시") == TimeOfDay(3, 0, "none")  # 40자 이하는 그대로
