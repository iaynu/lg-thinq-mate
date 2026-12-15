"""LLM이 낸 장소 종류·추천 범위·여유·번호를 발화와 맞춰 본다. nlu/checks.py와 llm.py의 검증에서만 쓴다.

조사는 앞 글자의 받침과 맞을 때만 뗀다("카페로" → "카페", "산책로"는 그대로). 값은 늘 발화에 있는 글자의 일부다.
"""

import re
from typing import List, Optional, Set, Tuple

from nlu.normalize import normalize
from nlu.timeparse import _DAYPART_HOURS
from nlu.times import says_arrival, says_return, spoken_times
from schemas import TIME_CONDITION_KEYS, UnderstandContext

# --- 조사 ---------------------------------------------------------------------------

# 조사처럼 끝나지만 그 자체가 장소 말인 것
_NOUN_ENDING = re.compile(r"(?:사우나|한과|다과|놀이|어린이|번화가|무인도|콘도|도로|미로|레스토랑|화랑|기와|마리나|아레나|떡볶이)$")
_AFTER_BATCHIM = ("으로", "이랑", "이나", "은", "을", "과", "이")
_AFTER_VOWEL = ("로", "랑", "나", "는", "를", "와", "가")
_AFTER_ANY = ("에서", "까지", "하고", "에", "만", "도")
_JOINING = ("이랑", "랑", "하고", "이나", "나", "와", "과", "도")  # 여럿을 이어 말할 때 쓰는 조사
_JOIN_WORD = ("그리고", "또는", "아니면", "혹은", "및")
_NAME_PARTICLES = ("으로", "까지", "에서", "에")  # 장소 이름에서는 이름의 일부일 수 없는 것만 뗀다("을지로"의 "로"는 둔다)


def _batchim(char: str) -> Optional[int]:
    return (ord(char) - 0xAC00) % 28 if "가" <= char <= "힣" else None


def _particle(word: str, allowed=_AFTER_BATCHIM + _AFTER_VOWEL + _AFTER_ANY) -> str:
    """낱말 끝의 조사. 없으면 ""."""
    if _NOUN_ENDING.search(word):
        return ""
    for particle in sorted(allowed, key=len, reverse=True):
        stem = word[:-len(particle)]
        if not stem or not word.endswith(particle):
            continue
        final = _batchim(stem[-1])
        if (particle in _AFTER_ANY or (particle in _AFTER_BATCHIM and final)
                or (particle in _AFTER_VOWEL and (final == 0 or (particle == "로" and final == 8)))):  # 8: 받침 ㄹ
            return particle
    return ""


def _strip(value: str, allowed=_AFTER_BATCHIM + _AFTER_VOWEL + _AFTER_ANY) -> str:
    """끝의 조사를 뗀다. 한 글자 조사는 남는 말이 두 글자 이상일 때만 뗀다("절로"인지 "도로"인지 모른다)."""
    while True:
        last = value.split(" ")[-1]
        particle = _particle(last, allowed)
        if not particle or len(last) - len(particle) + len(particle) // 2 < 2:
            return value
        value = value[:-len(particle)]


# --- 장소 종류 ------------------------------------------------------------------------

# 실내·실외는 담을 조건 키가 없다. place_type에 넣으면 엔진이 모든 장소를 위반으로 본다.
_IN_OR_OUT = re.compile(r"실내|실외|야외|옥외")
# 어느 쪽이든 좋다는 말. 둘을 나란히 말했거나("실내든 야외든 상관없어") 한쪽도 괜찮다는 말("야외여도 상관없어")만 본다.
# "야외는 상관없고", "야외만 아니면 상관없어"는 한쪽을 원하는 말이라 맞지 않는다.
_SIDE, _OR = r"(?:실내|실외|야외|옥외)", r"(?:(?:이|이여|여|라)?(?:든지|든|나|도|건)|인지|이랑|랑|와|하고)"
_EITHER_WAY = re.compile(
    r"(?:" + _SIDE + _OR + r"?\s?[,/·]?\s?" + _SIDE + _OR + r"?|실내[/·]?외|" + _SIDE + r"(?:이여|여|라)?(?:도|든))"
    r"\s?(?:(?:여부|구분)(?:는|은|도)?\s?)?(?:(?:다|둘\s?다|전혀|별로|크게)\s?)?(?:상관|관계)\s?없(?!지\s?않|는\s?(?:건|게|것)\s?아니)")
_GENERIC = r"(?:곳|데|장소)(?:으로|로|을|를|은|는|이|가|에|에서|도)?"
# 어떤 곳인지 꾸미기만 하는 말. 장소 종류가 아니다("조용한", "가까운 곳", "앉을 데").
_NOT_A_KIND = re.compile(r"(?:" + _GENERIC + r"|한|쁜|까운|거운|러운|로운|있는|없는|좋은|싼|바깥|^밖)$")
_EXCLUDED = r"(?:은|는|이|가|을|를|도)?(?:말고|빼|제외|아니(?!면)|아닌|싫|별로)"


