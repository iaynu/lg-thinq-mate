"""시각 표현 규칙. "저녁 6시 반", "여섯 시까지 돌아와야 해" → 24시간 "HH:MM"과 조건 키.

근거: docs/iaynu/contract-1.4-design.md 5절(도착 시간).
- 값은 발화에 있는 시각만 바꿔 적는다. 새 시각을 만들지 않는다.
- 어느 키인지: ① 돌아오·귀가·집에("집에 도착" 포함) → return_by ② 그 밖의 도착이거나 목적지와 함께 → arrive_by
  ③ 걸린 질문의 condition_key ④ 그래도 모르면 되묻는다.
- 오전·오후를 말하지 않은 시각은 clock.trip_now() 기준 지금 이후 가장 가까운 시각이다. 다만 값에 날짜가 없어
  오늘 안에 남은 시각이 없으면(내일로 넘어가면) 정하지 않고 되묻는다.
  설계서는 이 일을 core에 두었지만 core는 "HH:MM"만 받아 모호했는지 알 수 없어, UnderstandContext에
  지금 시각이 생길 때까지 여기서 한다. 시계를 읽는 곳은 now_kst() 하나뿐이다.
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from nlu.normalize import normalize
from schemas import TIME_CONDITION_KEYS, Intent, IntentType, PendingQuestion, UnderstandContext

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9,
          "열": 10, "열한": 11, "열두": 12}
_DIGITS = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}

# 시각 뒤에 올 수 있는 말. "두 시간", "네 시작해"의 "시"를 시각으로 읽지 않게 한다.
_AFTER = (r"(?=$|[\s.,!?~]|까지|전|쯤|정도|경|에|엔|반|정각|안|이전|이후|부터|로|으로|은|는|이|야|요|면|나|랑|하고|말고|\d)")
_HALVES = "오전|오후|새벽|아침|낮|점심|저녁|밤"
_TIME = re.compile(
    r"(?:(?P<half>" + _HALVES + r")에?\s*|(?<![가-힣\d:.]))"
    r"(?:(?P<clock_h>\d{1,2}):(?P<clock_m>\d{2})(?!\d)"
    r"|(?:(?P<num>\d{1,2})|(?P<word>열\s?한|열\s?두|다섯|여섯|일곱|여덟|아홉|열|한|두|세|네))\s*시" + _AFTER +
    r"(?:\s*(?:(?P<half_hour>반)(?=$|[\s.,!?~]|까지|전|쯤|정도|경|에|엔|안|이|으로|은)"
    r"|(?P<min>\d{1,2}|(?:[일이삼사오육칠팔구십]\s*){1,4})\s*분(?P<before>\s*전)?|정각))?"
    r"|(?P<named>정오|자정)(?=$|[\s.,!?~]|까지|전|쯤|에|엔|으로))"
)
_NOT_WANTED = re.compile(r"\s*(?:말고|아니고|아니라)")         # 정정에서 버린 시각
_NOT_DEADLINE = re.compile(r"\s*(?:이후|부터|넘|지나|지났|후)")  # "까지"가 아닌 시각은 두 조건에 담을 수 없다
_HALF_WORD = re.compile(_HALVES)
_OTHER_DAY = re.compile(r"내일|모레|글피|다음\s?날|다음\s?주|요일|주말")  # "HH:MM"에는 날짜를 담을 수 없다

# 돌아가는 집만 본다. "맛집에", "빵집으로"는 가려는 곳이고 "집에 있기 싫어"는 돌아가는 말이 아니다.
_HOME = r"(?:(?<![가-힣])|(?<=우리)|(?<=저희)|(?<=까지)|(?<=전에))집"
_RETURN_CUE = re.compile(r"돌아\s?(?:오|와|올|온|가|갈)|귀가|복귀|" + _HOME + r"(?:에(?!서|만|\s?있)|엔|까지|으로|\s?도착)")
_ARRIVE_CUE = re.compile(r"도착")
# "집에 도착", "집에 여섯 시까지 무사히 도착", "집에 여유 있게 도착"의 도착은 귀가다. 시각을 뺀 글자에서 찾는다.
# 사이에 올 수 있는 낱말은 공백으로만 나눈다(붙은 글자를 여러 방법으로 나누면 긴 발화에서 아주 느려진다).
_HOW = (r"(?:[가-힣]*(?:게|히|쯤|까지|전에)|늦어도|돌아와서?|돌아가서?|다|딱|일찍|빨리|제때|좀|조금|더|"
        r"여유(?:\s?시간)?(?:은|는|이|가|을|를|도)?|없이|두고|갖고|가지고|남기고|잡고|정도|[\d일이삼사오육칠팔구십]+분?|분)")
_HOME_ARRIVAL = re.compile(r"(?:" + _HOME + r"(?:에는?|까지|으로|엔)?|귀가|복귀)\s*(?:" + _HOW + r"\s+)*" + _HOW + "?도착")
_CLAUSE = re.compile(r"(?<!말)(?:고|다가|서|지만|는데|은데|인데)\s+|[,.]\s*")  # 절이 나뉘는 자리

# 시각만 말한 문장에 남아도 되는 말(공백·문장부호 제거 뒤). 이 밖의 말("필요 없어", "말고", "출발", "수 있어" 등)이
# 하나라도 남으면 규칙으로 처리하지 않는다.
_FILLER = re.compile(
    r"(?:로바꿔줘|로바꿔|로해줘|로|시간은|시간을|시간|전까지|까지는|까지만|까지|이전에|전에는|전에|안으로|안에|쯤|정도|경|에는|에|"
    r"늦어도|적어도|오늘은|오늘|나는|난|나|우리는|우리|저는|저|응|음|그럼|근데|그리고|"
    r"집에|집으로|집까지|집엔|집(?=도착)|목적지에|목적지|거기에|거기|귀가|복귀|도착|"
    r"돌아오|돌아와|돌아올|돌아가|돌아갈|들어가|들어와|들어갈|가|와|갈|오|올|"
    r"하고싶어|고싶어|해야|야|하면|되면|면|해줘|해|돼|되|할거야|할게|할래|거야|건데|게|래|하자|자|"
    r"합니다|됩니다|한다|된다|도록|으면좋겠어|좋겠어|요)*"
)


@dataclass(frozen=True)
class SpokenTime:
    text: str               # 발화에 나온 그대로
    value: Optional[str]    # "HH:MM". 정할 수 없으면 None(되묻는다)


def now_kst(trip_id: Optional[str] = None) -> Optional[datetime]:
    """이 여행의 지금 시각(KST). 시연 시각이 있으면 엔진과 같은 시연 시각이다. 읽지 못하면 None이고, 그때 모호한 시각은 되묻는다."""
    from app import clock  # M5 시계의 창구(통합 규칙 5). 부를 때 가져와 M2가 app에 묶이지 않게 한다

    try:
        now = clock.trip_now(trip_id)
    except Exception as error:  # 진짜 M5가 아직 없는 설정(STUB_MODE=0) 등
        log.warning("지금 시각을 읽지 못해 모호한 시각은 되묻습니다: %s", type(error).__name__)
        return None
    return now.astimezone(KST) if now.tzinfo else now


def sino_number(word: str) -> Optional[int]:
    """"삼십오" → 35, "십" → 10, "5" → 5. 1~99만 읽고, 모양이 틀리면 None."""
    word = re.sub(r"\s", "", word)
    if word.isdigit():
        return int(word)
    m = re.match(r"^(?:([이삼사오육칠팔구])?(십))?([일이삼사오육칠팔구])?$", word)
    if not m or not word:
        return None
    tens = (_DIGITS[m.group(1)] if m.group(1) else 1) * 10 if m.group(2) else 0
    return tens + (_DIGITS[m.group(3)] if m.group(3) else 0)


def _with_half(hour: int, half: str) -> Optional[int]:
    """오전·저녁 같은 말이 붙은 1~12시 → 24시간. 뜻이 갈리거나 맞지 않으면 None(되묻는다)."""
    pm = hour if hour == 12 else hour + 12
    if half == "오전":
        return hour if hour <= 11 else None      # "오전 12시"는 자정과 정오로 갈려 쓰인다
    if half == "오후":
        return pm
    if half == "새벽":
        return 0 if hour == 12 else hour if hour <= 6 else None
    if half == "아침":
        return hour if 5 <= hour <= 11 else None
    if half == "점심":
        return hour if hour in (11, 12) else pm if hour <= 3 else None
    if half == "낮":
        return hour if hour >= 10 else pm if hour <= 5 else None
    if half == "저녁":
        return pm if 4 <= hour <= 11 else None
    return 0 if hour == 12 else pm if hour >= 6 else hour if hour <= 4 else None  # 밤


def _nearest_today(hour: int, minute: int, now: Optional[datetime]) -> Optional[int]:
    """오전·오후를 말하지 않은 1~12시: 지금 이후 가장 가까운 쪽. 오늘 안에 없으면 None."""
    if now is None:
        return None
    for h in (hour % 12, hour % 12 + 12):
        if (h, minute) > (now.hour, now.minute):
            return h
    return None


def _value(m: "re.Match[str]", loose_half: bool, trip_id: Optional[str]) -> Optional[str]:
    if m.group("named"):
        return "12:00" if m.group("named") == "정오" else "00:00"
    if m.group("before"):
        return None  # "여섯 시 십 분 전까지"는 5시 50분일 수도, 6시 10분 전일 수도 있다
    raw = m.group("clock_h") or m.group("num")
    hour = int(raw) if raw else _HOURS[m.group("word").replace(" ", "")]
    spoken = m.group("clock_m") or m.group("min")
    minute = 30 if m.group("half_hour") else sino_number(spoken) if spoken else 0
    if minute is None or minute > 59 or hour > 23:
        return None
    half = m.group("half")
    if hour == 0 or hour > 12 or (raw and raw.startswith("0")):  # 24시간으로 말했다
        morning = half in ("오전", "새벽", "아침")
        if half and morning != (hour < 12):
            return None
        resolved = hour  # type: Optional[int]
    elif half:
        resolved = _with_half(hour, half)
    elif loose_half:
        resolved = None  # "밤에는 아홉 시까지", "저녁 먹고 아홉 시": 떨어져 있는 말이 이 시각에 걸리는지 알 수 없다
    else:
        resolved = _nearest_today(hour, minute, now_kst(trip_id))
    return None if resolved is None else "%02d:%02d" % (resolved, minute)


def spoken_times(text: str, trip_id: Optional[str] = None) -> List[SpokenTime]:
    """발화에 나온 시각을 말한 순서로("여섯 시 말고"처럼 버린 시각은 뺀다).
    시계는 오전·오후를 말하지 않은 시각이 있을 때만 읽는다."""
    other_day = bool(_OTHER_DAY.search(text))
    loose_half = bool(_HALF_WORD.search(_TIME.sub(" ", text)))
    out = []
    for m in _TIME.finditer(text):
        if _NOT_WANTED.match(text, m.end()):
            continue
        unusable = other_day or _NOT_DEADLINE.match(text, m.end())
        out.append(SpokenTime(m.group(0).strip(), None if unusable else _value(m, loose_half, trip_id)))
    return out


def says_return(text: str) -> bool:
    """집으로 돌아가는 것을 말했는가."""
    return bool(_RETURN_CUE.search(text))


def says_arrival(text: str) -> bool:
    """가려는 곳에 도착하는 것을 말했는가. "집에 도착"은 귀가라 세지 않는다."""
    return bool(_ARRIVE_CUE.search(_HOME_ARRIVAL.sub(" ", _TIME.sub(" ", text))))


def time_key(text: str, pending: Optional[PendingQuestion], with_destination: bool = False) -> Optional[str]:
    """이 발화의 시각이 어느 조건인지(설계서 5절 순서). 모르면 None."""
    if says_return(text):
        return "return_by"
    if with_destination or says_arrival(text):
        return "arrive_by"
    key = pending.condition_key if pending is not None and pending.kind == "condition_value" else None
    return key if key in TIME_CONDITION_KEYS else None


def keys_of_times(times: List[SpokenTime], text: str, pending: Optional[PendingQuestion],
                  place: Optional[str]) -> Tuple[str, ...]:
    """이 발화의 시각이 들어갈 수 있는 조건 키. place는 함께 말한 목적지("할머니 집"처럼 "집"이 들어도 귀가가 아니다).

    시각이 하나이고 귀가와 도착을 함께 말했으면 시각이 든 절을 먼저 본다
    ("강릉에 네 시까지 도착해서 놀다가 집에 가자"의 네 시는 도착)."""
    mark = "○"
    text = text.replace(place, mark) if place else text
    if len(times) > 1:
        return cues(text, place is not None)
    if times and says_return(text) and (place or says_arrival(text)):
        at, start, end = text.find(times[0].text), 0, len(text)
        for m in _CLAUSE.finditer(text):
            if m.end() <= at:
                start = m.end()
            elif m.start() >= at + len(times[0].text):
                end = m.start()
                break
        clause = text[start:end]
        if says_return(clause):
            return ("return_by",)
        if says_arrival(clause) or mark in clause:
            return ("arrive_by",)
    key = time_key(text, pending, place is not None)
    return (key,) if key else ()


def clarify() -> Intent:
    # 오전·오후나 도착·귀가를 콕 집어 묻는 문장은 아직 템플릿에 없다(templates.py는 이 작업의 범위 밖).
    return Intent(type=IntentType.UNKNOWN, confidence=1.0, source="rule", needs_clarification=True,
                  clarify_question_id="clarify.unknown")


def understand_time(text: str, ctx: UnderstandContext, times: List[SpokenTime]) -> Optional[Intent]:
    """시각 하나만 말한 문장이면 set_condition(또는 되묻기), 시각이 없거나 다른 말이 더 있으면 None."""
    if not times:
        return None
    if any(t.value is None for t in times):
        return clarify()  # 시각을 정할 수 없다. LLM이 추측하게 두지 않는다
    rest = normalize(text.replace(times[0].text, " ", 1))
    if len(times) > 1 or "?" in text or not _FILLER.fullmatch(rest):
        return None
    key = time_key(text, ctx.pending_question)
    if key is None:
        return clarify()
    return Intent(type=IntentType.SET_CONDITION, slots={"conditions": [{"key": key, "value": times[0].value}]},
                  confidence=1.0, source="rule")


def cues(text: str, with_destination: bool) -> Tuple[str, ...]:
    """시각이 둘 이상일 때 이 발화에서 쓸 수 있는 시각 키."""
    out = []
    if says_return(text):
        out.append("return_by")
    if with_destination or says_arrival(text):
        out.append("arrive_by")
    return tuple(out)
