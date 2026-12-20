"""한국어 시각 표현을 말한 그대로 읽는 순수 함수. 시계를 보지 않는다.

parse_time("오후 세 시 반") -> TimeOfDay(hour=3, minute=30, meridiem="pm")
- hour·minute은 말한 그대로다. 오전·오후를 말했으면 1~12시, 24시간 표기(13~23시, 0시)면 그 시각 그대로.
- meridiem: "am"/"pm" = 사용자가 말함(또는 24시간 표기로 확정), "none" = 말하지 않음(12시간 표기 1~12시).
  오전·오후를 정하는 일(지금 시각 기준)은 core의 몫이다(이 함수는 하지 않는다).
- 시각이 아니거나(25시, 70분, "오후 15시"), 전체가 시각 표현이 아니면 None. 부분 일치는 만들지 않는다.
"""

import re
from typing import NamedTuple, Optional

from nlu.normalize import normalize


class TimeOfDay(NamedTuple):
    hour: int
    minute: int
    meridiem: str  # "am" | "pm" | "none"

    @property
    def value(self) -> str:
        """슬롯 값 "H:MM"(시는 말한 그대로, 분은 두 자리)."""
        return "%d:%02d" % (self.hour, self.minute)


_NATIVE_HOURS = {
    "한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6,
    "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "열한": 11, "열하나": 11, "열두": 12, "열둘": 12,
    "열세": 13, "열셋": 13, "열네": 14, "열넷": 14, "열다섯": 15, "열여섯": 16, "열일곱": 17,
    "열여덟": 18, "열아홉": 19, "스무": 20, "스물": 20, "스물한": 21, "스물하나": 21, "스물두": 22,
    "스물둘": 22, "스물세": 23, "스물셋": 23, "스물네": 24, "스물넷": 24,
}
_SINO_DIGITS = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}

_DAYPARTS = ("오전", "오후", "새벽", "아침", "낮", "점심", "저녁", "밤")

# 때를 나타내는 말마다 맞는 시(말한 1~12시)와 그때의 오전·오후. 표에 없는 시는 어긋난 말이라 None이다
# ("낮 열한 시"는 오전 11시, "밤 한 시"는 오전 1시, "저녁 열두 시"·"아침 열두 시"는 없다).
_DAYPART_HOURS = {
    "오전": {h: "am" for h in range(1, 13)},
    "오후": {h: "pm" for h in range(1, 13)},
    "새벽": {**{h: "am" for h in range(1, 7)}, 12: "am"},
    "아침": {h: "am" for h in range(4, 12)},
    "낮": {**{11: "am", 12: "pm"}, **{h: "pm" for h in range(1, 6)}},
    "점심": {**{11: "am", 12: "pm"}, **{h: "pm" for h in range(1, 6)}},
    "저녁": {h: "pm" for h in range(5, 12)},
    "밤": {**{h: "pm" for h in range(6, 12)}, **{12: "am"}, **{h: "am" for h in range(1, 5)}},  # 밤 12시 = 자정
}
MAX_TEXT_LEN = 40  # 이보다 긴 입력은 시각 표현이 아니다(정규식에 긴 입력을 넣지 않는다)
_TAILS = ("전에", "이전", "까지", "정도", "쯤", "에")  # 끝에서 떼는 말(긴 것부터)


def _sino(text: str) -> Optional[int]:
    """한자어 수 0~99("삼십오" → 35, "오" → 5, "십" → 10). 아라비아 숫자도 받는다."""
    if text.isdigit():
        return int(text) if len(text) <= 2 else None
    if text == "영":
        return 0
    tens, _, ones = text.partition("십")
    if "십" not in text:
        return _SINO_DIGITS.get(text)
    if tens == "":
        t = 1
    elif tens in _SINO_DIGITS:
        t = _SINO_DIGITS[tens]
    else:
        return None
    if ones == "":
        return t * 10
    return t * 10 + _SINO_DIGITS[ones] if ones in _SINO_DIGITS else None


def _hour(text: str) -> Optional[int]:
    if text.isdigit():
        return int(text) if len(text) <= 2 else None
    return _NATIVE_HOURS.get(text)