def says_in_or_out(text: str, place: Optional[str]) -> bool:
    """실내·실외를 조건으로 말했는가. 장소 이름에 든 것("실내 빙상장으로 가자")은 뺀다."""
    text = _EITHER_WAY.sub(" ", text)
    return bool(_IN_OR_OUT.search(text.replace(place, " ") if place and not _IN_OR_OUT.fullmatch(place) else text))


def is_generic_place(value: str) -> bool:
    """이름도 종류도 아닌 말("들를 곳", "볼 데", "집"). split_place를 거친 값을 받는다."""
    return bool(re.search(r"(?:%s|^바깥|^밖|^집)$" % _GENERIC, value) or _IN_OR_OUT.fullmatch(value))


def place_kinds(value: str) -> List[str]:
    """"수목원이나 미술관으로" → ["수목원", "미술관"]. 장소 종류가 아닌 말(실내·야외 포함)이 섞이면 빈 목록."""
    kinds = []  # type: List[str]
    for piece in re.split(r"[,./·]", value):
        kind, words = [], piece.split()  # type: List[str], List[str]
        for i, word in enumerate(words):
            joined = _particle(word, _JOINING) if i < len(words) - 1 else ""  # 뒤에 말이 더 있어야 잇는 조사다
            if word not in _JOIN_WORD:
                kind.append(word[:-len(joined)] if joined else word)
            if joined or word in _JOIN_WORD:
                kinds.append(" ".join(kind))
                kind = []
        kinds.append(" ".join(kind))
    kinds = [_strip(k) for k in kinds if k]
    return [] if any(_NOT_A_KIND.search(k) or _IN_OR_OUT.search(k) for k in kinds) else list(dict.fromkeys(kinds))


def is_excluded(kind: str, text: str) -> bool:
    """발화에서 빼 달라고만 말한 종류인가("전시 말고 공원"의 "전시")."""
    kind, norm = re.escape(normalize(kind)), normalize(text)
    return len(re.findall(kind + _EXCLUDED, norm)) >= len(re.findall(kind, norm))


# --- 추천 범위 ------------------------------------------------------------------------

_AREAS = {
    "on_route": r"가는\s?(?:길|도중|김|중에|중간)|이동\s?(?:중에|하면서)|가면서|가다가|지나는\s?길|도중에|중간에|들러|들렀|들렸|들를|들르|경유|거쳐",
    "near_destination": r"근처|주변|부근|인근|근방|일대|가까이|가까운",
}
_AREA_TAIL = re.compile(r"\s*(?:%s)(?:\s?(?:에|에서|으로|로|쪽|쪽으로))?$" % "|".join(_AREAS.values()))
_AREA_ONLY = re.compile(r"(?:%s)(?:에|에서|으로|로|쪽|쪽으로)?(?:들를|있는|갈)?(?:만한)?(?:곳|데|장소)?"
                        % "|".join(_AREAS.values()).replace(r"\s?", ""))


def area_is_spoken(area: str, text: str) -> bool:
    wanted = _AREAS if area == "both" else (area,)
    return all(re.search(_AREAS[a], text) for a in wanted)


def area_after(place: str, text: str) -> Optional[str]:
    """장소 이름 바로 뒤에 말한 범위("강릉 가는 길로", "강릉 근처에")."""
    for area, cue in _AREAS.items():
        if re.search(re.escape(place) + r"\s?(?:으로|로|에)?\s?(?:%s)" % cue, text):
            return area
    return None


def is_only_area(value: str) -> bool:
    """범위만 말한 표현("가는 길에", "그 근처")."""
    return bool(_AREA_ONLY.fullmatch(re.sub(r"^(?:그|거기)", "", normalize(value))))


def split_place(value: str) -> Tuple[str, Optional[str]]:
    """"강릉 근처" → ("강릉", "near_destination"), "강릉으로" → ("강릉", None)."""
    tail = _AREA_TAIL.search(value)
    if tail is None or not value[:tail.start()].strip():
        return _strip(value.strip(), _NAME_PARTICLES), None
    area = next(a for a, cue in _AREAS.items() if re.search(cue, tail.group(0)))
    return _strip(value[:tail.start()].strip(), _NAME_PARTICLES), area


# --- 여유 ----------------------------------------------------------------------------

