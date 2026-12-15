"""문장 속 시각 찾기. "여섯 시까지 돌아와야 해" → 말한 그대로의 시각("6:00", meridiem none)과 조건 키 return_by.

근거: docs/iaynu/contract-1.4-design.md 5절(도착 시간).
- 시각을 읽는 일은 nlu/timeparse.py, 오전·오후를 정하는 일은 core(app/times.py)가 한다. 여기서는 시계를 보지 않고
  문장에서 시각이 어디 있고 어느 조건의 시각인지만 정한다.
- 어느 키인지: ① 돌아오·귀가·집에("집에 도착" 포함) → return_by ② 그 밖의 도착이거나 목적지와 함께 → arrive_by
  ③ 걸린 질문의 condition_key ④ 그래도 모르면 되묻는다.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from nlu.normalize import normalize
from nlu.timeparse import TimeOfDay, _sino, parse_time
from schemas import TIME_CONDITION_KEYS, Intent, IntentType, PendingQuestion, UnderstandContext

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
    value: Optional[str]    # 말한 그대로의 "H:MM"(nlu/timeparse.py). 읽을 수 없으면 None(되묻는다)
    meridiem: Optional[str] = None  # am | pm | none(오전·오후를 말하지 않음)

    def matches(self, hhmm: str) -> bool:
        """원장 값("18:00")이 이 시각을 말한 것일 수 있는가. 오전·오후를 말하지 않았으면 둘 다 맞는다."""
        if self.value is None:
            return False
        hour, minute = self.value.split(":")
        if self.meridiem == "none":
            return (int(hhmm[:2]) - int(hour)) % 12 == 0 and hhmm[3:] == minute
        said = int(hour) if int(hour) > 12 else int(hour) % 12 + (12 if self.meridiem == "pm" else 0)
        return hhmm == "%02d:%s" % (said, minute)


def sino_number(word: str) -> Optional[int]:
    """"삼십오" → 35, "십" → 10, "5" → 5. 모양이 틀리면 None."""
    word = re.sub(r"\s", "", word)
    return int(word) if word.isdigit() else _sino(word)


def _read(m: "re.Match[str]") -> Optional[TimeOfDay]:
    """찾은 시각을 nlu/timeparse.py로 읽는다(때를 나타내는 말과 맞는 시인지도 그 표가 정한다)."""
    if m.group("named"):
        return parse_time(m.group("named"))
    if m.group("before"):
        return None  # "여섯 시 십 분 전까지"는 5시 50분일 수도, 6시 10분 전일 수도 있다
    hour = m.group("clock_h") or m.group("num") or m.group("word")
    minute = m.group("clock_m") or m.group("min")
    rest = "반" if m.group("half_hour") else minute + "분" if minute else ""
    return parse_time((m.group("half") or "") + hour + "시" + rest)


def spoken_times(text: str) -> List[SpokenTime]:
    """발화에 나온 시각을 말한 순서로("여섯 시 말고"처럼 버린 시각은 뺀다)."""
    other_day = bool(_OTHER_DAY.search(text))
    loose_half = bool(_HALF_WORD.search(_TIME.sub(" ", text)))
    out = []
    for m in _TIME.finditer(text):
        if _NOT_WANTED.match(text, m.end()):
            continue
        found = None if other_day or _NOT_DEADLINE.match(text, m.end()) else _read(m)
        if found is not None and found.meridiem == "none" and loose_half:
            found = None  # "밤에는 아홉 시까지", "저녁 먹고 아홉 시": 떨어져 있는 말이 이 시각에 걸리는지 알 수 없다
        out.append(SpokenTime(m.group(0).strip(), *((found.value, found.meridiem) if found else (None,))))
    return out


def corrected_keys(text: str, ctx: UnderstandContext) -> Tuple[str, ...]:
    """"여섯 시 말고 여섯 시 반까지": 버린 시각이 지금 걸린 시각 조건 하나와만 같으면 그 조건을 고치는 말이다."""
    dropped = [_read(m) for m in _TIME.finditer(text) if _NOT_WANTED.match(text, m.end())]
    keys = tuple(c.key for c in ctx.conditions if c.key in TIME_CONDITION_KEYS and isinstance(c.value, str)
                 and any(d is not None and SpokenTime("", d.value, d.meridiem).matches(c.value) for d in dropped))
    return keys if len(keys) == 1 else ()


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


def _clause_bounds(text: str) -> Tuple[List[int], List[int]]:
    """절의 시작과 끝 자리."""
    cuts = [m.span() for m in _CLAUSE.finditer(text)]
    return [0] + [end for _, end in cuts], [start for start, _ in cuts] + [len(text)]


def _key_said(clause: str, mark: Optional[str]) -> Optional[str]:
    """절이 말하는 조건 키. mark는 목적지 자리를 바꿔 둔 글자다. 귀가를 먼저 본다."""
    if says_return(clause):
        return "return_by"
    return "arrive_by" if says_arrival(clause) or (mark is not None and mark in clause) else None


def _clause_at(at: int, text: str, bounds: Tuple[List[int], List[int]]) -> str:
    i = bisect_right(bounds[0], at) - 1
    return text[bounds[0][i]:bounds[1][i]]


def keys_near(times: List[SpokenTime], text: str, place: Optional[str]) -> Dict[str, Optional[str]]:
    """시각을 둘 이상 말했을 때, 말한 글자마다 그 시각이 든 절의 조건 키. 시각이 하나면 비어 있다.
    한 절에 귀가와 도착이 함께 있거나 아무것도 없으면 None(모름). 글은 한 번만 나눈다(긴 발화에서 느려지지 않게)."""
    if len(times) < 2:
        return {}
    mark = "○" if place else None
    text = text.replace(place, "○") if place else text
    bounds = _clause_bounds(text)
    said = {}  # type: Dict[str, Optional[str]]
    out = {}  # type: Dict[str, Optional[str]]
    for word in {t.text for t in times}:
        clause = _clause_at(max(text.find(word), 0), text, bounds)
        if clause not in said:
            key = _key_said(clause, mark)
            both = key == "return_by" and _key_said(_RETURN_CUE.sub(" ", clause), None)
            said[clause] = None if both else key
        out[word] = said[clause]
    return out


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
        near = _key_said(_clause_at(max(text.find(times[0].text), 0), text, _clause_bounds(text)), mark)
        if near is not None:
            return (near,)
    key = time_key(text, pending, place is not None)
    return (key,) if key else ()


def clarify() -> Intent:
    # 도착·귀가를 콕 집어 묻는 문장은 아직 템플릿에 없다. 오전·오후가 애매한 시각은 core가 따로 묻는다.
    return Intent(type=IntentType.UNKNOWN, confidence=1.0, source="rule", needs_clarification=True,
                  clarify_question_id="clarify.unknown")


def understand_time(text: str, ctx: UnderstandContext, times: List[SpokenTime]) -> Optional[Intent]:
    """시각 하나만 말한 문장이면 set_condition(또는 되묻기), 시각이 없거나 다른 말이 더 있으면 None."""
    if not times:
        return None
    if any(t.value is None for t in times):
        return clarify()  # 시각을 읽을 수 없다. LLM이 추측하게 두지 않는다
    rest = normalize(text.replace(times[0].text, " ", 1))
    if len(times) > 1 or "?" in text or not _FILLER.fullmatch(rest):
        return None
    key = time_key(text, ctx.pending_question)
    if key is None:
        return clarify()
    return Intent(type=IntentType.SET_CONDITION, confidence=1.0, source="rule", slots={"conditions": [
        {"key": key, "value": times[0].value, "meridiem": times[0].meridiem}]})


def cues(text: str, with_destination: bool) -> Tuple[str, ...]:
    """시각이 둘 이상일 때 이 발화에서 쓸 수 있는 시각 키."""
    out = []
    if says_return(text):
        out.append("return_by")
    if with_destination or says_arrival(text):
        out.append("arrive_by")
    return tuple(out)
