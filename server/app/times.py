"""시각 조건(return_by·arrive_by) 값 변환. 시각을 정하는 곳은 여기 하나다(core 계층, LLM PR 3b).

입력은 말한 그대로의 슬롯(value "H:MM", meridiem am|pm|none, nlu.timeparse가 만든 모양)이고, 출력은 원장에 넣는
두 자리 24시간 "HH:MM"이다. meridiem은 저장하지 않는다. 숫자는 ASCII 0~9만 받는다(전각 숫자는 받지 않는다). 변환 표:

| meridiem | 말한 시 | 결과 |
|---|---|---|
| am | 1~11 | 그대로(01:00~11:59) |
| am | 12 | 00:MM (오전 12시 = 자정. 되읽기에 "자정") |
| am | 0 | 00:MM (24시간 표기) |
| pm | 1~11 | +12(13:00~23:59) |
| pm | 12 | 12:MM (정오) |
| pm | 13~23 | 그대로(24시간 표기) |
| none | 1~11 | 지금(now) 이후 가장 가까운 시각(오전·오후 가운데). 아래 애매하면 묻는다 |
| none | 12 | 정오인지 자정인지 늘 묻는다(아래 순서 거르기로 보기가 하나만 남으면 그 값) |
| none | 0, 13~23 | 그대로(24시간 표기라 애매하지 않다) |
| 없음(None) | - | 받지 않는다(규칙·LLM 변환기는 늘 채운다. 없으면 버그) |
| am 13~23, pm 0, 24시 이상, 분 60 이상, 모양이 다름 | - | 받지 않는다 |

none 1~11시가 애매해 확정하지 않고 묻는 경우(보기: 가까운 쪽 먼저, 오전·오후 둘):
- 가장 가까운 시각이 한밤·새벽(00:00~05:59)
- 지금 이후 30분 이내(CLOSE_MIN)
- 날짜를 넘김(가장 가까운 시각이 지금보다 이른 시계 시각 = 다음 날)
오전·오후를 말한 시각은 말한 대로 정한다(날짜는 보지 않는다).

날짜 없는 원장 시각 "HH:MM"의 뜻(주인 결정 2026-12-14): 값을 정한 때(clock.now()) 이후 처음 오는 그 시각이다(이미
지났으면 내일). 날짜를 말하거나 고르는 경우는 아직 다루지 않는다.

계약 1.5.1: 서버가 값을 정할 때 날짜까지 정해(due_at) TripCondition.due_at에 함께 담는다(core.apply_patch). 도착·귀가
순서는 due_at으로 비교한다(ledger_order_violation, 아래 순서 거르기도 원장 값은 그 due_at을 쓴다). 그래서 도착 시각이
지난 뒤에도(도착 15:00, 지금 15:30) 귀가 시각을 바꿀 수 있다: 예전처럼 도착을 "지금 이후 처음 오는 15:00 = 내일"로
다시 읽지 않는다. due_at이 없는 옛 원장 값만 지금 기준으로 읽는다.

도착(arrive_by)과 귀가(return_by)의 순서(due: 날짜까지 정한 시각):
- 귀가는 도착 이후에 와야 한다: due(귀가) > due(도착). 도착 22:00·귀가 01:00(지금 16:00)은 자정을 넘긴 정상 순서다.
  자정 귀가 00:00은 다음 날로 정해져 도착보다 뒤다.
- 도착 시각이 있으면(이번 말의 확정 값, 없으면 원장 값) none 귀가 시각은 지금이 아니라 도착 이후 처음 오는 시각으로
  정한다(12시 포함, 묻지 않는다). 도착 이후인 쪽이 없으면 순서 위반(reason "order").
- 도착 시각의 묻는 보기는 귀가 이전에 오는 것만 낸다. 하나만 남으면 그 값으로 정하고, 하나도 없으면 묻지 않고 순서 위반.
- 오전·오후를 말한(확정된) 값은 거르지 않는다. 순서는 core와 파이프라인의 순서 검사(time_order_violation)가 본다.
- 같은 말의 도착 시각이 애매해 묻는 중이면, 오전·오후 없는 1~12시 귀가 시각은 도착에 따라 달라지므로 정하지 않는다
  (reason "after_asked_arrive": 둘 다 오전·오후를 붙여 다시 말해 달라고 한다).
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from schemas import TIME_CONDITION_KEYS

HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")   # 원장 값(두 자리 24시간). \d는 전각 숫자도 받아 쓰지 않는다
_SPOKEN = re.compile(r"([0-9]{1,2}):([0-5][0-9])")      # 슬롯 값(시는 한 자리도)
CLOSE_MIN = 30         # 지금 이후 이 분 이내면 묻는다
NIGHT_END_HOUR = 6     # 00:00~05:59는 한밤·새벽
PAST_FROM = "06:00"    # 이 시각 이후인데 지금보다 이르거나 같으면 "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요."
_DAY = 24 * 60
KEY_NAMES = {"arrive_by": "도착은", "return_by": "돌아오는 시각은"}
ORDER = "order"        # 순서(귀가 > 도착)를 지키는 값이 없다
AFTER_ASKED = "after_asked_arrive"  # 같은 말의 도착 시각을 묻는 중이라 오전·오후 없는 귀가 시각을 정할 수 없다


@dataclass(frozen=True)
class TimeChoice:
    value: str  # "HH:MM"
    label: str  # "오후 3시"


@dataclass(frozen=True)
class Resolved:
    """value가 있으면 확정. 없으면 reason이 있고, 애매하면(물을 수 있으면) choices가 있다."""

    value: Optional[str] = None
    reason: Optional[str] = None  # invalid | missing_meridiem | noon_or_midnight | night | too_close | next_day | order
    choices: Tuple[TimeChoice, ...] = ()


def is_hhmm(value: Any) -> bool:
    return isinstance(value, str) and HHMM.fullmatch(value) is not None


def _fmt(minutes: int) -> str:
    return "%02d:%02d" % divmod(minutes % _DAY, 60)


def _minutes(hhmm: Any) -> Optional[int]:
    return int(hhmm[:2]) * 60 + int(hhmm[3:]) if is_hhmm(hhmm) else None


def _ahead(t: int, now: datetime) -> int:
    """지금 이후 몇 분 뒤에 처음 오는가(지금과 같으면 하루 뒤). 날짜 없는 시각의 뜻(모듈 설명)."""
    return (t - (now.hour * 60 + now.minute)) % _DAY or _DAY


def due_at(hhmm: Any, now: datetime) -> Optional[datetime]:
    """원장 값 "HH:MM" → 지금(now) 이후 처음 오는 그 시각(날짜 포함, now와 같은 시간대. 지금과 같으면 내일).
    "HH:MM"이 아니면 None. 원장에 넣을 때 한 번 정해 TripCondition.due_at에 담는다."""
    t = _minutes(hhmm)
    if t is None:
        return None
    return now.replace(second=0, microsecond=0) + timedelta(minutes=_ahead(t, now))


Bound = Union[str, datetime, None]


def _bound(value: Bound, now: datetime) -> Optional[datetime]:
    """순서 기준: 날짜까지 정한 시각이면 그대로, "HH:MM"이면 지금 이후 처음 오는 그 시각."""
    return value if isinstance(value, datetime) else due_at(value, now)


def label(hhmm: str) -> str:
    """원장 값의 말하기 표현. 숫자는 이 값에서만 만든다(규칙 4). "15:30" → "오후 3시 30분", "00:00" → "자정"."""
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    if minute == 0 and hour in (0, 12):
        return "자정" if hour == 0 else "정오"
    if hour == 0:
        head = "밤 12시"
    elif hour == 12:
        head = "낮 12시"
    else:
        head = ("오전 %d시" % hour) if hour < 12 else ("오후 %d시" % (hour - 12))
    return head + (" %d분" % minute if minute else "")


def with_yo(text: str) -> str:
    """보기를 묻는 말끝: 받침이 있으면 "이요", 없으면 "요"("오후 3시요", "30분이요", "자정이요")."""
    last = text[-1:] or " "
    batchim = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0
    return text + ("이요" if batchim else "요")


def _choice(minutes: int) -> TimeChoice:
    value = _fmt(minutes)
    return TimeChoice(value, label(value))


def _pick(reason: str, options: Sequence[int], ok: Callable[[int], bool]) -> Resolved:
    """애매한 시각의 보기를 순서로 거른다: 둘 남으면 묻고, 하나면 그 값, 없으면 순서 위반."""
    kept = [t for t in options if ok(t)]
    if not kept:
        return Resolved(reason=ORDER)
    if len(kept) == 1:
        return Resolved(_fmt(kept[0]))
    return Resolved(reason=reason, choices=tuple(_choice(t) for t in kept))


def resolve(value: Any, meridiem: Optional[str], now: datetime,
            after: Bound = None, before: Bound = None) -> Resolved:
    """말한 시각 → 원장 값 "HH:MM"(모듈 설명의 표). now는 부르는 쪽이 준다(TurnContext.now).

    after: 이 시각 이후에 와야 한다(귀가 시각을 풀 때의 도착 시각). 있으면 none 시각은 그 이후 처음 오는 쪽으로 정한다.
    before: 이 시각 이전에 와야 한다(도착 시각을 풀 때의 귀가 시각). 묻는 보기만 거른다.
    after·before는 날짜까지 정한 시각(원장의 due_at)이나 "HH:MM"(지금 이후 처음 오는 그 시각)이다."""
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
    low, high = _bound(after, now), _bound(before, now)
    start = now.replace(second=0, microsecond=0)

    def ahead(t: int) -> int:
        return _ahead(t, now)

    def ok(t: int) -> bool:  # 순서: 도착(after) 이후, 귀가(before) 이전에 처음 온다(날짜까지 정한 시각으로 비교)
        due = start + timedelta(minutes=ahead(t))
        return (low is None or due > low) and (high is None or due < high)
    am, pm = (hour % 12) * 60 + minute, (hour % 12 + 12) * 60 + minute
    if low is not None:  # 귀가: 도착 이후 처음 오는 시각(자정을 넘겨도 받는다)
        valid = sorted((t for t in (am, pm) if ok(t)), key=ahead)
        return Resolved(_fmt(valid[0])) if valid else Resolved(reason=ORDER)
    if hour == 12:  # 정오(12:MM)인지 자정(00:MM)인지
        return _pick("noon_or_midnight", (pm, am), ok)
    current = now.hour * 60 + now.minute
    nearest, other = (am, pm) if ahead(am) < ahead(pm) else (pm, am)
    if nearest < NIGHT_END_HOUR * 60:
        reason = "night"
    elif nearest < current:
        reason = "next_day"
    elif ahead(nearest) <= CLOSE_MIN:
        reason = "too_close"
    else:
        return Resolved(_fmt(nearest))
    return _pick(reason, (nearest, other), ok)


@dataclass(frozen=True)
class TimeIssue:
    """슬롯 시각을 정할 수 없다. choices가 있으면 오전·오후를 묻고, 없으면 되묻기(reason "order"면 순서 위반)."""

    key: str
    reason: str
    choices: Tuple[TimeChoice, ...] = ()


def resolve_items(items: Any, now: datetime, current: Optional[Dict[str, Any]] = None,
                  current_due: Optional[Dict[str, Optional[datetime]]] = None
                  ) -> Tuple[Any, List[Tuple[str, str]], List[TimeIssue]]:
    """의도의 conditions 슬롯에서 시각 키 값을 원장 값으로 바꾼다(음성 경로의 유일한 시각 변환).

    current는 지금 원장의 {키: 값}, current_due는 {키: due_at}(도착·귀가 순서를 맞추는 데 쓴다. due_at이 없는 값은
    지금 이후 처음 오는 그 시각으로 본다).
    돌려주는 것: (바꾼 항목, 되읽을 [(키, "HH:MM")], 문제들). 시각 키가 아닌 항목의 meridiem은 버린다(저장하지 않는다).
    - 지우기(remove)는 값을 보지 않는다. 제한 없음(unlimited)은 값을 버린다(원장에는 값 없이 stated_unlimited만).
    - 같은 시각 키가 여러 번 오면 마지막 항목만 푼다(condition_patch도 마지막만 남긴다).
    - 애매해 물어야 하는 시각(choices 있음)은 항목에서 뺀다. 나머지 조건은 부르는 쪽이 먼저 반영할 수 있다.
    - 모양이 틀린 항목은 그대로 두어 condition_patch가 거른다."""
    if not isinstance(items, list):
        return items, [], []
    final = {k: v for k, v in (current or {}).items() if k in TIME_CONDITION_KEYS and is_hhmm(v)}
    due: Dict[str, Optional[datetime]] = {k: (current_due or {}).get(k) or due_at(v, now) for k, v in final.items()}
    out: List[Any] = []
    pending: Dict[str, Tuple[int, Any]] = {}  # 시각 키 → (out 안의 자리, meridiem)
    for item in items:
        if not isinstance(item, dict):
            out.append(item)
            continue
        meridiem = item.get("meridiem")
        item = {k: v for k, v in item.items() if k != "meridiem"}
        key = item.get("key")
        if key in TIME_CONDITION_KEYS:
            pending.pop(key, None)
            if item.get("remove") or item.get("unlimited"):
                final.pop(key, None)
                due.pop(key, None)
                if not item.get("remove"):
                    item["value"] = None
            else:
                pending[key] = (len(out), meridiem)
        out.append(item)

    def run(key: str, **bound: Optional[str]) -> Resolved:
        index, meridiem = pending[key]
        return resolve(out[index].get("value"), meridiem, now, **bound)
    results: Dict[str, Resolved] = {}
    if "arrive_by" in pending:
        results["arrive_by"] = run("arrive_by")
        if results["arrive_by"].value:
            final["arrive_by"] = results["arrive_by"].value
            due["arrive_by"] = due_at(final["arrive_by"], now)
    arrive_asked = "arrive_by" in results and bool(results["arrive_by"].choices)
    if "return_by" in pending:
        index, meridiem = pending["return_by"]
        if arrive_asked and _hour_needs_meridiem(out[index].get("value"), meridiem):
            results["return_by"] = Resolved(reason=AFTER_ASKED)  # 도착이 정해지기 전에는 귀가 쪽을 고를 수 없다
        else:
            results["return_by"] = run("return_by", after=due.get("arrive_by"))
            if results["return_by"].value:
                final["return_by"] = results["return_by"].value
                due["return_by"] = due_at(final["return_by"], now)
    if arrive_asked and final.get("return_by"):
        results["arrive_by"] = run("arrive_by", before=due["return_by"])  # 도착 보기는 귀가 이전만

    said: List[Tuple[str, str]] = []
    issues: List[TimeIssue] = []
    asked = set()
    for key, (index, _meridiem) in sorted(pending.items(), key=lambda p: p[1][0]):
        result = results[key]
        if result.value is not None:
            out[index]["value"] = result.value
            said.append((key, result.value))
        else:
            issues.append(TimeIssue(key, result.reason or "invalid", result.choices))
            if result.choices:
                asked.add(index)
    return [item for i, item in enumerate(out) if i not in asked], said, issues


def _hour_needs_meridiem(value: Any, meridiem: Any) -> bool:
    """오전·오후 없이 말한 1~12시인가(정할 때 기준 시각이 필요한 값)."""
    match = _SPOKEN.fullmatch(value) if isinstance(value, str) else None
    return meridiem == "none" and match is not None and 1 <= int(match.group(1)) <= 12


def readback(said: Sequence[Tuple[str, str]]) -> str:
    """되읽기 문장의 앞부분: "도착은 오후 3시까지", 둘이면 쉼표로 잇는다. 값은 resolve가 만든 원장 값."""
    return ", ".join("%s %s까지" % (KEY_NAMES.get(key, key), label(value)) for key, value in said)


def already_passed(hhmm: str, now: datetime) -> bool:
    """오늘 시계로 이미 지났거나 지금인 시각인가(06:00 이후만 본다. 그 전은 새벽이라 다음 날일 수 있다)."""
    return is_hhmm(hhmm) and PAST_FROM <= hhmm <= now.strftime("%H:%M")


def meridiem_of(hhmm: str) -> str:
    """원장 값 보기를 고른 답의 meridiem(보기 값은 이미 24시간이라 그대로 정해진다)."""
    return "pm" if int(hhmm[:2]) >= 12 else "am"


def ledger_order_violation(conditions: Sequence[Any], now: datetime) -> bool:
    """원장(TripCondition 목록)의 귀가 시각이 도착 시각 이후에 오지 않는가(1.5.1). 둘 다 "HH:MM"일 때만 본다.
    날짜까지 정한 due_at으로 비교한다(없는 옛 값만 지금 이후 처음 오는 그 시각). 도착 15:00·귀가 18:00(정한 때 14:00)은
    지금이 15:30이어도 위반이 아니다."""
    by_key = {c.key: c for c in conditions}
    arrive, ret = by_key.get("arrive_by"), by_key.get("return_by")
    if arrive is None or ret is None or not is_hhmm(arrive.value) or not is_hhmm(ret.value):
        return False
    arrive_due = getattr(arrive, "due_at", None) or due_at(arrive.value, now)
    return_due = getattr(ret, "due_at", None) or due_at(ret.value, now)
    return return_due <= arrive_due


def time_order_violation(values: Dict[str, Any], now: datetime) -> bool:
    """날짜 없는 두 값의 순서(지금 이후 처음 오는 시각으로 비교. 둘 다 원장 값일 때만 본다). 원장은
    ledger_order_violation(due_at으로 비교)을 쓴다.
    도착 22:00·귀가 01:00(지금 16:00)은 위반이 아니고, 도착 15:00·귀가 11:00(지금 10:00)은 위반이다."""
    arrive, ret = _minutes(values.get("arrive_by")), _minutes(values.get("return_by"))
    return arrive is not None and ret is not None and _ahead(ret, now) <= _ahead(arrive, now)