# 여유를 아예 두지 않겠다는 말. "여유가 없어서 걱정이야" 같은 형편 설명은 맞지 않는다.
_NO_MARGIN = re.compile(r"여유(?:\s?시간)?(?:은|는|이|가|을|를|도)?\s?(?:(?:아예|전혀|하나도|굳이|따로)\s?)?"
                        r"(?:없어도|없이(?!는)|없애(?!지)|없는\s?(?:걸로|거로|게)|필요\s?(?:는\s?)?없|안\s?(?:둬|두|남겨|줘|잡아)|"
                        r"(?:두|남기|잡)지\s?(?:마|말|않)|빼(?!지))")


def says_no_margin(text: str) -> bool:
    return bool(_NO_MARGIN.search(text))


# --- 여행 시작 -------------------------------------------------------------------------

# 여행을 시작하자는 말에 있을 수 없는 말. 다른 말을 꾸미거나 딸린 절에 든 것은 refuses_to_start가 먼저 뺀다.
_NOT_START = re.compile(r"꺼|(?<!시)끄|끝|끊|종료|그만|마치|마칠|중단|중지|멈추|멈춰|취소|해제|나가|나갈|나와|됐|싫|"
                        r"않|(?<![가-힣])못|말고|말자|말까|지\s*마|나중|다음에|"
                        r"일상(?:\s?모드|으로)|케어|(?<![가-힣])안(?:\s|가|갈|떠)|"
                        r"[이가은는]\s?아니(?:야|다|네|지|거든|에요|라서)|없던\s?(?:걸|일)|가긴\s?(?:어딜|뭘|무슨)")
# 놀러 나가는 말. "-러"(놀러, 바람 쐬러), 나들이·밖으로·어디가 앞에 있다. "여행 모드 나갈래", "이제 나가자"는 맞지 않는다.
_GOING_OUT = (r"(?:[가-힣]+러|(?:나들이|소풍|드라이브|외출|산책|피크닉|캠핑)(?:를|을|나|이나|도)?|(?:밖|바깥|교외|야외)(?:에|으로|로)|"
              r"어디(?:든지|든|라도|론가|로|에)?%s)"
              r"\s*(?:(?:좀|한번|한\s번|같이|함께|잠깐|잠시|슬슬|오늘|지금|어디|어디든|어디라도)\s*)*나(?:가|갈|와)")
_READY = re.compile(r"(?:준비|시간|때)(?:가|는|도)?\s?(?:다\s?)?됐")
_ROUND_TRIP = re.compile(r"(?:갔다|다녀|들렀다|놀다)(?!\s?(?:왔|온))")
# 떠나자는 말. "나가자", "돌아가자", "들어가자"의 "가자"는 아니다.
_DEPARTING = re.compile(r"(?<![나아어])(?:가자|갈래|갈까|갑시다|가요|가고\s?싶|갈\s?거|갈\s?건|가\s?(?:볼|보자|보고|봅시다))|"
                        r"떠나자|떠나고\s?싶|떠날|떠나\s?(?:볼|보자)|출발(?:하|할|해)|시작(?:하|할|해)|켜")
_SIDE_END = re.compile(r"(?:니까|으니|는데|은데|한데|건데|인데|말고|고|(?<!에)서|[.,!?~])\s+|(?<=[가-힣])[.,!?~]")
_TRIP = r"여행|나들이|소풍|드라이브|외출|모드"
# 떠나는 것 자체를 부정하는 절("여행 가기 싫은데", "오늘은 못 가니까")과 아직 하지 않은 일("회의 끝나고")은 빼지 않는다.
_ABOUT_GOING = re.compile(_TRIP + r"|(?<![가-힣])(?:안|못)\s?(?:가|갈|떠나|떠날)|(?<![가-힣])가기\s?싫|(?:끝나|끝내|마치)고")
_BOUND_NOUN = ("거", "것", "건", "게", "걸", "줄", "지", "뿐")  # "안 갈 거야", "안 가는 게"의 앞말은 꾸미는 말이 아니다


def _is_modifier(word: str) -> bool:
    """뒤의 말을 꾸미는 꼴인가("막히는", "않은", "돌아올")."""
    return bool(word) and _batchim(word[-1]) in (4, 8)


def _drop_side_remarks(text: str) -> str:
    """떠나자는 말 앞에서, 그 말을 부정하지 않는 것을 뺀다: 딸린 절("집에만 있기 싫은데 …"), 꾸미는 말("안 막히는 데로"),
    "…기 전에". 떠나자는 말이 없으면 그대로 둔다(부정이 문장의 뜻이다)."""
    going = list(_DEPARTING.finditer(text))
    if not going:
        return text
    head, tail = text[:going[-1].start()], text[going[-1].start():]
    kept, start = [], 0  # type: List[str], int
    for m in _SIDE_END.finditer(head):
        clause = head[start:m.end()]
        if _ABOUT_GOING.search(clause):
            kept.append(clause)
        start = m.end()
    head = re.sub(r"(?:집에\s?)?\S{1,12}기\s?전에", " ", "".join(kept) + head[start:])
    words = head.split()
    for i, word in enumerate(words[:-1]):
        if not _is_modifier(word) or words[i + 1].startswith(_BOUND_NOUN):
            continue
        for k in range(max(0, i - 2), i):
            if words[k] in ("안", "못") or (k == i - 1 and (word.startswith("않") or words[k] in ("집에", "집으로"))):
                words[k] = ""
        words[i] = ""
    return " ".join(w for w in words if w) + " " + tail


