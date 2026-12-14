"""시각 조건(return_by·arrive_by) 값 변환. 시각을 정하는 곳은 여기 하나다(core 계층, LLM PR 3b).

입력은 말한 그대로의 슬롯(value "H:MM", meridiem am|pm|none, nlu.timeparse가 만든 모양)이고, 출력은 원장에 넣는
두 자리 24시간 "HH:MM"이다. meridiem은 저장하지 않는다. 변환 표:

| meridiem | 말한 시 | 결과 |
|---|---|---|
| am | 1~11 | 그대로(01:00~11:59) |
| am | 12 | 00:MM (오전 12시 = 자정. 되읽기에 "밤 12시(자정)") |
| am | 0 | 00:MM (24시간 표기) |
| pm | 1~11 | +12(13:00~23:59) |
| pm | 12 | 12:MM (정오) |
| pm | 13~23 | 그대로(24시간 표기) |
| none | 1~11 | 지금(now) 이후 가장 가까운 시각(오전·오후 가운데). 아래 애매하면 묻는다 |
| none | 12 | 정오인지 자정인지 늘 묻는다 |
| none | 0, 13~23 | 그대로(24시간 표기라 애매하지 않다) |
| 없음(None) | - | 받지 않는다(규칙·LLM 변환기는 늘 채운다. 없으면 버그) |
| am 13~23, pm 0, 24시 이상, 분 60 이상, 모양이 다름 | - | 받지 않는다 |

none 1~11시가 애매해 확정하지 않고 묻는 경우(보기: 가까운 쪽 먼저, 오전·오후 둘):
- 가장 가까운 시각이 한밤·새벽(00:00~05:59)
- 지금 이후 30분 이내(CLOSE_MIN)
- 날짜를 넘김(가장 가까운 시각이 지금보다 이른 시계 시각 = 다음 날)
오전·오후를 말한 시각은 말한 대로 정한다(날짜는 보지 않는다).
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from schemas import TIME_CONDITION_KEYS

HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")   # 원장 값(두 자리 24시간)
_SPOKEN = re.compile(r"(\d{1,2}):([0-5]\d)")      # 슬롯 값(시는 한 자리도)
CLOSE_MIN = 30         # 지금 이후 이 분 이내면 묻는다
NIGHT_END_HOUR = 6     # 00:00~05:59는 한밤·새벽
_DAY = 24 * 60
KEY_NAMES = {"arrive_by": "도착은", "return_by": "돌아오는 시각은"}


@dataclass(frozen=True)
class TimeChoice:
    value: str  # "HH:MM"
    label: str  # "오후 3시"


@dataclass(frozen=True)
class Resolved:
    """value가 있으면 확정. 없으면 reason이 있고, 애매하면(물을 수 있으면) choices가 있다."""

    value: Optional[str] = None
    reason: Optional[str] = None  # invalid | missing_meridiem | noon_or_midnight | night | too_close | next_day
    choices: Tuple[TimeChoice, ...] = ()


def is_hhmm(value: Any) -> bool:
    return isinstance(value, str) and HHMM.fullmatch(value) is not None


def _fmt(minutes: int) -> str:
    return "%02d:%02d" % divmod(minutes % _DAY, 60)


def label(hhmm: str) -> str:
    """원장 값의 말하기 표현. 숫자는 이 값에서만 만든다(규칙 4). "15:30" → "오후 3시 30분"."""
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    if hour == 0:
        head = "밤 12시" + ("(자정)" if minute == 0 else "")
    elif hour == 12:
        head = "낮 12시" + ("(정오)" if minute == 0 else "")
    else:
        head = ("오전 %d시" % hour) if hour < 12 else ("오후 %d시" % (hour - 12))
    return head + (" %d분" % minute if minute else "")


def _choice(minutes: int) -> TimeChoice:
    value = _fmt(minutes)
    return TimeChoice(value, label(value))


def resolve(value: Any, meridiem: Optional[str], now: datetime) -> Resolved:
    """말한 시각 → 원장 값 "HH:MM"(모듈 설명의 표). now는 부르는 쪽이 준다(TurnContext.now)."""
    if meridiem is None:
        return Resolved(reason="missing_meridiem")
    match = _SPOKEN.fullmatch(value) if isinstance(value, str) else None
    if match is None or meridiem not in ("am", "pm", "none"):
        return Resolved(reason="invalid")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23:
        return Resolved(reason="invalid")
    if meridiem == "am":
        if hour > 12:
            return Resolved(reason="invalid")
        return Resolved(_fmt((hour % 12) * 60 + minute))
    if meridiem == "pm":
        if hour == 0:
            return Resolved(reason="invalid")
        return Resolved(_fmt((hour if hour >= 12 else hour + 12) * 60 + minute))
    if hour == 0 or hour >= 13:  # none이어도 24시간 표기는 애매하지 않다
        return Resolved(_fmt(hour * 60 + minute))
    am, pm = (hour % 12) * 60 + minute, (hour % 12 + 12) * 60 + minute
    if hour == 12:  # 정오(12:MM)인지 자정(00:MM)인지
        return Resolved(reason="noon_or_midnight", choices=(_choice(pm), _choice(am)))
    current = now.hour * 60 + now.minute

    def ahead(t: int) -> int:  # 지금 이후 몇 분 뒤인가(지금과 같으면 하루 뒤)
        return (t - current) % _DAY or _DAY
    nearest, other = (am, pm) if ahead(am) < ahead(pm) else (pm, am)
    choices = (_choice(nearest), _choice(other))
    if nearest < NIGHT_END_HOUR * 60:
        return Resolved(reason="night", choices=choices)
    if nearest < current:
        return Resolved(reason="next_day", choices=choices)
    if ahead(nearest) <= CLOSE_MIN:
        return Resolved(reason="too_close", choices=choices)
    return Resolved(_fmt(nearest))


@dataclass(frozen=True)
class TimeIssue:
    """슬롯 시각을 정할 수 없다. choices가 있으면 오전·오후를 묻고, 없으면 되묻기."""

    key: str
    reason: str
    choices: Tuple[TimeChoice, ...] = ()


def resolve_items(items: Any, now: datetime) -> Tuple[Any, List[Tuple[str, str]], Optional[TimeIssue]]:
    """의도의 conditions 슬롯에서 시각 키 값을 원장 값으로 바꾼다(음성 경로의 유일한 시각 변환).

    돌려주는 것: (바꾼 항목, 되읽을 [(키, "HH:MM")], 문제). 시각 키가 아닌 항목의 meridiem은 버린다(저장하지 않는다).
    지우기(remove)와 제한 없음(unlimited)은 값을 보지 않는다. 모양이 틀린 항목은 그대로 두어 condition_patch가 거른다."""
    if not isinstance(items, list):
        return items, [], None
    out: List[Any] = []
    said: List[Tuple[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            out.append(item)
            continue
        meridiem = item.get("meridiem")
        item = {k: v for k, v in item.items() if k != "meridiem"}
        key = item.get("key")
        if key in TIME_CONDITION_KEYS and not item.get("remove") and not item.get("unlimited"):
            result = resolve(item.get("value"), meridiem, now)
            if result.value is None:
                return items, [], TimeIssue(key, result.reason or "invalid", result.choices)
            item["value"] = result.value
            said = [p for p in said if p[0] != key] + [(key, result.value)]
        out.append(item)
    return out, said, None


def readback(said: Sequence[Tuple[str, str]]) -> str:
    """되읽기 문장의 앞부분: "도착은 오후 3시까지", 둘이면 쉼표로 잇는다. 값은 resolve가 만든 원장 값."""
    return ", ".join("%s %s까지" % (KEY_NAMES.get(key, key), label(value)) for key, value in said)


def meridiem_of(hhmm: str) -> str:
    """원장 값 보기를 고른 답의 meridiem(보기 값은 이미 24시간이라 그대로 정해진다)."""
    return "pm" if int(hhmm[:2]) >= 12 else "am"


def time_order_violation(values: Dict[str, Any]) -> bool:
    """귀가 시각이 도착 시각보다 이르거나 같은가(둘 다 원장 값일 때만 본다)."""
    arrive, ret = values.get("arrive_by"), values.get("return_by")
    return is_hhmm(arrive) and is_hhmm(ret) and ret <= arrive