_HOUR_WORDS = "|".join(sorted(_NATIVE_HOURS, key=len, reverse=True))
_CLOCK = re.compile(
    r"^(?P<hour>\d{1,2}|" + _HOUR_WORDS + r")시"
    r"(?:(?P<half>반)|(?P<minute>\d{1,2}|[영일이삼사오육칠팔구십]{1,3})분|정각)?$"
)


# 시각 질문(귀가·도착)이 걸려 있을 때만 쓰는 답의 끝말(말 범위 측정 2026-12-21). 떼고 남은 말이 시각 전체일 때만 답이다.
# "넘으면 안 돼"·"넘지 마"는 "그 시각까지"와 같은 뜻이다. 묻는 말("도착 가능해요?")과 긴 말은 넣지 않는다(LLM 몫).
_ANSWER_TAILS = tuple(sorted({normalize(t) for t in (
    "넘으면 안 돼", "넘으면 안 되는데", "넘으면 안 돼요", "는 넘지 마", "넘지 마", "넘기지 마",
    "전에만 들어가면 돼", "전에 들어가면 돼", "까지 들어가면 돼", "까지 와 줘", "까지 와줘", "에 와 줘", "까지 돌아올게",
    "에 집 가야 돼", "까지 집 가야 돼", "에 집에 가야 돼", "말하는 거야", "말이야", "도착이요", "도착이", "도착", "에 도착",
    "까지 도착", "로 해 줘", "으로 해 줘", "로 할게", "로 할래", "전이요", "전이",
)}, key=len, reverse=True))
_ANSWER_HEAD = re.compile(r"^(?:아니|아니야|그게아니라)?(?:[가-힣]{1,4}말고)")  # "아니 아침 말고 저녁 여섯 시"


def parse_time_answer(text: str) -> Optional[TimeOfDay]:
    """시각 질문의 답 한 문장. parse_time이 못 읽을 때 닫힌 앞말("아니 아침 말고")·끝말을 하나씩 떼고 다시 읽는다."""
    found = parse_time(text)
    if found is not None or len(text) > MAX_TEXT_LEN:
        return found
    norm = normalize(text)
    if norm.endswith("요"):
        norm = norm[:-1]
    head = _ANSWER_HEAD.match(norm)
    if head and len(norm) > head.end():
        norm = norm[head.end():]
        found = parse_time(norm)
        if found is not None:
            return found
    for tail in _ANSWER_TAILS:
        if norm.endswith(tail) and len(norm) > len(tail):
            return parse_time(norm[: -len(tail)])
    return None


def parse_time(text: str) -> Optional[TimeOfDay]:
    if len(text) > MAX_TEXT_LEN:
        return None
    norm = normalize(text)
    if norm.endswith("요"):
        norm = norm[:-1]
    stripped = True
    while stripped:
        stripped = False
        for tail in _TAILS:
            if norm.endswith(tail) and len(norm) > len(tail):
                norm = norm[: -len(tail)]
                stripped = True
                break
    daypart = None
    for word in _DAYPARTS:
        if norm.startswith(word) and len(norm) > len(word):
            daypart, norm = word, norm[len(word):]
            break
    if norm == "정오":
        return TimeOfDay(12, 0, "pm")
    if norm in ("자정", "자정이"):  # "자정이요"
        return TimeOfDay(0, 0, "am")
    m = _CLOCK.match(norm)
    if not m:
        return None
    hour = _hour(m.group("hour"))
    if hour is None or hour > 24:
        return None
    if m.group("half"):
        minute = 30
    elif m.group("minute") is not None:
        minute = _sino(m.group("minute"))
        if minute is None or minute > 59:
            return None
    else:
        minute = 0
    if hour == 24:  # "24시"는 하루의 끝 = 0시. "24시 30분"은 없는 시각이다
        if daypart is not None or minute != 0:
            return None
        return TimeOfDay(0, 0, "am")
    if daypart is None:
        if hour >= 13:
            return TimeOfDay(hour, minute, "pm")
        if hour == 0:
            return TimeOfDay(0, minute, "am")
        return TimeOfDay(hour, minute, "none")
    meridiem = _DAYPART_HOURS[daypart].get(hour)  # 0시·13시 이상, 때와 어긋난 시는 표에 없다
    if meridiem is None:
        return None
    return TimeOfDay(hour, minute, meridiem)