def refuses_to_start(text: str, place: Optional[str]) -> bool:
    """여행을 끝내거나 모드를 나가거나 가지 않겠다는 말이 있는가. 부정이 떠나는 것을 부정할 때만이다."""
    going_out = _GOING_OUT % ("|" + re.escape(place) + r"(?:에|으로|로)" if place else "")
    text = re.sub(r"끝내\s?주(?:는|게|던|네)", " ", _READY.sub(" ", text))  # "끝내주는 바다"
    if place:
        text = re.sub(r"\S{1,12}\s?말고\s*(?=%s)" % re.escape(place), "", text)  # "속초 말고 강릉으로"
    text = _drop_side_remarks(re.sub(going_out, " 떠나자 ", text))
    return bool(_NOT_START.search(text.replace(place, " ") if place else text))


def says_going_home(text: str, place: Optional[str]) -> bool:
    """이제 돌아가자는 말인가. "오늘 안에 돌아올 수 있는 데로 여행 가자"처럼 꾸미는 말에 든 귀가는 아니다."""
    return says_return(_drop_side_remarks(text.replace(place, " ") if place else text))


def is_round_trip(text: str) -> bool:
    """다녀오자는 말인가("강릉 갔다가 집에 오자"). "갔다 왔으니 집에 가자"는 아니다."""
    return bool(_ROUND_TRIP.search(text))


# --- 후보 번호와 순서 ------------------------------------------------------------------

_NUMBERS = {"첫": 1, "한": 1, "일": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "삼": 3, "네": 4, "넷": 4, "사": 4, "다섯": 5, "오": 5}
_RANK = re.compile(r"(?<!\d)(\d{1,2})\s*(?:번|순위)|(첫|한|두|세|네|다섯)\s*번\s*째|(?<![가-힣])(첫|둘|셋|넷|다섯)\s?째|"
                   r"(?<![가-힣])(일|삼|사|오)\s?(?:번(?!\s?째)|순위)")  # "이번"은 2번인지 이번인지 몰라 뺀다
_LISTED = re.compile(r"(?<!\d)(\d{1,2})(?=\s*(?:,|이랑|랑|하고|과|와)\s*\d{1,2}\s*번)")  # "1이랑 3번"
_ITEM = r"(?:거|것|걸|건|곳|데|후보|장소|집|추천)"
_TOLD = r"(?:(?:나온|말한|추천한|소개한|(?:말해|알려|추천해|보여|소개해|읽어|불러)\s?준)\s?)?"
_TOP = re.compile(r"(?:맨|제일|가장)\s?(?:위|앞)(?!\s?자리)|(?<![가-힣])첫\s?" + _ITEM)
_FIRST = re.compile(r"처음\s?(?:에\s?)?" + _TOLD + _ITEM)
_LAST = re.compile(r"마지막|(?:맨|제일|가장)\s?(?:끝|뒤|아래|밑)")
_TOP_N = re.compile(r"(?:앞|위)(?:에|의|에서)?\s?(?:있는\s?)?(두|세|네|\d)\s?(?:개|곳|군데)")
_ALL = re.compile(r"전부|모두|(둘|셋|넷)\s?다|다\s?(?:넣|갈|가자|골라|선택)")
# 처음 것이 후보인지 코스인지 갈리는 말("처음 걸로 되돌려", "처음 걸로 바꿔"). 이때 "처음"은 번호의 근거가 아니다.
_COURSE_OR_UNDO = re.compile(r"되돌|돌아|돌려|원래|이전|아까|코스|일정|계획|바꿔|바꾸|바꿀")


# 거절이나 부정. 절 안에서 이 말 앞의 번호는 빼 달라는 번호다("2번 말고 3번"의 2번).
_REFUSAL = re.compile(
    r"(?:말고|빼|제외|만\s?아니면|아니(?!면)|아닌|아냐|싫|별로|별루|됐|취소|거절|패스|탈락|그만|않|지\s?(?:마|말)|(?<![가-힣])못\s?\S|"
    r"(?<![가-힣])안\s?(?:가|갈|할|해|하|좋|들|고를|골라|넣|되|돼|땡기|당기|내켜)|(?:필요|관심|생각|재미|맘에|마음에)(?:는|은|도|가|이)?\s?없)[가-힣]*")
_LEAD_NO = re.compile(r"^\s*(?:아\s)?(?:아니야|아니요|아니|아냐|아뇨)[\s,.]+(?=\S)")  # "아니, 3번으로"의 "아니"는 번호를 거절하는 말이 아니다
# 절이 나뉘는 자리. "1번하고", "1번, 3번"처럼 번호를 잇는 곳에서는 나누지 않는다.
_BREAK = re.compile(r"[.!?~]|(?<![\d번]),|(?<!번하)(?<!거하)(?<!곳하)(?<!째하)(?<!데하)고\s|(?:지만|는데|은데|니까)\s|"
                    r"(?:할게|할래|하자|가자|갈게|갈래|좋아|줘)(?:요)?\s")
_CHOOSING = re.compile(r"(?:으로|로)(?![가-힣])|할게|할래|하자|갈래|갈게|가자|좋|넣|골라|선택|줘")


def _split_by_refusal(text: str) -> Tuple[str, str, bool]:
    """발화를 (고른 부분, 거절한 부분, 무엇을 거절하는지 앞에 없는 거절이 있는가)로 나눈다."""
    text = _LEAD_NO.sub("", text)
    chosen, refused, dangling, start = [], [], False, 0  # type: List[str], List[str], bool, int
    for m in sorted(list(_REFUSAL.finditer(text)) + list(_BREAK.finditer(text)), key=lambda m: m.start()):
        if m.start() < start:
            continue
        part = text[start:m.start()]
        if m.re is _REFUSAL:
            refused.append(part)
            dangling = dangling or not (_numbers_in(part, 0) or _LAST.search(part) or _ALL.search(part))
        else:
            chosen.append(text[start:m.end()])
        start = m.end()
    chosen.append(text[start:])
    return " | ".join(chosen), " | ".join(refused), dangling


def _numbers_in(text: str, count: int) -> Set[int]:
    found = {int(words[0]) if words[0] else _NUMBERS["".join(words)] for words in _RANK.findall(text)}
    found |= {int(n) for n in _LISTED.findall(text)}
    if _TOP.search(text) or _FIRST.search(text):
        found.add(1)
    if count and _LAST.search(text):
        found.add(count)
    for n in _TOP_N.findall(text):
        found |= set(range(1, (int(n) if n.isdigit() else _NUMBERS[n]) + 1))
    return found


def spoken_ranks(text: str, count: int) -> Set[int]:
    """고르겠다고 말한 후보 번호. 순서로 말한 것("맨 위", "처음 나온 데", "마지막")도 세고, 빼 달라고 한 번호는 뺀다."""
    if _COURSE_OR_UNDO.search(text):
        text = _FIRST.sub(" ", text)
    chosen, refused, dangling = _split_by_refusal(text)
    if dangling and not _CHOOSING.search(chosen):
        return set()  # "별로야 2번은"
    return _numbers_in(chosen, count) - _numbers_in(refused, count)


def ranks_are_spoken(ranks: List[int], text: str, count: int) -> bool:
    chosen, refused, dangling = _split_by_refusal(text)
    every = _ALL.search(chosen)
    if every and not dangling and not _ALL.search(refused) and _NUMBERS.get(every.group(1) or "", count) == count:
        # "둘 다"는 후보가 둘일 때만 전부다. "2번 빼고 전부"는 2번을 뺀 나머지다.
        if set(ranks) == set(range(1, count + 1)) - _numbers_in(refused, count):
            return True
    return set(ranks) <= spoken_ranks(text, count)


_MORE_ORDINALS = {"여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_MORE_RANK = re.compile(r"(?<![가-힣])(여섯|일곱|여덟|아홉|열)\s*번\s*째")


def stop_numbers(text: str) -> Set[int]:
    """코스 방문지의 번호("세 번째 곳 빼"의 3). 후보 선택과 달리 "빼"가 거절이 아니라 할 일이라 뺀 번호도 센다.
    방문지 수를 모르므로 "마지막"은 세지 않는다."""
    return _numbers_in(text, 0) | {_MORE_ORDINALS[word] for word in _MORE_RANK.findall(text)}


_SAVED = re.compile(r"(?<![가-힣])찜(?!질|닭|통|요리)|저장|담아|즐겨\s?찾|북마크|스크랩|좋아요\s?(?:눌|누|한|해|표시)|하트\s?(?:눌|누)")


def says_saved(text: str) -> bool:
    """찜한 장소를 말했는가."""
    return bool(_SAVED.search(text))


_PARKING = re.compile(
    r"주차|파킹|발렛|발레\s?(?:되|돼|맡)|(?<![가-힣])차\s?(?:를\s?|도\s?)?(?:좀\s?)?(?:(?:댈|대기|대\s?놓|대\s?둘|세울|세우기|세워|놓을|놔둘)|"
    r"둘\s?(?:데|곳|자리|공간|만한)|(?:가지고|가져|끌고|몰고)\s?가기)")


def says_parking(text: str) -> bool:
    return bool(_PARKING.search(text))


# --- 버린 장소 -----------------------------------------------------------------------


def is_refused_place(place: str, text: str) -> bool:
    """"양평 말고 가평으로"의 양평처럼 거절하기만 한 장소인가. 다시 말했으면("양평 말고… 아니다 양평") 아니다."""
    norm, name = normalize(text), re.escape(normalize(place))
    refused = (r"(?:" + name + r"(?:쪽|근처)?(?:으로|로|에|까지)?(?:는|은|가|이|을|를|도)?"
               r"(?:말고(?!는)|가지(?:는)?말고|안가고|빼고|대신|아니고|아니라|아닌|싫|별로(?!안)|취소|됐고)"
               r"|" + name + r"(?:쪽|근처)?(?:은|는)[가-힣]{1,14}?(?:서|니까)(?:싫|빼고|됐고|별로(?!안)))")  # "여수는 멀어서 싫고"
    return bool(re.search(refused, norm)) and len(re.findall(refused, norm)) >= len(re.findall(name, norm))


# --- 조건을 풀거나 빼는 말 ---------------------------------------------------------------

_CUES = {
    "max_distance": r"거리|멀|가까|이동\s?시간|운전|오래\s?걸|얼마나\s?걸",
    "companions": r"동행|일행|같이|함께|누구|누가|혼자|인원",
    "crowd": r"붐|혼잡|복잡|사람|북적|시끄|시끌|조용|한적|인파",
    "place_type": r"종류|업종|장소|아무\s?(?:데|곳)|어디든|어디라도",
    "weather": r"날씨|(?<![가-힣])(?:비|눈)(?:가|는|도|를)?\s?(?:오|와|올|온|내리|맞|예보)|우천|더위|추위",
    "walking": r"걷|걸어|걸을|도보|계단",
    "hours": r"영업|운영|문\s?(?:여|연|열|닫)|여는",
    "mood": r"분위기|취향|기분|테마",
    "destination": r"목적지|행선지|갈\s?(?:데|곳)|어디|정해진\s?(?:데|곳)|가려는",
}
_WANDER = re.compile(r"돌아다니|돌아다닐|정처\s?없|발길\s?닿")  # 목적지를 두지 않겠다는 말
_RELEASE = re.compile(
    r"(?:상관|관계|필요)(?:은|는|도|이|가)?\s?(?:없|안\s?(?:해|하))|무관|신경\s?(?:을\s?)?(?:안|끄|꺼|쓰지|쓸\s?필요)|"
    r"아무(?:렇게나|래도|튼\s?괜찮|\s?(?:때|데|곳|거|것)(?:서)?나?)|(?:언제|어디|누구|뭐|얼마)(?:든지|든|라도)|자유|"
    r"괜찮(?=아|습|을|겠|네|다|지)(?!아\s?보)|"
    r"(?:제한|조건)(?:은|이|도)?\s?(?:없(?!는)|안)|(?:정해진|정한|딱히|따로|특별히)[^,.]{0,12}없(?!는)|"
    r"(?:해야|와야|가야)\s?(?:하는|되는|할|될)?\s?(?:건|것|거|게|것은)\s?없|없어도|없이도|없으면\s?없는|"
    r"(?<![가-힣])(?:안|못)\s?(?:해도|돼도|되어도|봐도|써도|따져도|가려도|할\s?거|할래|해(?=$|[\s.,!?]))|지\s?않아도|"
    r"(?<![가-힣])안\s?정|정하지\s?않|안\s?중요|중요하지\s?않|든\s?(?:말든|안)|거나\s?말거나|"
    r"(?:은|는|도)\s?됐(?:어|고|다|네)|"
    r"빼|뺄|지워|지우|지울|없애|없앨|취소|해제|삭제|제외|풀어|풀자|풀래")
_NOT_RELEASE = re.compile(r"[가-힣]{0,2}\s?(?:지는?\s?(?:마|말|않)|진\s?(?:마|말|않)|면\s?(?:절대\s?)?안|(?:는|은)\s?(?:건|게|것은?|거)\s?아니)")
# "주차 빼고 다 상관없어", "주차 말고는 상관없어": 앞의 것은 풀지 않는다
_EXCEPT = re.compile(r"\S{1,12}\s?(?:조건\s?)?(?:(?:빼고|말고|제외하고)(?:는|은)|(?:빼고|말고|제외하고)(?=\s?(?:다|전부|모두|나머지|다른|뭐든|아무)))")
# "주차 안 되는 데는 빼 줘": 빼는 것은 조건이 아니라 조건에 맞지 않는 곳이다
_DROPS_PLACES = re.compile(r"(?:(?<![가-힣])(?:안|못)\s?(?:되|하)는|없는|힘든|어려운)\s?(?:데|곳|거|건|집)\S*\s?(?:빼|뺄|제외|말고|걸러)\S*")
_END_OF_CLAUSE = re.compile(r"[.,!?~]+\s*|(?:고|(?:는|은|건|한|인|던)데|니까|지만|면|며|어서|아서|라서|거든)(?:요)?\s+")
_FILLER = re.compile(
    r"(?:난|나는|나|저는|전|우리는|우리|오늘은|지금은|이제|이젠|그냥|뭐|좀|다|전혀|별로|크게|진짜|정말|그건|그거|그런건|그런|그|음|응|근데|사실|"
    r"는|은|도|이|가|을|를|건|거|것|돼|되|될|줘|줄래|주세요|주라|해|할게|하자|해도|해줘|어|아|요|네|야|지|고|데|봐|둬|놔|버려|버리자|같아|같은데|"
    r"습니다|으니|니|까|는대로|대로)*")
_TIME_WORD = re.compile(r"제한\s?시간|(?<![한두세네반\d])(?<![한두세네반\d]\s)시간|시각|몇\s?시|언제|때")
_OTHER_TIME_WORD = re.compile(r"(?:영업|운영|이동|운전|여유|쉬는|걸리는)\s?시간")


def _points_to(key: str, clause: str, ctx: UnderstandContext, destination: Optional[str]) -> bool:
    """이 절이 그 조건을 가리키는가. 저장된 값을 그대로 말한 것("카페 조건은 지워 줘")도 가리킨 것이다."""
    stored = [c.value for c in ctx.conditions if c.key == key]
    if key in TIME_CONDITION_KEYS:
        said = spoken_times(clause)
        if said:
            return any(isinstance(v, str) and t.matches(v) for v in stored for t in said)
        bare = clause.replace(destination, " ") if destination else clause
        if says_return(bare) or says_arrival(bare):
            return key == ("return_by" if says_return(bare) else "arrive_by")
        if not _TIME_WORD.search(_OTHER_TIME_WORD.sub(" ", clause)):
            return False
        if ctx.pending_question is not None and ctx.pending_question.condition_key in TIME_CONDITION_KEYS:
            return key == ctx.pending_question.condition_key
        if destination:
            return key == "arrive_by"
        return {c.key for c in ctx.conditions if c.key in TIME_CONDITION_KEYS} == {key} or bool(re.search(r"전부|모두|다\s", clause))
    if key == "parking" and says_parking(clause) or key == "saved_places" and says_saved(clause):
        return True
    words = [w for v in stored for w in (v if isinstance(v, list) else [v]) if isinstance(w, str)]
    return bool(key in _CUES and re.search(_CUES[key], clause)) or any(normalize(w) in normalize(clause) for w in words if normalize(w))


def _is_released(clause: str) -> bool:
    return any(not _NOT_RELEASE.match(clause, m.end()) for m in _RELEASE.finditer(clause))


def releases(key: str, text: str, ctx: UnderstandContext, destination: Optional[str] = None) -> bool:
    """발화가 이 조건을 가리키며 풀거나 빼겠다고 했는가("주차는 상관없어", "카페 조건은 지워 줘"). 같은 절에서 본다.
    푸는 말만 있는 절("상관없어")은 걸린 질문이나 바로 앞 절이 가리키는 조건을 푼다."""
    if key == "destination" and _WANDER.search(text):
        return True
    text, clauses, start = _EXCEPT.sub(" ", _DROPS_PLACES.sub(" ", text)), [], 0  # type: str, List[str], int
    for m in _END_OF_CLAUSE.finditer(text):
        clauses.append(text[start:m.end()])
        start = m.end()
    clauses = [c for c in clauses + [text[start:]] if c.strip()]
    pending = ctx.pending_question
    asked = pending is not None and (pending.condition_key == key or (key == "destination" and pending.kind == "destination"))
    for i, clause in enumerate(clauses):
        if not _is_released(clause):
            continue
        if _points_to(key, clause, ctx, destination):
            return True
        if any(_points_to(k, clause, ctx, destination) for k in tuple(_CUES) + ("parking", "saved_places") if k != key):
            continue
        if _FILLER.fullmatch(normalize(_RELEASE.sub(" ", clause))):
            if asked:
                return True
            near = clauses[i - 1] if i else clauses[1] if len(clauses) > 1 else ""
            if not re.search(r"(?<!으)면(?:요)?\s*$", near) and _points_to(key, near, ctx, destination):
                return True
        if "조건" in clause and ({c.key for c in ctx.conditions} == {key} or re.search(r"전부|모두|싹|다\s", clause)):
            return True  # "그 조건은 빼 줘"(하나뿐), "조건 다 지워 줘"
    return False


# --- 모드 ----------------------------------------------------------------------------

_MODE_NAMES = {"travel": r"여행|나들이", "care": r"케어|돌봄", "daily": r"일상|(?<![가-힣])홈(?=으로|\s|모드|화면|$)|기본", "content": r"콘텐츠|컨텐츠|영상(?!\s?통화)",
               "thinq": r"씽큐|싱큐|thinq"}
_SWITCH = re.compile(r"바꿔|바꾸|바꿀|전환|변경|돌아가|돌아갈|돌려|가자|가\s?줘|갈래|갈게|켜(?!져|졌|진)|켤|시작|들어가|들어갈|넘어가|넘어갈|"
                     r"해\s?(?:줘|주|줄)|하자|할래|할게|부탁|설정|열어|(?:으로|로)(?:요)?\s*$|모드(?:요)?\s*$")
_WATCH = re.compile(r"보고\s?싶|보여|볼래|보자|틀어")
_LEAVE = re.compile(r"여행\s?모드(?:는|를|에서|도)?\s?(?:(?:이제|그만|좀|잠깐)\s?)*(?:꺼(?!져|졌|진)|끄|끌|끝내|나가|나갈|나와|해제|종료|중단|그만)")
_NOT_SWITCH = re.compile(r"지(?:는|도)?\s?(?:마|말|않)|말고|아니|싫|면\s?안|(?<![가-힣])안\s?[가-힣]|까(?:요)?\s*[?？]?\s*$|뭐|무슨|어때|됐")


def asks_mode(mode: str, text: str) -> bool:
    """그 모드로 바꾸자는 말인가. 모드 이름과 바꾸자는 말이 함께 있고, 그 뒤에 부정이나 물음이 없어야 한다.
    일상(홈)은 "여행 모드 꺼 줘"처럼 여행 모드를 나가자는 말도 받는다."""
    spots = [(m.end(), _SWITCH) for m in re.finditer(_MODE_NAMES[mode], text.lower())]
    if mode == "content":
        spots += [(end, _WATCH) for end, _ in spots]
    if mode == "daily":
        spots += [(m.start(), _LEAVE) for m in _LEAVE.finditer(text)]
    return any(verb.search(text, at) and not _NOT_SWITCH.search(text, at) for at, verb in spots)


_ENDING = re.compile(r"(?:끝|종료|그만|마치|마칠|마무리|정리|중단|취소|접자|접을|접어|필요\s?없|됐어|됐고)(?!\S{0,3}\s?(?:마|말|않))|아니(?!면)|아뇨")


def says_end(text: str) -> bool:
    """"진행 중인 여행은 그대로 둘까요?"에 끝내자고 답한 말인가."""
    return bool(_ENDING.search(text))


# --- 오전·오후 질문의 답 -----------------------------------------------------------------

_HALF_DAY = re.compile(r"오전|오후|새벽|아침|낮|점심|저녁|밤|정오|자정")
_HALF_REFUSED = re.compile(r"중?\s?(?:에|쪽|시간)?(?:은|는|이|가|을|를|도)?\s?(?:말고|빼|아니(?!면)|아닌|싫|별로|안\s?(?:돼|되)|"
                           r"말(?:이|도)\s?안|곤란|힘들|무리|못)")


def _half_day_fits(word: str, hhmm: str) -> bool:
    if word in ("정오", "자정"):
        return hhmm == ("12:00" if word == "정오" else "00:00")
    hour = int(hhmm[:2])
    half = _DAYPART_HOURS[word].get(hour % 12 or 12) or ("am" if word in ("오전", "새벽", "아침") else "pm")
    return (half == "am") == (hour < 12)


def time_choices_said(text: str, values: List[str], numbers: Set[int]) -> List[str]:
    """시각 보기("03:00", "15:00") 가운데 발화가 말한 것. 번호, 시각, 오전·오후 말로 좁힌다. 근거가 없으면 빈 목록."""
    left, said = list(values), bool(numbers)
    if numbers:
        left = [v for n, v in enumerate(values, 1) if n in numbers]
    for t in spoken_times(text):
        if t.meridiem != "none":
            said = True
        left = [v for v in left if t.matches(v)]
    for m in _HALF_DAY.finditer(text):
        said = True
        refused = bool(_HALF_REFUSED.match(text, m.end()))
        left = [v for v in left if _half_day_fits(m.group(0), v) != refused]
    return left if said else []
